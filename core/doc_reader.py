"""科研与办公文档原生直读（PDF / DOCX / PPTX / XLSX / CSV / TSV）。"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from contextlib import suppress
from pathlib import Path
from typing import Any

from .ledger import Ledger


SUPPORTED_DOC_EXTS = frozenset({".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".tsv"})
MAX_DOC_FILE_BYTES = 80 * 1024 * 1024
DEFAULT_DOC_CHARS = 16000
MAX_DOC_CHARS = 32000

_XML_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XML_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_XML_SS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_XML_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_XML_PKG_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"

_PDF_WORKER_SCRIPT = r"""
import json, sys
path, mode, pages_json, query = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
try:
    import pymupdf as fitz
except Exception:
    import fitz
doc = fitz.open(path)
total = len(doc)
meta = doc.metadata or {}
toc = [[int(x[0]), str(x[1]), int(x[2])] for x in (doc.get_toc() or [])[:60]]
want = json.loads(pages_json) if pages_json else []
items = []
if mode == "summary":
    for pno in range(1, min(total, 3) + 1):
        txt = (doc[pno - 1].get_text("text") or "").strip()
        items.append({"page": pno, "preview": txt[:400]})
elif query:
    ql = query.lower()
    for idx in range(total):
        txt = (doc[idx].get_text("text") or "").strip()
        if ql in txt.lower():
            items.append({"page": idx + 1, "text": txt})
            if len(items) >= 20:
                break
else:
    if not want:
        want = list(range(1, min(total, 5) + 1))
    for pno in want:
        if 1 <= pno <= total:
            items.append({"page": pno, "text": (doc[pno - 1].get_text("text") or "").strip()})
doc.close()
print(json.dumps({"ok": True, "total": total, "meta": meta, "toc": toc, "items": items}, ensure_ascii=False))
"""


def _clip(text: str, limit: int) -> tuple[str, bool]:
    sanitized = str(Ledger._sanitize(text))
    if len(sanitized) <= limit:
        return sanitized, False
    return sanitized[: max(200, limit - 40)] + "\n…（内容过长，已按预算截断）", True


def _natural_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


def parse_page_spec(spec: str, total: int, *, default_limit: int = 5) -> list[int]:
    raw = str(spec or "").strip()
    if total <= 0:
        return []
    if not raw:
        return list(range(1, min(total, default_limit) + 1))
    picked: set[int] = set()
    for part in re.split(r"[,，;\s]+", raw):
        if not part:
            continue
        if "-" in part:
            a_s, _, b_s = part.partition("-")
            try:
                a, b = int(a_s), int(b_s)
            except ValueError as exc:
                raise ValueError(f"页码区间格式无效：{part}") from exc
            if a > b:
                a, b = b, a
            for num in range(max(1, a), min(total, b) + 1):
                picked.add(num)
        else:
            try:
                num = int(part)
            except ValueError as exc:
                raise ValueError(f"页码格式无效：{part}") from exc
            if 1 <= num <= total:
                picked.add(num)
    if not picked:
        raise ValueError(f"页码「{raw}」超出文档总页数（1–{total}）")
    return sorted(picked)


def _md_table(rows: list[list[str]], *, max_cols: int = 24) -> str:
    if not rows:
        return ""
    norm = [[str(c or "").replace("|", "\\|").replace("\n", " ").strip() for c in r[:max_cols]] for r in rows]
    width = max((len(r) for r in norm), default=0)
    if width == 0:
        return ""
    padded = [r + [""] * (width - len(r)) for r in norm]
    lines = ["| " + " | ".join(padded[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines.extend("| " + " | ".join(r) + " |" for r in padded[1:])
    return "\n".join(lines)


def _xml_text(elem: ET.Element, tag: str) -> str:
    return "".join((t.text or "") for t in elem.iter(tag)).strip()


def _extract_docx_blocks(path: Path) -> list[dict[str, Any]]:
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("无效的 DOCX 文件（缺少 word/document.xml）")
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(f"{_XML_W}body")
    if body is None:
        return []
    blocks: list[dict[str, Any]] = []
    for child in body:
        if child.tag == f"{_XML_W}p":
            txt = _xml_text(child, f"{_XML_W}t")
            if not txt:
                continue
            pstyle = ""
            ppr = child.find(f"{_XML_W}pPr")
            if ppr is not None:
                ps = ppr.find(f"{_XML_W}pStyle")
                if ps is not None:
                    pstyle = str(ps.attrib.get(f"{_XML_W}val") or "")
            is_head = bool(re.match(r"^(?:Heading|标题|Title)\s*\d*$", pstyle, re.I))
            blocks.append({"kind": "heading" if is_head else "para", "style": pstyle, "text": txt})
        elif child.tag == f"{_XML_W}tbl":
            rows: list[list[str]] = []
            for tr in child.findall(f"{_XML_W}tr"):
                row = [_xml_text(tc, f"{_XML_W}t") for tc in tr.findall(f"{_XML_W}tc")]
                if any(row):
                    rows.append(row)
            if rows:
                blocks.append({"kind": "table", "style": "", "text": _md_table(rows)})
    return blocks


def _docx_sections(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    cur_title = "正文开头"
    cur_lines: list[str] = []
    for blk in blocks:
        if blk["kind"] == "heading" and (cur_lines or sections):
            if cur_lines:
                sections.append({"index": len(sections) + 1, "title": cur_title, "text": "\n\n".join(cur_lines)})
            cur_title = blk["text"][:80]
            cur_lines = [f"## {blk['text']}"]
        else:
            if blk["kind"] == "heading":
                cur_title = blk["text"][:80]
                cur_lines.append(f"## {blk['text']}")
            else:
                cur_lines.append(blk["text"])
            if len("\n\n".join(cur_lines)) >= 3200:
                sections.append({"index": len(sections) + 1, "title": cur_title, "text": "\n\n".join(cur_lines)})
                cur_title = f"{cur_title}（续）"
                cur_lines = []
    if cur_lines:
        sections.append({"index": len(sections) + 1, "title": cur_title, "text": "\n\n".join(cur_lines)})
    return sections


def _read_docx(path: Path, disp: str, *, mode: str, pages: str, query: str, max_chars: int) -> tuple[str, dict[str, Any]]:
    sections = _docx_sections(_extract_docx_blocks(path))
    total = len(sections)
    if mode == "summary":
        lines = [f"【DOCX 文档大纲】{disp}（共 {total} 节）"]
        for sec in sections[:60]:
            prev = " ".join(sec["text"].splitlines()[:2])[:90]
            lines.append(f"- 第 {sec['index']} 节：{sec['title']}  |  {prev}")
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": "docx", "path": disp, "mode": "summary", "total_sections": total, "truncated": cut}
    if query:
        ql = query.lower()
        hits = [s for s in sections if ql in s["text"].lower() or ql in s["title"].lower()]
        lines = [f"【DOCX 搜索】{disp} · 关键词 `{query}` 命中 {len(hits)}/{total} 节"]
        for sec in hits[:15]:
            lines.append(f"\n### [第 {sec['index']} 节] {sec['title']}\n{sec['text']}")
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": "docx", "path": disp, "mode": "search", "query": query, "matched": len(hits), "total_sections": total, "truncated": cut}
    picked = parse_page_spec(pages, total, default_limit=6)
    lines = [f"【DOCX 内容】{disp}（共 {total} 节，展示第 {picked[0]}–{picked[-1]} 节）"]
    for idx in picked:
        sec = sections[idx - 1]
        lines.append(f"\n### [第 {sec['index']} 节] {sec['title']}\n{sec['text']}")
    out, cut = _clip("\n".join(lines), max_chars)
    return out, {"ok": True, "format": "docx", "path": disp, "mode": "read", "sections": picked, "total_sections": total, "truncated": cut}


def _slide_text_from_xml(xml_bytes: bytes) -> list[str]:
    root = ET.fromstring(xml_bytes)
    lines: list[str] = []
    for p_el in root.iter(f"{_XML_A}p"):
        txt = "".join((t.text or "") for t in p_el.iter(f"{_XML_A}t")).strip()
        if txt:
            lines.append(txt)
    return lines


def _extract_pptx_slides(path: Path) -> list[dict[str, Any]]:
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        slide_names = sorted((n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)), key=_natural_key)
        slides: list[dict[str, Any]] = []
        for idx, sname in enumerate(slide_names, 1):
            lines = _slide_text_from_xml(zf.read(sname))
            notes = ""
            rel_name = f"ppt/slides/_rels/{Path(sname).name}.rels"
            if rel_name in names:
                with suppress(ET.ParseError, KeyError):
                    rroot = ET.fromstring(zf.read(rel_name))
                    for rel in rroot.findall(f"{_XML_PKG_REL}Relationship"):
                        if "notesSlide" in str(rel.attrib.get("Type") or ""):
                            tgt = str(rel.attrib.get("Target") or "").replace("../", "ppt/")
                            if tgt in names:
                                notes = "\n".join(_slide_text_from_xml(zf.read(tgt)))
                            break
            title = lines[0][:80] if lines else f"第 {idx} 页"
            slides.append({"page": idx, "title": title, "text": "\n".join(lines), "notes": notes})
    return slides


def _read_pptx(path: Path, disp: str, *, mode: str, pages: str, query: str, max_chars: int) -> tuple[str, dict[str, Any]]:
    slides = _extract_pptx_slides(path)
    total = len(slides)
    if mode == "summary":
        lines = [f"【PPTX 演示大纲】{disp}（共 {total} 页）"]
        for sl in slides:
            nt = " · 含备注" if sl["notes"] else ""
            lines.append(f"- P{sl['page']:02d}：{sl['title']}{nt}")
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": "pptx", "path": disp, "mode": "summary", "total_pages": total, "truncated": cut}
    if query:
        ql = query.lower()
        hits = [s for s in slides if ql in s["text"].lower() or ql in s["notes"].lower()]
        lines = [f"【PPTX 搜索】{disp} · 关键词 `{query}` 命中 {len(hits)}/{total} 页"]
        for sl in hits[:20]:
            seg = f"\n### [P{sl['page']:02d}] {sl['title']}\n{sl['text']}"
            if sl["notes"]:
                seg += f"\n> 演讲者备注：{sl['notes']}"
            lines.append(seg)
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": "pptx", "path": disp, "mode": "search", "query": query, "matched": len(hits), "total_pages": total, "truncated": cut}
    picked = parse_page_spec(pages, total, default_limit=8)
    lines = [f"【PPTX 内容】{disp}（共 {total} 页，展示 {len(picked)} 页）"]
    for pno in picked:
        sl = slides[pno - 1]
        seg = f"\n### [P{sl['page']:02d}] {sl['title']}\n{sl['text']}"
        if sl["notes"]:
            seg += f"\n> 演讲者备注：{sl['notes']}"
        lines.append(seg)
    out, cut = _clip("\n".join(lines), max_chars)
    return out, {"ok": True, "format": "pptx", "path": disp, "mode": "read", "pages": picked, "total_pages": total, "truncated": cut}


def _col_ref_to_idx(ref: str) -> int:
    match = re.match(r"^([A-Z]+)", ref.upper())
    if not match:
        return 0
    idx = 0
    for ch in match.group(1):
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _xlsx_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    return [_xml_text(si, f"{_XML_SS}t") for si in root.findall(f"{_XML_SS}si")]


def _xlsx_sheets_meta(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    wb = ET.fromstring(zf.read("xl/workbook.xml"))
    rels: dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in zf.namelist():
        rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        for r in rroot.findall(f"{_XML_PKG_REL}Relationship"):
            tgt = str(r.attrib.get("Target") or "").lstrip("/")
            if not tgt.startswith("xl/"):
                tgt = f"xl/{tgt}"
            rels[str(r.attrib.get("Id") or "")] = tgt
    out: list[tuple[str, str]] = []
    for sh in wb.iter(f"{_XML_SS}sheet"):
        name = str(sh.attrib.get("name") or f"Sheet{len(out) + 1}")
        rid = str(sh.attrib.get(f"{_XML_REL}id") or "")
        tgt = rels.get(rid, f"xl/worksheets/sheet{len(out) + 1}.xml")
        if tgt in zf.namelist():
            out.append((name, tgt))
    return out


def _xlsx_read_rows(zf: zipfile.ZipFile, sheet_xml: str, sst: list[str], *, max_rows: int = 2000) -> list[list[str]]:
    root = ET.fromstring(zf.read(sheet_xml))
    rows: list[list[str]] = []
    for r_el in root.iter(f"{_XML_SS}row"):
        if len(rows) >= max_rows:
            break
        row_vals: dict[int, str] = {}
        max_col = -1
        for c_el in r_el.findall(f"{_XML_SS}c"):
            cidx = _col_ref_to_idx(str(c_el.attrib.get("r") or "")) if c_el.attrib.get("r") else (max_col + 1)
            ctype = str(c_el.attrib.get("t") or "")
            if ctype == "inlineStr":
                val = _xml_text(c_el, f"{_XML_SS}t")
            else:
                v_el = c_el.find(f"{_XML_SS}v")
                raw_v = (v_el.text or "").strip() if v_el is not None else ""
                if ctype == "s" and raw_v.isdigit():
                    si = int(raw_v)
                    val = sst[si] if 0 <= si < len(sst) else raw_v
                else:
                    val = raw_v
            row_vals[cidx] = val
            max_col = max(max_col, cidx)
        if max_col >= 0:
            row = [row_vals.get(i, "") for i in range(min(max_col + 1, 32))]
            if any(x.strip() for x in row):
                rows.append(row)
    return rows


def _render_tabular(
    disp: str,
    fmt: str,
    sheet_name: str,
    all_sheets: list[str],
    rows: list[list[str]],
    *,
    mode: str,
    pages: str,
    query: str,
    max_chars: int,
) -> tuple[str, dict[str, Any]]:
    total_rows = len(rows)
    if mode == "summary":
        lines = [f"【{fmt.upper()} 表格总览】{disp} · 工作表：{', '.join(all_sheets)}", f"当前表 `{sheet_name}` 共 {total_rows} 行，前 5 行预览："]
        if rows:
            lines.append(_md_table(rows[:6]))
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": fmt, "path": disp, "mode": "summary", "sheets": all_sheets, "sheet": sheet_name, "total_rows": total_rows, "truncated": cut}
    if query:
        ql = query.lower()
        header = rows[0] if rows else []
        hits = [(i, r) for i, r in enumerate(rows, 1) if any(ql in str(c).lower() for c in r)]
        lines = [f"【{fmt.upper()} 搜索】{disp} (`{sheet_name}`) · 关键词 `{query}` 命中 {len(hits)}/{total_rows} 行"]
        table_rows = ([["行号", *header]] if header else []) + [[str(i), *r] for i, r in hits[:40]]
        if table_rows:
            lines.append(_md_table(table_rows))
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": fmt, "path": disp, "mode": "search", "sheet": sheet_name, "matched": len(hits), "total_rows": total_rows, "truncated": cut}
    picked = parse_page_spec(pages, total_rows, default_limit=40)
    sel_rows = [rows[i - 1] for i in picked]
    lines = [f"【{fmt.upper()} 内容】{disp} (`{sheet_name}` · 共 {total_rows} 行，展示第 {picked[0]}–{picked[-1]} 行)"]
    if sel_rows:
        lines.append(_md_table(sel_rows))
    out, cut = _clip("\n".join(lines), max_chars)
    return out, {"ok": True, "format": fmt, "path": disp, "mode": "read", "sheets": all_sheets, "sheet": sheet_name, "rows_shown": len(sel_rows), "total_rows": total_rows, "truncated": cut}


def _read_xlsx(path: Path, disp: str, *, mode: str, pages: str, sheet: str, query: str, max_chars: int) -> tuple[str, dict[str, Any]]:
    with zipfile.ZipFile(path, "r") as zf:
        if "xl/workbook.xml" not in zf.namelist():
            raise ValueError("无效的 XLSX 文件（缺少 xl/workbook.xml）")
        sst = _xlsx_shared_strings(zf)
        sheets = _xlsx_sheets_meta(zf)
        if not sheets:
            raise ValueError("XLSX 中未找到可读工作表")
        names = [n for n, _ in sheets]
        target = next(((n, x) for n, x in sheets if sheet and n == sheet), None)
        if sheet and target is None:
            target = next(((n, x) for n, x in sheets if n.lower() == sheet.lower()), None)
        if sheet and target is None:
            raise ValueError(f"未找到工作表「{sheet}」，可选：{', '.join(names)}")
        sh_name, sh_xml = target or sheets[0]
        rows = _xlsx_read_rows(zf, sh_xml, sst)
    return _render_tabular(disp, "xlsx", sh_name, names, rows, mode=mode, pages=pages, query=query, max_chars=max_chars)


def _read_csv(path: Path, disp: str, *, mode: str, pages: str, query: str, max_chars: int) -> tuple[str, dict[str, Any]]:
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    raw = path.read_text("utf-8-sig", errors="replace")
    rows = [r for r in csv.reader(raw.splitlines(), delimiter=delim) if any(c.strip() for c in r)][:2000]
    return _render_tabular(disp, path.suffix.lower().lstrip("."), path.name, [path.name], rows, mode=mode, pages=pages, query=query, max_chars=max_chars)


def _find_pdf_python() -> str | None:
    env_py = str(os.environ.get("GEMINIMATE_PDF_PYTHON") or "").strip()
    cands = [env_py] if env_py else []
    cands.extend(["/opt/homebrew/bin/python3", "/usr/local/bin/python3", shutil.which("python3") or ""])
    for py in cands:
        if py and os.path.isfile(py) and os.access(py, os.X_OK):
            try:
                res = subprocess.run([py, "-B", "-c", "import pymupdf"], capture_output=True, timeout=2.0, check=False)
                if res.returncode == 0:
                    return py
            except (OSError, subprocess.SubprocessError):
                continue
    return None


def _run_pdf_extract(path: Path, mode: str, page_nums: list[int], query: str) -> dict[str, Any]:
    try:
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:
            import fitz  # type: ignore
        doc = fitz.open(str(path))
        total = len(doc)
        meta = dict(doc.metadata or {})
        toc = [[int(x[0]), str(x[1]), int(x[2])] for x in (doc.get_toc() or [])[:60]]
        items: list[dict[str, Any]] = []
        if mode == "summary":
            for pno in range(1, min(total, 3) + 1):
                items.append({"page": pno, "preview": (doc[pno - 1].get_text("text") or "").strip()[:400]})
        elif query:
            ql = query.lower()
            for idx in range(total):
                txt = (doc[idx].get_text("text") or "").strip()
                if ql in txt.lower():
                    items.append({"page": idx + 1, "text": txt})
                    if len(items) >= 20:
                        break
        else:
            want = page_nums or list(range(1, min(total, 5) + 1))
            for pno in want:
                if 1 <= pno <= total:
                    items.append({"page": pno, "text": (doc[pno - 1].get_text("text") or "").strip()})
        doc.close()
        return {"ok": True, "total": total, "meta": meta, "toc": toc, "items": items}
    except ImportError:
        pass

    ext_py = _find_pdf_python()
    if ext_py:
        res = subprocess.run(
            [ext_py, "-B", "-c", _PDF_WORKER_SCRIPT, str(path), mode, json.dumps(page_nums), query],
            capture_output=True,
            text=True,
            timeout=20.0,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return json.loads(res.stdout.strip())
        raise ValueError(f"PDF 解析失败：{(res.stderr or res.stdout or '').strip()[:240]}")

    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        res = subprocess.run([pdftotext, str(path), "-"], capture_output=True, text=True, timeout=20.0, check=False)
        if res.returncode == 0:
            raw_pages = [p.strip() for p in res.stdout.split("\x0c")]
            if raw_pages and not raw_pages[-1]:
                raw_pages.pop()
            total = len(raw_pages)
            if mode == "summary":
                items = [{"page": i + 1, "preview": p[:400]} for i, p in enumerate(raw_pages[:3])]
            elif query:
                ql = query.lower()
                items = [{"page": i + 1, "text": p} for i, p in enumerate(raw_pages) if ql in p.lower()][:20]
            else:
                want = page_nums or list(range(1, min(total, 5) + 1))
                items = [{"page": pno, "text": raw_pages[pno - 1]} for pno in want if 1 <= pno <= total]
            return {"ok": True, "total": total, "meta": {}, "toc": [], "items": items}
    raise ValueError("未找到可用的 PDF 解析引擎（pymupdf / pdftotext）")


def _read_pdf(path: Path, disp: str, *, mode: str, pages: str, query: str, max_chars: int) -> tuple[str, dict[str, Any]]:
    pre = _run_pdf_extract(path, "summary", [], "") if (mode == "read" and pages and not query) else None
    page_nums = parse_page_spec(pages, int(pre["total"]), default_limit=5) if pre is not None else []
    data = pre if (mode == "summary" and pre is not None) else _run_pdf_extract(path, mode, page_nums, query)
    total = int(data.get("total") or 0)
    if mode == "summary":
        meta = data.get("meta") or {}
        toc = data.get("toc") or []
        lines = [f"【PDF 文档大纲】{disp}（共 {total} 页）"]
        if meta.get("title"):
            lines.append(f"标题：{meta['title']}")
        if toc:
            lines.append("目录书签：")
            lines.extend(f"{'  ' * max(0, lv - 1)}- {ttl} (P{pno})" for lv, ttl, pno in toc[:40])
        else:
            lines.append("（无内嵌目录书签，以下为前几页预览）")
            for it in data.get("items") or []:
                lines.append(f"- [P{it['page']}] {' '.join(str(it.get('preview') or '').splitlines()[:3])[:160]}")
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": "pdf", "path": disp, "mode": "summary", "total_pages": total, "toc_count": len(toc), "truncated": cut}
    items = data.get("items") or []
    if query:
        lines = [f"【PDF 搜索】{disp} · 关键词 `{query}` 命中 {len(items)}/{total} 页"]
        for it in items:
            lines.append(f"\n### [第 {it['page']} 页]\n{it.get('text') or ''}")
        out, cut = _clip("\n".join(lines), max_chars)
        return out, {"ok": True, "format": "pdf", "path": disp, "mode": "search", "query": query, "matched": len(items), "total_pages": total, "truncated": cut}
    shown = [it["page"] for it in items]
    lines = [f"【PDF 内容】{disp}（共 {total} 页，展示第 {shown[0] if shown else 0}–{shown[-1] if shown else 0} 页）"]
    for it in items:
        lines.append(f"\n### [第 {it['page']} 页]\n{it.get('text') or '（本页无可提取文字，可能为扫描图）'}")
    out, cut = _clip("\n".join(lines), max_chars)
    return out, {"ok": True, "format": "pdf", "path": disp, "mode": "read", "pages": shown, "total_pages": total, "truncated": cut}


def read_document(
    path: Path,
    disp: str,
    *,
    mode: str = "read",
    pages: str = "",
    sheet: str = "",
    query: str = "",
    max_chars: int = DEFAULT_DOC_CHARS,
) -> tuple[str, dict[str, Any]]:
    """统一读取 PDF / DOCX / PPTX / XLSX / CSV / TSV，返回 (Markdown 文本, 结构化元数据)。"""
    ext = path.suffix.lower()
    if ext not in SUPPORTED_DOC_EXTS:
        raise ValueError(f"read_doc 暂不支持 {ext or '无后缀'} 文件（支持 {', '.join(sorted(SUPPORTED_DOC_EXTS))}）")
    if path.stat().st_size > MAX_DOC_FILE_BYTES:
        raise ValueError("文档超过 80MB，已跳过直读")
    norm_mode = str(mode or "read").strip().lower()
    if norm_mode not in {"read", "summary"}:
        raise ValueError("mode 仅支持 read 或 summary")
    budget = max(1000, min(MAX_DOC_CHARS, int(max_chars or DEFAULT_DOC_CHARS)))
    cleaned_query = str(query or "").strip()
    if ext == ".docx":
        return _read_docx(path, disp, mode=norm_mode, pages=pages, query=cleaned_query, max_chars=budget)
    if ext == ".pptx":
        return _read_pptx(path, disp, mode=norm_mode, pages=pages, query=cleaned_query, max_chars=budget)
    if ext == ".xlsx":
        return _read_xlsx(path, disp, mode=norm_mode, pages=pages, sheet=str(sheet or "").strip(), query=cleaned_query, max_chars=budget)
    if ext in {".csv", ".tsv"}:
        return _read_csv(path, disp, mode=norm_mode, pages=pages, query=cleaned_query, max_chars=budget)
    return _read_pdf(path, disp, mode=norm_mode, pages=pages, query=cleaned_query, max_chars=budget)
