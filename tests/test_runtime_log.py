from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from core.runtime_log import sanitize_log_text, truncate_core_log_if_needed


class RuntimeLogTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.log_dir = Path(self.temporary.name) / "logs"
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def test_o_append_truncate_produces_no_nul_holes_and_preserves_latest_line(self) -> None:
        core_log = self.log_dir / "core.log"
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_TRUNC
        fd = os.open(core_log, flags, 0o600)
        try:
            payload = (b"[2026-01-01 00:00:00] [INFO] [test] padding-line-0123456789abcdef\n") * 200
            os.write(fd, payload)
            size_before = core_log.stat().st_size
            self.assertGreater(size_before, 4096)

            truncated = truncate_core_log_if_needed(max_bytes=4096, log_path=core_log)
            self.assertTrue(truncated)

            latest_line = b"[2026-01-01 00:00:01] [INFO] [test] latest-after-truncate-marker\n"
            os.write(fd, latest_line)
        finally:
            os.close(fd)

        raw_bytes = core_log.read_bytes()
        self.assertNotIn(b"\x00", raw_bytes)
        self.assertLess(len(raw_bytes), size_before)
        self.assertLess(len(raw_bytes), 4096)
        text = raw_bytes.decode("utf-8")
        self.assertIn("自动截断旧日志", text)
        self.assertIn("latest-after-truncate-marker", text)

    def test_sanitize_log_text_redacts_quoted_and_unquoted_secrets(self) -> None:
        samples = [
            ('password="mysecret"', "mysecret"),
            ("token='abc123'", "abc123"),
            ('{"api_key": "sk_test_99999"}', "sk_test_99999"),
            ('authorization: Bearer "quoted_bearer"', "quoted_bearer"),
            ("Authorization: Bearer plain_bearer_777 token=plain_tok_888 /mcp/path_tok_12345678", "plain_bearer_777"),
            ("Authorization: Bearer plain_bearer_777 token=plain_tok_888 /mcp/path_tok_12345678", "plain_tok_888"),
            ("Authorization: Bearer plain_bearer_777 token=plain_tok_888 /mcp/path_tok_12345678", "path_tok_12345678"),
        ]
        for raw, secret in samples:
            cleaned = sanitize_log_text(raw)
            self.assertNotIn(secret, cleaned, msg=f"明文密钥泄漏: {raw} -> {cleaned}")
            self.assertIn("[REDACTED]", cleaned)


if __name__ == "__main__":
    unittest.main()
