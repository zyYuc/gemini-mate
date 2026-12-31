"""苹果极简透明磨砂玻璃（macOS Vibrancy）零外链双模式前端。"""

from __future__ import annotations

import html
import json

from .i18n import TRANSLATIONS
from .themes import THEMES, render_theme_css


HTML_TEMPLATE = r"""<!doctype html>
<html lang="__HTML_LANG__">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GeminiMate</title>
<style>
__THEME_CSS__
:root{
  --font-sans:-apple-system,BlinkMacSystemFont,"SF Pro Display","SF Pro Text","PingFang SC","Hiragino Sans GB",sans-serif;
  --font-mono:"SF Mono",ui-monospace,Menlo,monospace;
  --radius-card:14px;
  --radius-ctrl:9px;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0;overflow:hidden;background:var(--bg-ambient);color:var(--ink-primary);font:13.5px/1.5 var(--font-sans);-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums}
html.native-mac,html.native-mac body{background:transparent !important}
button,input,select,textarea{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.mono{font-family:var(--font-mono);font-size:12px}

/* 自定义细腻滚动条 */
::-webkit-scrollbar{width:7px;height:7px}
::-webkit-scrollbar-track{background:transparent}
::-webkit-scrollbar-thumb{background:var(--border-glass);border-radius:99px}
::-webkit-scrollbar-thumb:hover{background:var(--ink-muted)}

.shell{display:flex;flex-direction:column;height:100vh;width:100%;overflow:hidden;position:relative}
html.native-mac .shell{background:var(--tint-overlay)}

.topbar{
  height:52px;padding:0 16px;border-bottom:1px solid var(--divider);
  background:var(--glass-topbar);
  -webkit-backdrop-filter:blur(28px) saturate(190%);backdrop-filter:blur(28px) saturate(190%);
  box-shadow:var(--highlight-inset);
  display:flex;align-items:center;justify-content:space-between;gap:10px;flex-shrink:0;
}
body.native-mac .topbar{padding-left:82px;-webkit-app-region:drag}
body.native-mac .topbar button,body.native-mac .topbar select{-webkit-app-region:no-drag}
.top-left{display:flex;align-items:center;gap:10px;min-width:0}
.brand{display:flex;align-items:center;gap:8px;font-weight:750;font-size:14.5px;letter-spacing:-0.02em;white-space:nowrap}
.brand-badge{
  width:26px;height:26px;border-radius:8px;background:var(--accent-soft);color:var(--accent);
  border:1px solid var(--border-glass);box-shadow:var(--highlight-inset);
  display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;
}
.top-right{display:flex;align-items:center;gap:7px;flex-shrink:0}

.pill{
  display:inline-flex;align-items:center;gap:6px;padding:4px 10px;border-radius:99px;
  background:var(--glass-pill);border:1px solid var(--border-glass);
  font-size:12px;font-weight:600;color:var(--ink-muted);white-space:nowrap;
}
.dot{width:8px;height:8px;border-radius:99px;background:var(--ok);flex-shrink:0;box-shadow:0 0 0 2px var(--ok-soft)}
.dot.running{background:var(--accent);box-shadow:0 0 0 2px var(--accent-soft)}
.dot.pending,.dot.readonly{background:var(--warn);box-shadow:0 0 0 2px var(--warn-soft)}
.dot.halted{background:var(--bad);box-shadow:0 0 0 2px var(--bad-soft)}

.btn{
  border:1px solid var(--border-glass);background:var(--glass-elevated);color:var(--ink-primary);
  border-radius:var(--radius-ctrl);padding:6px 12px;font-size:12.5px;font-weight:600;cursor:pointer;
  display:inline-flex;align-items:center;justify-content:center;gap:5px;white-space:nowrap;
  box-shadow:var(--highlight-inset),0 1px 2px rgba(0,0,0,.04);
  transition:background .15s ease,border-color .15s ease,transform .1s ease,opacity .15s ease;
}
.btn svg{width:14px;height:14px;flex-shrink:0}
.btn:hover{background:var(--bg-hover)}
.btn:active{transform:scale(.97)}
.btn:disabled{opacity:.55;cursor:wait}
.btn.primary{background:var(--accent);border-color:transparent;color:#fff;box-shadow:inset 0 1px 0 rgba(255,255,255,.28),0 2px 8px var(--accent-soft)}
.btn.primary:hover{background:var(--accent-hover)}
.btn.danger{background:var(--bad-soft);border-color:transparent;color:var(--bad);box-shadow:none}
.btn.warn{background:var(--warn-soft);border-color:transparent;color:var(--warn);box-shadow:none}
.btn.sm{padding:4px 10px;font-size:12px;border-radius:8px}

.workspace-body{flex:1;min-height:0;display:flex;overflow:hidden}
.sidebar{
  width:222px;flex-shrink:0;border-right:1px solid var(--divider);
  background:var(--glass-sidebar);
  -webkit-backdrop-filter:blur(28px) saturate(185%);backdrop-filter:blur(28px) saturate(185%);
  padding:14px 10px 10px;display:flex;flex-direction:column;overflow:hidden;
}
.sidebar-nav{flex:1;min-height:0;overflow-y:auto}
.sidebar-footer{
  flex-shrink:0;margin-top:8px;padding:10px 6px 2px;border-top:1px solid var(--divider);
  display:flex;align-items:center;justify-content:space-between;gap:8px;
}
.nav-group{margin-bottom:16px}
.nav-group-title{font-size:11px;font-weight:700;color:var(--ink-muted);padding:0 10px 5px;letter-spacing:.03em;opacity:.85}
.nav-btn{
  width:100%;border:1px solid transparent;background:transparent;border-radius:9px;
  padding:7px 10px;text-align:left;display:flex;align-items:center;gap:9px;
  font-size:13px;font-weight:500;color:var(--ink-primary);cursor:pointer;
  transition:background .14s ease,color .14s ease,border-color .14s ease;
}
.nav-btn:hover{background:var(--bg-hover)}
.nav-btn.on{
  background:var(--glass-elevated);border-color:var(--border-glass);color:var(--accent);
  font-weight:650;box-shadow:var(--highlight-inset),0 2px 8px rgba(0,0,0,.04);
}
.nav-btn svg{width:15px;height:15px;flex-shrink:0;opacity:.82}
.nav-btn.on svg{opacity:1;color:var(--accent)}

.magnetic-tabs{
  display:none;gap:6px;padding:8px 12px;border-bottom:1px solid var(--divider);
  background:var(--glass-topbar);
  -webkit-backdrop-filter:blur(24px) saturate(180%);backdrop-filter:blur(24px) saturate(180%);
  overflow-x:auto;flex-shrink:0;
}
.mag-tab{
  border:1px solid transparent;background:var(--glass-pill);color:var(--ink-muted);
  padding:5px 11px;border-radius:99px;font-size:12px;font-weight:600;cursor:pointer;
  white-space:nowrap;display:inline-flex;align-items:center;gap:5px;
  transition:background .15s ease,color .15s ease;
}
.mag-tab svg{width:13px;height:13px}
.mag-tab.on{background:var(--accent);color:#fff;box-shadow:0 2px 8px var(--accent-soft)}

.content-wrap{flex:1;min-width:0;display:flex;flex-direction:column;overflow:hidden}
.pending-bar{
  display:none;margin:12px 18px 0;padding:11px 15px;border-radius:var(--radius-card);
  background:var(--warn-soft);border:1px solid var(--border-glass);
  -webkit-backdrop-filter:blur(20px) saturate(170%);backdrop-filter:blur(20px) saturate(170%);
  box-shadow:var(--highlight-inset),var(--shadow-card);
  gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;flex-shrink:0;
}
.pending-bar.open{display:flex}
.main-scroll{flex:1;min-height:0;overflow-y:auto;padding:20px 24px}
.main-inner{max-width:920px;margin:0 auto}

.sec-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:14px;flex-wrap:wrap}
.sec-title{font-size:20px;font-weight:750;letter-spacing:-.025em;margin:0;display:flex;align-items:center;gap:8px}
.help-dot{
  width:19px;height:19px;border-radius:99px;border:1px solid var(--border-glass);
  background:var(--glass-elevated);color:var(--ink-muted);font-size:11px;font-weight:700;
  display:inline-flex;align-items:center;justify-content:center;cursor:pointer;
}

.card{
  background:var(--glass-card);
  -webkit-backdrop-filter:blur(24px) saturate(180%);backdrop-filter:blur(24px) saturate(180%);
  border:1px solid var(--border-glass);border-radius:var(--radius-card);
  box-shadow:var(--highlight-inset),var(--shadow-card);
  margin-bottom:14px;overflow:hidden;
}
.card-pad{padding:14px 16px}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:12px 16px;border-bottom:1px solid var(--divider);flex-wrap:wrap}
.row:last-child{border-bottom:0}
.row-title{font-weight:600;font-size:13.5px;display:flex;align-items:center;gap:7px;flex-wrap:wrap}
.row-sub{font-size:12px;color:var(--ink-muted);margin-top:2px;word-break:break-all}

.seg{
  display:inline-flex;background:var(--glass-input);padding:3px;border-radius:10px;
  border:1px solid var(--divider);gap:2px;flex-wrap:wrap;
}
.seg button{
  border:0;background:transparent;padding:4px 11px;border-radius:7px;font-size:12px;
  font-weight:600;color:var(--ink-muted);cursor:pointer;white-space:nowrap;
  transition:background .15s ease,color .15s ease,box-shadow .15s ease;
}
.seg button.on{background:var(--glass-elevated);color:var(--ink-primary);box-shadow:var(--highlight-inset),0 1px 4px rgba(0,0,0,.09)}

/* 原生 macOS 胶囊拨动开关 */
.gm-switch-row{display:inline-flex;align-items:center;gap:9px;cursor:pointer;font-size:13px;font-weight:500;user-select:none}
.gm-switch{position:relative;display:inline-block;width:36px;height:21px;flex-shrink:0;cursor:pointer}
.gm-switch input{opacity:0;width:0;height:0;position:absolute}
.gm-track{
  position:absolute;inset:0;border-radius:99px;background:var(--switch-off);
  transition:background .18s ease;box-shadow:inset 0 1px 2px rgba(0,0,0,.12);
}
.gm-track::after{
  content:"";position:absolute;top:2px;left:2px;width:17px;height:17px;border-radius:99px;
  background:#FFFFFF;box-shadow:0 1px 3px rgba(0,0,0,.22);
  transition:transform .18s cubic-bezier(.22,1,.36,1);
}
.gm-switch input:checked + .gm-track{background:var(--accent)}
.gm-switch input:checked + .gm-track::after{transform:translateX(15px)}
.gm-switch input:focus-visible + .gm-track{outline:2px solid var(--accent);outline-offset:2px}
.gm-switch input:disabled + .gm-track{opacity:.5;cursor:not-allowed}

.input,textarea,select{
  border:1px solid var(--border-glass);background:var(--glass-input);
  border-radius:var(--radius-ctrl);padding:7px 11px;font-size:13px;width:100%;
  transition:background .15s ease,border-color .15s ease,box-shadow .15s ease;
}
.input:focus,textarea:focus,select:focus{
  background:var(--glass-elevated);border-color:var(--accent);
  box-shadow:0 0 0 3px var(--accent-soft);outline:none;
}
.grid-2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.grid-4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-bottom:14px}
.kpi{
  background:var(--glass-card);
  -webkit-backdrop-filter:blur(22px) saturate(180%);backdrop-filter:blur(22px) saturate(180%);
  border:1px solid var(--border-glass);border-radius:var(--radius-card);
  box-shadow:var(--highlight-inset),var(--shadow-card);padding:13px 15px;
}
.kpi-label{font-size:11.5px;color:var(--ink-muted);font-weight:600}
.kpi-val{font-size:22px;font-weight:800;letter-spacing:-.03em;margin-top:4px}

.bars{display:flex;align-items:flex-end;gap:6px;height:110px;padding-top:14px}
.bar-col{flex:1;display:flex;flex-direction:column;align-items:center;gap:4px;height:100%;justify-content:flex-end}
.bar-fill{width:100%;max-width:26px;background:var(--accent);border-radius:5px 5px 2px 2px;min-height:2px;opacity:.9}
.bar-lbl{font-size:10px;color:var(--ink-muted)}

.diff-box{
  background:var(--glass-input);border:1px solid var(--divider);border-radius:10px;
  padding:10px 12px;overflow-x:auto;font-family:var(--font-mono);font-size:12px;
  line-height:1.5;white-space:pre-wrap;word-break:break-word;margin-top:8px;max-height:260px;overflow-y:auto;
}
.diff-add{background:var(--ok-soft);color:var(--ok);display:block}
.diff-del{background:var(--bad-soft);color:var(--bad);display:block}
.badge{display:inline-flex;align-items:center;padding:2px 8px;border-radius:99px;font-size:11px;font-weight:650;background:var(--glass-pill);color:var(--ink-muted)}
.badge.ok{background:var(--ok-soft);color:var(--ok)}
.badge.warn{background:var(--warn-soft);color:var(--warn)}
.badge.bad{background:var(--bad-soft);color:var(--bad)}

.chip-row{display:flex;gap:6px;flex-wrap:wrap;padding:0 16px 12px}
.chip{
  border:1px solid var(--border-glass);background:var(--glass-input);color:var(--ink-muted);
  border-radius:99px;padding:3px 10px;font-size:11.5px;font-weight:600;cursor:pointer;
  transition:background .14s ease,color .14s ease;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
}
.chip:hover{background:var(--accent-soft);color:var(--accent)}

.composer{
  border-top:1px solid var(--divider);background:var(--glass-topbar);
  -webkit-backdrop-filter:blur(26px) saturate(185%);backdrop-filter:blur(26px) saturate(185%);
  padding:10px 16px;display:flex;flex-direction:column;gap:8px;flex-shrink:0;
}
.composer-row{display:flex;gap:8px;align-items:center}
.tpl-row{display:flex;gap:6px;flex-wrap:wrap}
.swatch-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px}
.swatch{
  border:1px solid var(--border-glass);border-radius:12px;padding:10px;cursor:pointer;
  text-align:left;background:var(--glass-elevated);box-shadow:var(--highlight-inset);
  transition:border-color .15s ease,transform .1s ease;
}
.swatch:hover{transform:translateY(-1px)}
.swatch.on{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-soft)}
.swatch-bar{height:20px;border-radius:6px;margin-bottom:7px;border:1px solid var(--border-glass)}

.modal-mask{
  position:fixed;inset:0;background:rgba(15,23,42,.28);
  -webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);
  display:none;align-items:center;justify-content:center;padding:16px;z-index:40;
}
.modal-mask.open{display:flex}
.modal-card{
  background:var(--glass-elevated);
  -webkit-backdrop-filter:blur(34px) saturate(200%);backdrop-filter:blur(34px) saturate(200%);
  border:1px solid var(--border-glass);border-radius:16px;
  box-shadow:var(--highlight-inset),var(--shadow-modal);
  width:min(560px,100%);max-height:85vh;display:flex;flex-direction:column;overflow:hidden;
}
.modal-head{padding:14px 16px;border-bottom:1px solid var(--divider);display:flex;justify-content:space-between;align-items:center;font-weight:700}
.modal-body{padding:14px 16px;overflow-y:auto}
.modal-foot{padding:12px 16px;border-top:1px solid var(--divider);display:flex;justify-content:flex-end;gap:8px}
.toast{
  position:fixed;top:16px;left:50%;transform:translateX(-50%);
  background:var(--glass-elevated);color:var(--ink-primary);
  -webkit-backdrop-filter:blur(26px) saturate(190%);backdrop-filter:blur(26px) saturate(190%);
  border:1px solid var(--border-glass);box-shadow:var(--highlight-inset),var(--shadow-modal);
  padding:9px 16px;border-radius:14px;font-size:12.5px;font-weight:650;line-height:1.45;
  display:none;z-index:60;max-width:min(440px,88vw);text-align:center;word-break:break-word;
}
.toast.open{display:block}
.toast.err{color:var(--bad);border-color:var(--bad-soft)}

.toolbar-bar{
  display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;
  margin-bottom:12px;
}
.toolbar-group{display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:1;min-width:220px}
.search-input{max-width:260px}
.select-compact{width:auto;min-width:128px;max-width:180px}
.icon-box{
  width:34px;height:34px;border-radius:9px;flex-shrink:0;
  display:flex;align-items:center;justify-content:center;
  background:var(--glass-input);border:1px solid var(--border-glass);color:var(--ink-secondary);
}
.icon-box svg{width:17px;height:17px;flex-shrink:0}
.form-2col{
  display:grid;grid-template-columns:86px minmax(0,1fr);gap:11px 14px;align-items:start;
}
.form-2col-lbl{
  font-size:12.5px;font-weight:700;color:var(--ink-secondary);text-align:right;padding-top:7px;line-height:1.3;
}
.form-2col-ctrl{min-width:0}
@media (max-width:540px){
  .form-2col{grid-template-columns:1fr;gap:6px}
  .form-2col-lbl{text-align:left;padding-top:2px}
}
.modal-help-box{
  padding:12px 16px;background:var(--glass-input);border-bottom:1px solid var(--divider);
  font-size:12px;color:var(--ink-secondary);line-height:1.55;
}
.help-guide-list{display:flex;flex-direction:column;gap:8px;margin-top:6px}
.help-guide-item{
  padding:9px 11px;border-radius:10px;background:var(--glass-card);
  border:1px solid var(--border-glass);font-size:12px;line-height:1.5;
}
.help-guide-item strong{display:block;color:var(--ink-primary);margin-bottom:2px;font-size:12.5px}
.host-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
@media (max-width:620px){ .host-grid{grid-template-columns:1fr} }
.host-card{
  background:var(--glass-card);
  -webkit-backdrop-filter:blur(24px) saturate(180%);backdrop-filter:blur(24px) saturate(180%);
  border:1px solid var(--border-glass);border-radius:var(--radius-card);
  box-shadow:var(--highlight-inset),var(--shadow-card);
  padding:14px 16px;display:flex;flex-direction:column;gap:10px;
}
.host-card-head{display:flex;align-items:center;justify-content:space-between;gap:8px}
.host-card-title{display:flex;align-items:center;gap:8px;min-width:0;font-weight:700;font-size:14px}
.host-card-foot{
  display:flex;align-items:center;justify-content:space-between;gap:8px;
  padding-top:8px;border-top:1px solid var(--divider);
}
.lamp-dot{width:9px;height:9px;border-radius:99px;flex-shrink:0;display:inline-block;background:var(--ink-muted)}
.lamp-dot.online{background:#16A34A;box-shadow:0 0 0 4px rgba(22,163,74,.18)}
.lamp-dot.offline{background:#DC2626;box-shadow:0 0 0 4px rgba(220,38,38,.18)}
.lamp-dot.checking{background:#D97706;box-shadow:0 0 0 4px rgba(217,119,6,.18);animation:gmPulse 1.1s infinite ease-in-out}
.lamp-dot.disabled{background:#94A3B8;opacity:.65}
@keyframes gmPulse{ 0%,100%{opacity:1} 50%{opacity:.45} }
.input-icon-wrap{position:relative;display:flex;align-items:center}
.input-icon-wrap .input{padding-right:34px}
.input-icon-btn{
  position:absolute;right:6px;border:0;background:transparent;color:var(--ink-muted);
  width:26px;height:26px;border-radius:7px;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;
}
.input-icon-btn:hover{background:var(--glass-pill);color:var(--ink-primary)}
.input-icon-btn svg{width:15px;height:15px}
.ssh-cfg-box{position:relative}
.dropdown-menu{
  position:absolute;right:0;top:calc(100% + 6px);min-width:250px;max-height:220px;overflow-y:auto;
  background:var(--glass-elevated);border:1px solid var(--border-glass);border-radius:12px;
  box-shadow:var(--highlight-inset),var(--shadow-modal);padding:5px;z-index:50;
  -webkit-backdrop-filter:blur(26px) saturate(190%);backdrop-filter:blur(26px) saturate(190%);
}
.dropdown-item{
  width:100%;border:0;background:transparent;text-align:left;padding:7px 10px;border-radius:8px;
  cursor:pointer;display:flex;flex-direction:column;gap:2px;color:var(--ink-primary);
}
.dropdown-item:hover{background:var(--accent-soft)}
.proto-pill{
  display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border-radius:10px;
  background:var(--accent-soft);border:1px solid var(--accent);color:var(--accent);font-size:12.5px;font-weight:700;
}
.proto-pill svg{width:15px;height:15px}
.tag-bar{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;padding:11px 16px;border-bottom:1px solid var(--divider)}
.tag-bar:last-child{border-bottom:0}
.tag-bar-main{display:flex;align-items:flex-start;gap:11px;min-width:0;flex:1}
.tag-bar-body{min-width:0;flex:1}
.tag-bar-head{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.tag-bar-name{font-size:13.5px;font-weight:700;letter-spacing:-.01em}
.tag-bar-desc{font-size:12px;color:var(--ink-secondary);margin-top:2px;line-height:1.45;word-break:break-word}
.tag-bar-meta{font-size:11px;color:var(--ink-muted);margin-top:4px;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.tag-bar-actions{display:flex;align-items:center;gap:7px;flex-shrink:0;padding-top:2px}
.pill-mini{
  display:inline-flex;align-items:center;padding:1px 7px;border-radius:99px;font-size:10.5px;font-weight:600;
  background:var(--glass-pill);color:var(--ink-secondary);border:1px solid var(--border-glass);
}
.status-dot{width:7px;height:7px;border-radius:99px;display:inline-block;background:var(--ink-muted)}
.status-dot.ok{background:var(--ok)}
.status-dot.bad{background:var(--bad)}
.status-dot.warn{background:var(--warn)}
.tool-btn-link{
  border:0;background:transparent;padding:2px 6px;border-radius:7px;font-size:11.5px;font-weight:600;
  color:var(--ink-secondary);display:inline-flex;align-items:center;gap:5px;cursor:pointer;
}
.tool-btn-link:hover{background:var(--glass-pill);color:var(--ink-primary)}
.tool-drawer{
  margin-top:8px;padding:8px 10px;border-radius:10px;background:var(--glass-input);
  border:1px solid var(--divider);display:flex;flex-direction:column;gap:6px;
}
.tool-drawer-row{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px}
.fold-bar-head{
  width:100%;border:0;background:var(--glass-input);padding:9px 16px;
  display:flex;align-items:center;justify-content:space-between;gap:8px;
  cursor:pointer;text-align:left;border-bottom:1px solid var(--divider);
}
.fold-bar-head:hover{background:var(--bg-hover)}
.kv-row{display:grid;grid-template-columns:1fr 1fr auto;gap:6px;align-items:center}
.form-stack{display:flex;flex-direction:column;gap:12px}
.field-lbl{font-size:12.5px;font-weight:700;margin-bottom:4px;display:block}
.field-hint{font-size:11px;color:var(--ink-muted);margin-top:4px;line-height:1.4}
.seg.is-disabled{opacity:.42;pointer-events:none;filter:grayscale(.45)}
.access-dual-grid{display:grid;grid-template-columns:minmax(270px,0.92fr) minmax(0,1.28fr);gap:14px;align-items:start;margin-bottom:14px}
.access-card{
  background:var(--glass-card);
  -webkit-backdrop-filter:blur(24px) saturate(180%);backdrop-filter:blur(24px) saturate(180%);
  border:1px solid var(--border-glass);border-radius:var(--radius-card);
  box-shadow:var(--highlight-inset),var(--shadow-card);overflow:hidden;
  display:flex;flex-direction:column;
}
.access-card-pad{padding:16px}
.access-card-top{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:12px}
.access-icon{
  width:38px;height:38px;border-radius:11px;display:inline-flex;align-items:center;justify-content:center;
  border:1px solid var(--border-glass);box-shadow:var(--highlight-inset);flex-shrink:0;
}
.access-icon svg{width:19px;height:19px}
.access-icon.local{background:var(--ok-soft);color:var(--ok)}
.access-icon.public{background:var(--accent-soft);color:var(--accent)}
.access-title{font-size:16px;font-weight:750;letter-spacing:-.02em;margin:0}
.access-sub{font-size:12px;color:var(--ink-muted);margin-top:2px;margin-bottom:11px}
.endpoint-box{
  background:var(--glass-input);border:1px solid var(--divider);border-radius:10px;
  padding:9px 12px;font-family:var(--font-mono);font-size:12px;color:var(--ink-primary);
  word-break:break-all;line-height:1.45;margin-bottom:10px;min-height:38px;
  display:flex;align-items:center;
}
.endpoint-box.is-placeholder{color:var(--ink-muted);font-family:var(--font-sans);font-size:12px}
.access-foot-actions{
  display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:10px;padding-top:10px;border-top:1px solid var(--divider);
}
.access-notice{
  margin-top:10px;padding:9px 12px;border-radius:10px;font-size:12px;line-height:1.5;
  border:1px solid var(--border-glass);background:var(--glass-input);color:var(--ink-secondary);
}
.access-notice.warn{background:var(--warn-soft);color:var(--warn);border-color:transparent}
.access-notice.ok{background:var(--ok-soft);color:var(--ok);border-color:transparent}
.access-notice.bad{background:var(--bad-soft);color:var(--bad);border-color:transparent}
.hero-connect-bar{
  display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:10px;flex-wrap:wrap;
}
.hero-left{min-width:0;flex:1;display:flex;flex-direction:column;gap:7px}
.hero-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex-shrink:0}
.btn-hero{
  padding:9px 18px;font-size:13.5px;font-weight:700;border-radius:11px;min-height:40px;
  box-shadow:0 4px 14px var(--accent-soft);display:inline-flex;align-items:center;gap:7px;
}
.latency-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.latency-pill{
  display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:99px;font-size:11.5px;
  font-weight:650;background:var(--glass-input);border:1px solid var(--border-glass);color:var(--ink-secondary);
}
.latency-pill.ok{background:var(--ok-soft);color:var(--ok);border-color:transparent}
.latency-pill.bad{background:var(--bad-soft);color:var(--bad);border-color:transparent}
.tut-step-list{display:flex;flex-direction:column;gap:10px;margin-top:10px}
.tut-step{padding:12px 14px;border-radius:12px;background:var(--glass-input);border:1px solid var(--border-glass)}
.tut-step-title{font-size:13px;font-weight:700;color:var(--ink-primary);margin-bottom:4px}
.tut-step-desc{font-size:12px;color:var(--ink-secondary);line-height:1.55}
.cmd-bar{
  margin-top:8px;display:flex;align-items:center;justify-content:space-between;gap:8px;
  padding:8px 11px;border-radius:9px;background:var(--glass-elevated);border:1px solid var(--divider);
  font-family:var(--font-mono);font-size:11.5px;white-space:pre-wrap;word-break:break-word;
}

.fold-head{
  width:100%;border:0;background:transparent;padding:12px 16px;
  display:flex;align-items:center;justify-content:space-between;gap:10px;
  cursor:pointer;text-align:left;transition:background .14s ease;
}
.fold-head:hover{background:var(--bg-hover)}
.fold-arrow{display:inline-flex;align-items:center;color:var(--ink-muted);transition:transform .18s ease}
.fold-arrow.open{transform:rotate(90deg)}
.cat-group-head{
  width:100%;border:0;border-top:1px solid var(--divider);border-bottom:1px solid var(--divider);
  background:var(--glass-input);padding:8px 16px;
  display:flex;align-items:center;justify-content:space-between;gap:8px;
  cursor:pointer;text-align:left;font-size:12px;font-weight:700;color:var(--ink-muted);
  transition:background .14s ease;
}
.cat-group-head:hover{background:var(--bg-hover)}
.row.is-off{opacity:.62}

/* 多 Agent 实时群聊（清爽浅色气泡 + 专属头像） */
.nav-chat-dot{
  margin-left:auto;display:inline-flex;align-items:center;gap:4px;
  padding:1px 7px;border-radius:99px;font-size:11px;font-weight:700;
  background:var(--ok-soft);color:var(--ok);
}
.nav-chat-dot::before{content:"";width:6px;height:6px;border-radius:99px;background:#16A34A;animation:gmPulse 1.4s infinite ease-in-out}
.main-scroll.chat-mode{display:flex;flex-direction:column;overflow:hidden;padding:16px 20px}
.main-scroll.chat-mode .main-inner{flex:1;min-height:0;width:100%;max-width:1080px;display:flex;flex-direction:column}
body.mode-magnetic .main-scroll.chat-mode{padding:10px}
.chat-shell{
  flex:1;min-height:360px;display:flex;flex-direction:column;overflow:hidden;
  background:var(--bg-card);
  border:1px solid var(--border);border-radius:16px;
  box-shadow:0 2px 12px rgba(15,23,42,.04);
}
.chat-head{
  padding:10px 16px;border-bottom:1px solid var(--divider);
  display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;
  background:var(--bg-card);flex-shrink:0;
}
.chat-head-left,.chat-head-right{display:flex;align-items:center;gap:6px;flex-wrap:wrap;min-width:0}
.chat-room-sel{
  width:auto;min-width:128px;max-width:196px;padding:5px 10px;font-size:12.5px;font-weight:650;
  border-radius:10px;border:1px solid var(--border);background:var(--bg-canvas);
  outline:none;box-shadow:none;
}
.chat-room-sel:focus{border-color:var(--accent);box-shadow:0 0 0 2px var(--accent-soft)}
.chat-count-pill{
  font-size:11.5px;color:var(--ink-muted);padding:2px 8px;border-radius:99px;
  background:var(--bg-canvas);font-family:var(--font-mono);
}
.chat-presence{
  padding:7px 16px;border-bottom:1px solid var(--divider);
  display:none;align-items:center;gap:8px;flex-wrap:wrap;flex-shrink:0;
  background:var(--bg-canvas);min-height:34px;
}
.chat-body{flex:1;min-height:0;display:flex;overflow:hidden}
.chat-roster{
  width:206px;flex-shrink:0;border-right:1px solid var(--divider);
  background:var(--bg-canvas);overflow-y:auto;padding:12px 10px;
  display:flex;flex-direction:column;gap:12px;
}
.chat-roster-group{display:flex;flex-direction:column;gap:4px}
.chat-roster-title{
  display:flex;align-items:center;justify-content:space-between;
  padding:0 6px 4px;font-size:11px;font-weight:700;letter-spacing:.03em;
  color:var(--ink-muted);text-transform:uppercase;
}
.chat-roster-item{
  display:flex;align-items:center;gap:9px;width:100%;text-align:left;
  padding:7px 8px;border-radius:10px;border:1px solid transparent;
  background:transparent;cursor:pointer;color:var(--ink-primary);
  transition:background .14s ease,border-color .14s ease;
}
.chat-roster-item:hover{background:var(--bg-card);border-color:var(--border)}
.chat-roster-item.is-active{
  background:var(--bg-card);border-color:var(--accent);
  box-shadow:0 1px 4px rgba(15,23,42,.06);
}
.chat-roster-info{min-width:0;flex:1;display:flex;flex-direction:column;gap:2px}
.chat-roster-name{
  font-size:12.5px;font-weight:700;color:var(--ink-primary);
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
}
.chat-roster-sub{
  display:flex;align-items:center;gap:5px;font-size:11px;color:var(--ink-muted);
}
.chat-roster-dot{width:7px;height:7px;border-radius:99px;flex-shrink:0;background:var(--ink-muted);opacity:.38}
.chat-roster-dot.online{background:#16A34A;opacity:1;animation:gmPulse 1.4s infinite ease-in-out}
.chat-roster-cnt{
  font-size:11px;font-family:var(--font-mono);color:var(--ink-muted);
  padding:1px 6px;border-radius:99px;background:rgba(15,23,42,.05);flex-shrink:0;
}
[data-theme="native-dark"] .chat-roster-cnt{background:rgba(255,255,255,.08)}
.chat-main-col{flex:1;min-width:0;display:flex;flex-direction:column;overflow:hidden}
.chat-board{flex-shrink:0;border-bottom:1px solid var(--divider);background:var(--bg-card);max-height:34vh;overflow:auto}
.chat-board details>summary{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 14px;cursor:pointer;list-style:none;font-size:12px;font-weight:700;color:var(--ink-primary)}
.chat-board details>summary::-webkit-details-marker{display:none}
.chat-board details>summary::before{content:"＋";font-size:11px;color:var(--ink-muted)}
.chat-board details[open]>summary::before{content:"−"}
.chat-board-summary-meta,.chat-board-meta{font-size:10.5px;font-weight:500;color:var(--ink-muted)}
.chat-board-content{padding:0 12px 10px}
.chat-board-note{padding:6px 9px;margin:0 0 8px;border-radius:8px;background:var(--accent-soft);font-size:11px;white-space:pre-wrap;overflow-wrap:anywhere}
.chat-board-actions{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:3px 0 7px;font-size:10.5px;color:var(--ink-muted)}
.chat-board-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:7px}
.chat-board-task{min-width:0;padding:8px 9px;border:1px solid var(--border);border-radius:10px;background:var(--bg-canvas)}
.chat-board-task-head{display:flex;align-items:flex-start;justify-content:space-between;gap:8px;font-size:11.5px;color:var(--ink-primary)}
.chat-board-task-head strong{min-width:0;overflow-wrap:anywhere}
.chat-board-status{flex-shrink:0;padding:1px 6px;border-radius:99px;background:var(--accent-soft);color:var(--accent);font-size:10px}
.chat-board-meta{margin-top:3px;overflow-wrap:anywhere}
.chat-board-copy{margin-top:5px;font-size:10.5px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ink-primary)}
.chat-board-task-actions{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}
.chat-board-empty{padding:8px 0;color:var(--ink-muted);font-size:11px}
.chat-task-form{display:flex;flex-direction:column;gap:8px}
.chat-task-form label{display:flex;flex-direction:column;gap:4px;font-size:11px;font-weight:650}
.chat-task-form .input{width:100%;font-size:12px}
.chat-task-delivery{max-height:55vh;overflow:auto;font-size:12px;line-height:1.55;overflow-wrap:anywhere;white-space:pre-wrap}
.chat-task-delivery p{margin:0 0 9px}
.chat-filter-bar{
  display:none;align-items:center;justify-content:space-between;gap:8px;
  padding:6px 16px;border-bottom:1px solid var(--divider);
  background:var(--accent-soft);color:var(--accent);font-size:12px;font-weight:600;
}
.chat-filter-bar.open{display:flex}
.chat-presence-idle{
  display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--ink-muted);
}
.chat-presence-idle::before{
  content:"";width:7px;height:7px;border-radius:99px;background:var(--ink-muted);opacity:.38;
}
.chat-pchip{
  display:inline-flex;align-items:center;gap:6px;padding:2px 10px 2px 3px;border-radius:99px;
  background:var(--bg-card);border:1px solid var(--border);
  font-size:12px;font-weight:600;color:var(--ink-primary);
}
.chat-pchip.is-wait{border-color:rgba(22,163,74,.38);background:var(--ok-soft);color:var(--ok)}
.chat-stream{
  flex:1;min-height:0;overflow-y:auto;padding:20px 22px 18px;
  display:flex;flex-direction:column;gap:18px;
  background:#FAF8F4;
}
[data-theme="cupertino-light"] .chat-stream{background:#F7F7F9}
[data-theme="warm-paper"] .chat-stream{background:#F7F4ED}
[data-theme="nordic-mist"] .chat-stream{background:#F3F6FA}
[data-theme="native-dark"] .chat-stream{background:#181A1F}
.chat-empty{
  margin:auto;max-width:460px;padding:24px 22px;border-radius:16px;
  background:var(--bg-card);border:1px solid var(--border);
  box-shadow:0 2px 10px rgba(15,23,42,.04);
  display:flex;flex-direction:column;gap:10px;text-align:left;
}
.chat-empty-title{font-size:15px;font-weight:750;color:var(--ink-primary)}
.chat-empty-step{font-size:12.5px;color:var(--ink-muted);line-height:1.65}
.chat-msg{display:flex;align-items:flex-start;gap:11px;max-width:86%;min-width:0}
.chat-msg.is-agent{align-self:flex-start}
.chat-msg.is-me{align-self:flex-end;flex-direction:row-reverse}
.chat-avatar{
  position:relative;width:34px;height:34px;border-radius:11px;flex-shrink:0;margin-top:2px;
  display:inline-flex;align-items:center;justify-content:center;
  color:#FFFFFF;font-weight:750;font-size:13px;letter-spacing:-.02em;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.26),0 1px 4px rgba(15,23,42,.12);
  user-select:none;
}
.chat-avatar.sm{width:20px;height:20px;border-radius:6px;font-size:10px;margin-top:0;box-shadow:none}
.chat-avatar svg{width:17px;height:17px}
.chat-avatar.sm svg{width:12px;height:12px}
.chat-wait-dot{
  position:absolute;right:-2px;bottom:-2px;width:10px;height:10px;border-radius:99px;
  background:#16A34A;border:2px solid var(--bg-card);animation:gmPulse 1.4s infinite ease-in-out;
}
.chat-msg-col{display:flex;flex-direction:column;gap:5px;min-width:0;max-width:100%}
.chat-msg.is-me .chat-msg-col{align-items:flex-end}
.chat-meta{
  display:flex;align-items:center;gap:7px;flex-wrap:wrap;
  font-size:11.5px;color:var(--ink-muted);padding:0 2px;line-height:1.3;
}
.chat-msg.is-me .chat-meta{justify-content:flex-end}
.chat-sender-name{font-weight:700;color:var(--ink-primary);font-size:12.5px}
.chat-role-tag{
  padding:1px 6px;border-radius:6px;font-size:10.5px;font-weight:650;
  background:var(--accent-soft);color:var(--accent);
}
.chat-via-tag{
  padding:1px 6px;border-radius:6px;font-size:10.5px;font-weight:550;
  background:rgba(15,23,42,.05);color:var(--ink-muted);font-family:var(--font-mono);
}
[data-theme="native-dark"] .chat-via-tag{background:rgba(255,255,255,.08)}
.chat-reply-action{
  border:0;background:transparent;padding:1px 6px;font-size:11px;font-weight:600;
  color:var(--ink-muted);cursor:pointer;border-radius:6px;opacity:0;
  transition:opacity .14s ease,background .14s ease,color .14s ease;
}
.chat-msg:hover .chat-reply-action,.chat-reply-action:focus-visible{opacity:1}
.chat-reply-action:hover{background:rgba(15,23,42,.06);color:var(--accent)}
.chat-bubble{
  padding:12px 16px;font-size:13.5px;line-height:1.65;color:var(--ink-primary);
  background:var(--sender-bubble-bg, #FFFFFF);border:1px solid var(--sender-bubble-border, rgba(31,29,26,.08));
  border-left:3px solid var(--sender-accent, rgba(31,29,26,.18));
  border-radius:4px 16px 16px 16px;
  word-break:break-word;max-width:100%;
  box-shadow:0 1px 3px rgba(15,23,42,.04);
}
[data-theme="warm-paper"] .chat-bubble{background:var(--sender-bubble-bg, #FFFDF9);border-color:var(--sender-bubble-border, rgba(68,56,40,.10));border-left-color:var(--sender-accent, rgba(68,56,40,.22))}
[data-theme="nordic-mist"] .chat-bubble{background:var(--sender-bubble-bg, #FFFFFF);border-color:var(--sender-bubble-border, rgba(15,23,42,.08));border-left-color:var(--sender-accent, rgba(15,23,42,.18))}
[data-theme="native-dark"] .chat-bubble{background:#252830;border-color:rgba(255,255,255,.08);border-left-color:var(--sender-accent, rgba(255,255,255,.25));color:#F5F5F7}
.chat-msg.is-me .chat-bubble{
  background:#EBF4FF;border:1px solid rgba(37,99,235,.16);color:#0F172A;
  border-radius:16px 4px 16px 16px;
}
[data-theme="native-dark"] .chat-msg.is-me .chat-bubble{
  background:#1E3A5F;border:1px solid rgba(59,130,246,.32);color:#F5F5F7;
}
.chat-quote{
  margin-bottom:8px;padding:6px 10px;border-left:2.5px solid rgba(100,116,139,.45);
  border-radius:0 8px 8px 0;background:rgba(15,23,42,.035);
  font-size:12px;color:var(--ink-muted);line-height:1.45;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:100%;
}
[data-theme="native-dark"] .chat-quote{background:rgba(255,255,255,.05);border-left-color:rgba(148,163,184,.5)}
.chat-code-wrap{
  margin:8px 0;border-radius:11px;overflow:hidden;
  border:1px solid rgba(31,29,26,.08);background:#F5F3EE;
}
[data-theme="cupertino-light"] .chat-code-wrap{background:#F4F5F7;border-color:rgba(15,23,42,.08)}
[data-theme="nordic-mist"] .chat-code-wrap{background:#F1F5F9;border-color:rgba(15,23,42,.08)}
[data-theme="native-dark"] .chat-code-wrap{background:#181B21;border-color:rgba(255,255,255,.09)}
.chat-code-head{
  display:flex;align-items:center;justify-content:space-between;gap:8px;
  padding:5px 10px;border-bottom:1px solid rgba(15,23,42,.06);
  font-size:11px;color:var(--ink-muted);font-family:var(--font-mono);
}
[data-theme="native-dark"] .chat-code-head{border-bottom-color:rgba(255,255,255,.08)}
.chat-code-copy{
  border:0;background:transparent;color:var(--ink-muted);font-size:11px;font-weight:600;
  cursor:pointer;padding:1px 6px;border-radius:5px;
  transition:background .14s ease,color .14s ease;
}
.chat-code-copy:hover{background:rgba(15,23,42,.07);color:var(--ink-primary)}
.chat-code-block{
  margin:0;padding:10px 12px;
  background:transparent;font-family:var(--font-mono);font-size:12px;
  line-height:1.55;overflow:auto;max-height:360px;white-space:pre;
}
.chat-inline-code{
  padding:1px 6px;border-radius:5px;background:rgba(15,23,42,.06);
  font-family:var(--font-mono);font-size:12px;
}
[data-theme="native-dark"] .chat-inline-code{background:rgba(255,255,255,.1)}
.chat-compose{
  padding:10px 16px 12px;border-top:1px solid var(--divider);
  background:var(--bg-card);flex-shrink:0;
  display:flex;flex-direction:column;gap:8px;
}
.chat-reply-bar{
  display:none;align-items:center;justify-content:space-between;gap:8px;
  padding:5px 10px;border-radius:9px;background:var(--accent-soft);
  color:var(--accent);font-size:12px;font-weight:600;
}
.chat-reply-bar.open{display:flex}
.chat-composer-box{
  display:flex;align-items:flex-end;gap:8px;
  padding:6px 8px 6px 10px;border-radius:14px;
  background:var(--bg-canvas);border:1px solid var(--border);
  transition:border-color .15s ease,box-shadow .15s ease,background .15s ease;
}
.chat-composer-box:focus-within{
  background:var(--bg-card);border-color:var(--accent);box-shadow:0 0 0 3px var(--accent-soft);
}
.chat-sender-inp{
  width:72px;flex-shrink:0;padding:5px 8px;font-size:12px;font-weight:600;
  border:0;border-radius:8px;background:rgba(15,23,42,.055);color:var(--ink-primary);
  text-align:center;outline:none;height:30px;
}
[data-theme="native-dark"] .chat-sender-inp{background:rgba(255,255,255,.08)}
.chat-msg-inp{
  flex:1;min-height:30px;max-height:120px;resize:none;border:0;background:transparent;
  padding:4px 4px;line-height:1.5;font-size:13.5px;color:var(--ink-primary);outline:none;
  box-shadow:none;
}
.chat-send-btn{height:30px;padding:0 14px;border-radius:9px;flex-shrink:0}
body.mode-magnetic .chat-msg{max-width:94%}
body.mode-magnetic .chat-sender-inp{width:58px}
body.mode-magnetic .chat-stream{padding:12px 12px 14px;gap:14px}
body.mode-magnetic .chat-roster{display:none}
body.mode-magnetic .chat-presence{display:flex}
@media (max-width:780px){
  .chat-roster{display:none}
  .chat-presence{display:flex}
}

body.mode-magnetic .sidebar{display:none}
body.mode-magnetic .magnetic-tabs{display:flex}
body.mode-magnetic .main-scroll{padding:12px}
body.mode-magnetic .grid-4{grid-template-columns:repeat(2,minmax(0,1fr))}
body.mode-magnetic .grid-2,body.mode-magnetic .swatch-grid,body.mode-magnetic .access-dual-grid{grid-template-columns:1fr}
@media (max-width:740px){
  .access-dual-grid{grid-template-columns:1fr}
}
@media (max-width:540px){
  .sidebar{display:none}
  .magnetic-tabs{display:flex}
  .main-scroll{padding:12px}
  .grid-4{grid-template-columns:repeat(2,minmax(0,1fr))}
  .grid-2,.swatch-grid{grid-template-columns:1fr}
}
@media (prefers-reduced-motion:reduce){
  *{transition:none !important;animation:none !important}
}
</style>
</head>
<body data-lang="__LANG__" data-theme="__THEME__" class="mode-desktop">
<div class="shell">
  <header class="topbar">
    <div class="top-left">
      <div class="brand">
        <span class="brand-badge"><svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6l7-3z"/></svg></span>
        <span id="brandName">GeminiMate</span>
      </div>
      <span class="pill" id="statusPill"><span class="dot" id="statusDot"></span><span id="statusText">...</span></span>
    </div>
    <div class="top-right">
      <button class="btn sm" id="btnReadonly" type="button"></button>
      <button class="btn sm danger" id="btnHalt" type="button"></button>
      <button class="btn sm" id="btnMagnetic" type="button"></button>
    </div>
  </header>

  <nav class="magnetic-tabs" id="magTabs"></nav>

  <div class="workspace-body">
    <aside class="sidebar" id="sidebar"></aside>
    <div class="content-wrap">
      <div class="pending-bar" id="pendingBar"></div>
      <main class="main-scroll">
        <div class="main-inner" id="mainPanel"></div>
      </main>
      <footer class="composer" id="composerBar">
        <div class="tpl-row" id="tplRow"></div>
        <div class="composer-row">
          <input class="input" id="steerInput" type="text">
          <button class="btn warn sm" id="btnSteerHalt" type="button"></button>
          <button class="btn primary sm" id="btnSendSteer" type="button"></button>
        </div>
      </footer>
    </div>
  </div>
</div>

<div class="modal-mask" id="gmModal" role="dialog" aria-modal="true">
  <div class="modal-card">
    <div class="modal-head">
      <div style="display:flex;flex-direction:column;gap:2px;min-width:0">
        <span id="modalTitle"></span>
        <span id="modalSub" class="row-sub mono" style="margin:0;display:none"></span>
      </div>
      <div style="display:flex;align-items:center;gap:6px;flex-shrink:0">
        <button class="help-dot" id="modalHelpBtn" type="button" style="display:none">?</button>
        <button class="btn sm" id="modalCloseBtn" type="button">✕</button>
      </div>
    </div>
    <div id="modalHelpDrawer" class="modal-help-box" style="display:none"></div>
    <div class="modal-body" id="modalBody"></div>
    <div class="modal-foot" id="modalFoot"></div>
  </div>
</div>
<div class="toast" id="gmToast"></div>

<script>
(function(){
const I18N = __I18N_JSON__;
const THEME_LIST = __THEMES_JSON__;
const ICONS = {
  activity: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
  chat: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>',
  ledger: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 3v18h18"/><rect x="7" y="10" width="3" height="7" rx="1"/><rect x="12" y="6" width="3" height="11" rx="1"/><rect x="17" y="13" width="3" height="4" rx="1"/></svg>',
  timemachine: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/></svg>',
  workspaces: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  rules: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>',
  tunnel: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8"/><path d="M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>',
  permissions: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v6c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6l7-3z"/><path d="M9.5 12.5l1.8 1.8 3.5-3.8"/></svg>',
  tools: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/></svg>',
  skills: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.9 4.6L18.5 9l-4.6 1.9L12 15.5l-1.9-4.6L5.5 9l4.6-1.4z"/><path d="M19 16l.8 1.8 1.8.8-1.8.8-.8 1.8-.8-1.8-1.8-.8 1.8-.8z"/></svg>',
  mcps: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="6" height="6" rx="1.5"/><rect x="14" y="4" width="6" height="6" rx="1.5"/><rect x="9" y="14" width="6" height="6" rx="1.5"/><path d="M7 10v2h10v-2M12 12v2"/></svg>',
  remote: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/><polyline points="7 9 9.5 11 7 13"/><line x1="11.5" y1="13" x2="15" y2="13"/></svg>',
  preferences: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.09a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.09a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
  lock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="9" rx="2"/><path d="M8 11V7a4 4 0 1 1 8 0v4"/></svg>',
  stop: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><rect x="9" y="9" width="6" height="6" rx="1"/></svg>',
  magnet: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M6 15V9a6 6 0 0 1 12 0v6"/><path d="M6 15v3a2 2 0 0 0 2 2h1v-5H6zm12 0v3a2 2 0 0 1-2 2h-1v-5h3z"/></svg>',
  expand: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>',
  folder: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
  bolt: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
  file: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>',
  globe: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3.6 9h16.8M3.6 15h16.8"/><path d="M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>',
  edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
  eye: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>',
  localDevice: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>',
  publicArrow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><line x1="7" y1="17" x2="17" y2="7"/><polyline points="8 7 17 7 17 16"/></svg>',
  github: '<svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27s1.36.09 2 .27c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8"/></svg>',
  chevron: '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"/></svg>',
};

const STATE = {
  lang: document.body.dataset.lang || "zh-CN",
  theme: document.body.dataset.theme || "cupertino-light",
  section: "activity",
  magnetic: false,
  period: "7d",
  activityQuery: "",
  activityCat: "all",
  collapseReads: true,
  showTunnelLogs: false,
  builtinBoxOpen: localStorage.getItem("gm_builtin_open") !== "0",
  collapsedCats: {},
  skillQuery: "",
  skillAgent: "all",
  skillGroupBy: localStorage.getItem("gm_skill_groupby") || "series",
  collapsedSkillGroups: {},
  mcpQuery: "",
  mcpSortAsc: localStorage.getItem("gm_mcp_sort") !== "desc",
  mcpClosedOpen: false,
  expandedMcpTools: {},
  sshChecking: {},
  sshAutoProbedAt: 0,
  tunnelTutTab: null,
  tunnelTutOpen: localStorage.getItem("gm_tut_open") !== "0",
  tunnelStarting: false,
  tunnelPinging: false,
  tunnelPingedAt: 0,
  showBasicPwd: false,
  showOauthPwd: false,
  data: null,
  events: [],
  chatRoom: localStorage.getItem("gm_chat_room") || "general",
  chatSender: localStorage.getItem("gm_chat_sender") || "",
  chatData: null,
  chatRoomGeneration: 0,
  chatRequestSequence: 0,
  chatSwitchPending: false,
  chatDrafts: new Map(),
  chatBoardCollapsed: false,
  chatBoardExpanded: false,
  chatReplyTo: null,
  ledger: null,
  snapshots: [],
  extensions: null,
};

function $(sel){ return document.querySelector(sel); }
function t(key){ const dict = I18N[STATE.lang] || I18N["zh-CN"]; return dict[key] || key; }
function esc(v){ return String(v == null ? "" : v).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;"); }
function nativeBridge(){ return window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.gmNative ? window.webkit.messageHandlers.gmNative : null; }
function switchControl(id, checked, attrs){
  return `<label class="gm-switch"><input type="checkbox" ${id?`id="${esc(id)}"`:""} ${attrs||""} ${checked?"checked":""}><span class="gm-track"></span></label>`;
}

let toastTimer = null;
function showToast(msg, isError){
  const el = $("#gmToast");
  const flat = String(msg == null ? "" : msg).replace(/[\r\n]+/g, " ").trim();
  const clamped = flat.length > 120 ? flat.slice(0, 119).trimEnd() + "…" : flat;
  el.textContent = clamped;
  el.classList.toggle("err", !!isError);
  el.classList.add("open");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("open"), isError ? 4200 : 2200);
}

async function runAction(btn, fn){
  if(btn) btn.disabled = true;
  try{
    return await fn();
  }catch(err){
    showToast(err && err.message ? err.message : String(err), true);
  }finally{
    if(btn) btn.disabled = false;
  }
}

function syncNativeAppearance(){
  const bridge = nativeBridge();
  if(bridge){
    try{ bridge.postMessage({action:"setAppearance", dark: STATE.theme === "native-dark"}); }catch(_e){}
  }
}

function copyText(text){
  const bridge = nativeBridge();
  if(bridge){
    try{ bridge.postMessage({action:"copy", text:String(text)}); showToast(t("copied")); return; }catch(_e){}
  }
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(String(text)).then(() => showToast(t("copied"))).catch(() => {});
  }
}

let oauthPollTimer = null;
function stopOAuthPoll(){
  if(oauthPollTimer){ clearInterval(oauthPollTimer); oauthPollTimer = null; }
}
function openExternalUrl(url){
  const bridge = nativeBridge();
  if(bridge){
    try{ bridge.postMessage({action:"openExternal", url:String(url)}); return; }catch(_e){}
  }
  window.open(String(url), "_blank", "noopener");
}

function setModalSubtitle(text){
  const el = $("#modalSub");
  if(!el) return;
  if(text){ el.textContent = text; el.style.display = "block"; }
  else { el.textContent = ""; el.style.display = "none"; }
}
function setModalHelp(htmlContent){
  const btn = $("#modalHelpBtn");
  const drawer = $("#modalHelpDrawer");
  if(!btn || !drawer) return;
  drawer.style.display = "none";
  if(htmlContent){
    drawer.innerHTML = htmlContent;
    btn.style.display = "inline-flex";
    btn.onclick = () => { drawer.style.display = drawer.style.display === "none" ? "block" : "none"; };
  } else {
    drawer.innerHTML = "";
    btn.style.display = "none";
    btn.onclick = null;
  }
}

function openModal(title, bodyHtml, buttons){
  stopOAuthPoll();
  setModalSubtitle("");
  setModalHelp("");
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = bodyHtml;
  const foot = $("#modalFoot");
  foot.style.justifyContent = "flex-end";
  foot.innerHTML = "";
  (buttons || [{label: t("btn_close"), cls:"btn", onClick: closeModal}]).forEach(btn => {
    const el = document.createElement("button");
    el.type = "button";
    el.className = btn.cls || "btn";
    el.textContent = btn.label;
    el.onclick = () => btn.onClick && runAction(el, async () => btn.onClick());
    foot.appendChild(el);
  });
  $("#gmModal").classList.add("open");
}
function closeModal(){ stopOAuthPoll(); setModalHelp(""); $("#gmModal").classList.remove("open"); }
$("#modalCloseBtn").onclick = closeModal;
$("#gmModal").onclick = e => { if(e.target === $("#gmModal")) closeModal(); };

async function api(url, opts){
  const res = await fetch(url, opts || {});
  const payload = await res.json().catch(() => ({}));
  if(!res.ok) throw new Error(payload.error || ("HTTP " + res.status));
  return payload;
}
async function postApi(url, body){
  return api(url, {method:"POST", headers:{"Content-Type":"application/json", "X-GeminiMate-CSRF":"1"}, body: JSON.stringify(body || {})});
}

function isEditingForm(){
  const active = document.activeElement;
  if(!active) return false;
  const panel = $("#mainPanel");
  return !!(panel && panel.contains(active) && /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName));
}

const GROUPS = [
  {title:"group_monitor", items:[["activity","nav_activity"],["chat","nav_chat"],["ledger","nav_ledger"],["timemachine","nav_timemachine"]]},
  {title:"group_workspace", items:[["workspaces","nav_workspaces"],["rules","nav_rules"]]},
  {title:"group_security", items:[["tunnel","nav_tunnel"],["permissions","nav_permissions"]]},
  {title:"group_ai", items:[["tools","nav_tools"],["skills","nav_skills"],["mcps","nav_mcps"],["remote","nav_remote"]]},
  {title:"group_system", items:[["preferences","nav_preferences"]]},
];
const MAG_TABS = [["activity","tab_activity"],["chat","tab_chat"],["timemachine","tab_timemachine"],["workspaces","tab_tasks"],["tunnel","tab_quick"]];

function renderChrome(){
  const g = (STATE.data && STATE.data.guard) || {};
  const dot = $("#statusDot");
  const text = $("#statusText");
  dot.className = "dot";
  if(g.halted){ dot.classList.add("halted"); text.textContent = t("status_halted"); }
  else if(g.read_only){ dot.classList.add("readonly"); text.textContent = t("status_readonly"); }
  else if(g.pending && g.pending.length){ dot.classList.add("pending"); text.textContent = t("status_pending"); }
  else if(g.running){ dot.classList.add("running"); text.textContent = t("status_running"); }
  else { text.textContent = t("status_ready"); }

  $("#btnReadonly").innerHTML = ICONS.lock + `<span>${esc(g.read_only ? t("btn_unlock") : t("btn_readonly"))}</span>`;
  $("#btnHalt").innerHTML = ICONS.stop + `<span>${esc(g.halted ? t("btn_resume") : t("btn_halt"))}</span>`;
  $("#btnMagnetic").innerHTML = (STATE.magnetic ? ICONS.expand : ICONS.magnet) + `<span>${esc(STATE.magnetic ? t("mode_expand") : t("mode_magnetic"))}</span>`;
  $("#steerInput").placeholder = t("composer_placeholder");
  $("#btnSteerHalt").innerHTML = ICONS.bolt + `<span>${esc(t("btn_steer_halt"))}</span>`;
  $("#btnSendSteer").textContent = t("btn_send");

  const tplRow = $("#tplRow");
  tplRow.innerHTML = "";
  ["tpl_explain","tpl_options","tpl_test"].forEach(k => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "btn sm"; b.textContent = t(k);
    b.onclick = () => { $("#steerInput").value = t(k); $("#steerInput").focus(); };
    tplRow.appendChild(b);
  });

  const side = $("#sidebar");
  const ver = (STATE.data && STATE.data.version) || "";
  const repoUrl = (STATE.data && STATE.data.repo_url) || "";
  const chatWait = Number((STATE.data && STATE.data.chat && STATE.data.chat.waiting_count) || 0);
  const navHtml = GROUPS.map(grp => `<div class="nav-group"><div class="nav-group-title">${esc(t(grp.title))}</div>` +
    grp.items.map(([id, key]) => {
      const waitTag = (id === "chat" && chatWait > 0) ? `<span class="nav-chat-dot">${chatWait}</span>` : "";
      return `<button type="button" class="nav-btn ${STATE.section===id?"on":""}" data-sec="${id}">${ICONS[id]||""}<span>${esc(t(key))}</span>${waitTag}</button>`;
    }).join("") +
    `</div>`).join("");
  const footerHtml = `<div class="sidebar-footer">` +
    `<span class="badge mono" id="sidebarVersion">${ver ? "v" + esc(ver) : "GeminiMate"}</span>` +
    `<button type="button" class="btn sm" id="btnRepoGithub" title="${esc(t("sidebar_github_tip"))}" aria-label="${esc(t("sidebar_github_tip"))}" ${repoUrl ? "" : "disabled"}>${ICONS.github}<span>GitHub</span></button>` +
    `</div>`;
  side.innerHTML = `<div class="sidebar-nav">${navHtml}</div>${footerHtml}`;
  side.querySelectorAll("[data-sec]").forEach(btn => { btn.onclick = () => switchSection(btn.dataset.sec); });
  const ghBtn = $("#btnRepoGithub");
  if(ghBtn){ ghBtn.onclick = () => { const u = STATE.data && STATE.data.repo_url; if(u) openExternalUrl(u); }; }

  const mag = $("#magTabs");
  mag.innerHTML = MAG_TABS.map(([id, key]) => `<button type="button" class="mag-tab ${STATE.section===id?"on":""}" data-sec="${id}">${ICONS[id]||""}<span>${esc(t(key))}</span></button>`).join("");
  mag.querySelectorAll("[data-sec]").forEach(btn => { btn.onclick = () => switchSection(btn.dataset.sec); });

  const compBar = $("#composerBar");
  if(compBar) compBar.style.display = STATE.section === "chat" ? "none" : "";
  const scrollWrap = $(".main-scroll");
  if(scrollWrap) scrollWrap.classList.toggle("chat-mode", STATE.section === "chat");

  renderPendingBar();
}

function renderPendingBar(){
  const bar = $("#pendingBar");
  const pending = (STATE.data && STATE.data.guard && STATE.data.guard.pending) || [];
  if(!pending.length){ bar.classList.remove("open"); bar.innerHTML = ""; return; }
  const item = pending[0];
  bar.classList.add("open");
  bar.innerHTML = `<div><div class="row-title">${esc(t("pending_title"))}</div><div class="row-sub mono">${esc(item.tool)}: ${esc(item.target)}</div></div>` +
    `<div style="display:flex;gap:6px;flex-wrap:wrap">` +
    `<button type="button" class="btn primary sm" data-act="allow">${esc(t("approve_once"))}</button>` +
    `<button type="button" class="btn sm" data-act="allow_session">${esc(t("approve_session"))}</button>` +
    `<button type="button" class="btn danger sm" data-act="deny">${esc(t("approve_deny"))}</button>` +
    `</div>`;
  bar.querySelectorAll("[data-act]").forEach(btn => {
    btn.onclick = () => runAction(btn, async () => {
      await postApi("/api/approvals/" + encodeURIComponent(item.id), {decision: btn.dataset.act});
      await refreshAll();
    });
  });
}

function secHeader(titleKey, helpKey){
  const helpBtn = helpKey ? `<button type="button" class="help-dot" title="${esc(t(helpKey))}" data-help="${esc(t(helpKey))}">?</button>` : "";
  return `<div class="sec-head"><h1 class="sec-title">${esc(t(titleKey))}${helpBtn}</h1><div id="secRight"></div></div>`;
}

function bindHelpDots(){
  $("#mainPanel").querySelectorAll("[data-help]").forEach(el => {
    el.onclick = () => openModal("?", `<p style="margin:0">${esc(el.dataset.help)}</p>`);
  });
}

function formatDiff(diffText){
  if(!diffText) return "<div class='row-sub'>No diff</div>";
  return "<div class='diff-box'>" + diffText.split("\n").map(line => {
    if(line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-add">${esc(line)}</span>`;
    if(line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-del">${esc(line)}</span>`;
    return `<span>${esc(line)}</span>`;
  }).join("\n") + "</div>";
}

async function switchSection(sec){
  if(STATE.section === "chat"){
    STATE.chatRequestSequence++;
    STATE.chatSwitchPending = false;
  }
  STATE.section = sec;
  renderChrome();
  try{
    if(sec === "chat") await loadChat();
    if(sec === "ledger") await loadLedger();
    if(sec === "timemachine") await loadSnapshots();
    if(["skills","mcps","remote","tools"].includes(sec)) await loadExtensions();
  }catch(err){
    showToast(err.message, true);
  }
  if(STATE.section === sec) renderSection();
}

function renderActivity(){
  const panel = $("#mainPanel");
  let items = (STATE.events || []).slice().reverse();
  if(STATE.activityCat !== "all"){
    items = items.filter(ev => {
      if(STATE.activityCat === "write") return ["write","edit","restore"].includes(ev.tool);
      return ev.tool === STATE.activityCat;
    });
  }
  if(STATE.activityQuery.trim()){
    const q = STATE.activityQuery.trim().toLowerCase();
    items = items.filter(ev => `${ev.tool||""} ${ev.target||""} ${ev.reason||""}`.toLowerCase().includes(q));
  }
  const grouped = [];
  items.forEach(ev => {
    if(STATE.collapseReads && ev.tool === "read" && grouped.length && grouped[grouped.length - 1]._readGroup){
      grouped[grouped.length - 1].items.push(ev);
    } else if(STATE.collapseReads && ev.tool === "read"){
      grouped.push({_readGroup:true, items:[ev]});
    } else {
      grouped.push(ev);
    }
  });

  panel.innerHTML = secHeader("nav_activity") +
    `<div class="card card-pad" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">` +
    `<input class="input" id="actSearch" style="flex:1;min-width:160px" value="${esc(STATE.activityQuery)}" placeholder="${esc(t("search_placeholder"))}">` +
    `<div class="seg">${[["all","filter_all"],["write","filter_write"],["bash","filter_bash"],["read","filter_read"]].map(([c,k]) => `<button type="button" class="${STATE.activityCat===c?"on":""}" data-cat="${c}">${esc(t(k))}</button>`).join("")}</div>` +
    `<label class="gm-switch-row">${switchControl("chkCollapse", STATE.collapseReads, "")}<span>${esc(t("collapse_reads"))}</span></label>` +
    `<button type="button" class="btn sm" id="btnExportReport">${esc(t("export_report"))}</button>` +
    `</div>` +
    `<div class="card">${grouped.length ? grouped.map(item => {
      if(item._readGroup){
        return `<div class="row"><div><div class="row-title">read × ${item.items.length}</div><div class="row-sub mono">${esc(item.items.map(x => x.target).slice(0,3).join(", "))}</div></div><span class="badge">read</span></div>`;
      }
      const when = new Date((item.timestamp || 0) * 1000).toLocaleTimeString();
      const badgeCls = item.denied ? "bad" : (item.rolled_back ? "warn" : "ok");
      const delta = (item.added || item.removed) ? ` (+${item.added||0} / -${item.removed||0})` : "";
      const dur = item.duration_ms ? ` · ${item.duration_ms}ms` : "";
      const snapBtn = item.snapshot_id ? `<button type="button" class="btn sm" data-snap="${esc(item.snapshot_id)}">${esc(t("tm_diff"))}</button>` : "";
      const logBtn = item.full_log ? `<button type="button" class="btn sm" data-log="${esc(item.full_log)}">Log</button>` : "";
      return `<div class="row"><div><div class="row-title"><span class="badge ${badgeCls}">${esc(item.tool||"sys")}</span> ${esc(item.target||"")}${esc(delta)}</div><div class="row-sub">${esc(when)}${esc(dur)}${item.reason?" · "+esc(item.reason):""}</div></div><div style="display:flex;gap:6px">${snapBtn}${logBtn}</div></div>`;
    }).join("") : `<div class="card-pad row-sub">${esc(t("no_events"))}</div>`}</div>`;

  $("#actSearch").oninput = e => {
    const pos = e.target.selectionStart;
    STATE.activityQuery = e.target.value;
    renderActivity();
    const box = $("#actSearch");
    if(box){ box.focus(); if(typeof pos === "number") box.setSelectionRange(pos, pos); }
  };
  panel.querySelectorAll("[data-cat]").forEach(b => { b.onclick = () => { STATE.activityCat = b.dataset.cat; renderActivity(); }; });
  $("#chkCollapse").onchange = e => { STATE.collapseReads = e.target.checked; renderActivity(); };
  bindReportButton($("#btnExportReport"));
  panel.querySelectorAll("[data-snap]").forEach(btn => {
    btn.onclick = () => runAction(btn, async () => {
      const diff = await api("/api/snapshots/diff?id=" + encodeURIComponent(btn.dataset.snap));
      openModal(t("tm_diff"), diff.binary ? "<p>Binary file</p>" : formatDiff(diff.diff));
    });
  });
  panel.querySelectorAll("[data-log]").forEach(btn => {
    btn.onclick = () => runAction(btn, async () => {
      const res = await fetch("/api/logs?name=" + encodeURIComponent(btn.dataset.log));
      const txt = await res.text();
      openModal("Log", `<textarea class="mono" rows="16" readonly>${esc(txt)}</textarea>`);
    });
  });
}

function bindReportButton(btn){
  btn.onclick = () => runAction(btn, async () => {
    const res = await api("/api/report?period=" + encodeURIComponent(STATE.period));
    openModal(t("export_report"), `<textarea rows="12" readonly>${esc(res.markdown)}</textarea>`, [
      {label: t("btn_copy"), cls:"btn primary", onClick: () => copyText(res.markdown)},
      {label: t("btn_close"), cls:"btn", onClick: closeModal},
    ]);
  });
}

function renderLedger(){
  const panel = $("#mainPanel");
  const l = STATE.ledger || {calls:0, net_lines:0, duration_ms:0, denied:0, rolled_back:0, daily:[], projects:[], slow_commands:[]};
  const maxDay = Math.max(1, ...(l.daily || []).map(d => d.count || 0));
  panel.innerHTML = secHeader("nav_ledger") +
    `<div class="card card-pad" style="display:flex;justify-content:space-between;align-items:center"><div class="seg">${[["7d","period_7d"],["30d","period_30d"],["all","period_all"]].map(([p,k]) => `<button type="button" class="${STATE.period===p?"on":""}" data-per="${p}">${esc(t(k))}</button>`).join("")}</div><button type="button" class="btn sm" id="btnRefLedger">${esc(t("btn_refresh"))}</button></div>` +
    `<div class="grid-4">` +
    `<div class="kpi"><div class="kpi-label">${esc(t("kpi_calls"))}</div><div class="kpi-val">${l.calls||0}</div><div class="row-sub">${esc(t("kpi_failed_calls"))} · ${l.failed ?? "—"}</div></div>` +
    `<div class="kpi"><div class="kpi-label">${esc(t("kpi_net_lines"))}</div><div class="kpi-val">${l.net_lines>=0?"+"+(l.net_lines||0):l.net_lines}</div></div>` +
    `<div class="kpi"><div class="kpi-label">${esc(t("kpi_duration"))}</div><div class="kpi-val">${Math.round((l.duration_ms||0)/1000)}s</div></div>` +
    `<div class="kpi"><div class="kpi-label">${esc(t("kpi_guards"))}</div><div class="kpi-val">${l.denied||0} / ${l.rolled_back||0}</div></div>` +
    `</div>` +
    `<div class="card card-pad"><div class="row-title">${esc(t("chart_daily"))}</div><div class="bars">${(l.daily||[]).map(d => `<div class="bar-col" title="${esc(d.date)}: ${d.count}"><div class="bar-fill" style="height:${Math.max(4, Math.round((d.count||0)/maxDay*80))}px"></div><div class="bar-lbl">${esc((d.date||"").slice(8))}</div></div>`).join("")}</div></div>` +
    `<div class="grid-2">` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("chart_projects"))}</div></div>${(l.projects||[]).map(p => `<div class="row"><span class="row-sub">${esc(p.workspace)}</span><span class="badge">${p.lines}</span></div>`).join("") || "<div class='card-pad row-sub'>-</div>"}</div>` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("chart_slow"))}</div></div>${(l.slow_commands||[]).map(c => `<div class="row">${c.tool === "remote_ssh" ? `<span class="badge">${esc(t("ledger_remote"))}</span>` : ""}<span class="row-sub mono">${esc(c.command)}</span><span class="badge">${c.duration_ms}ms</span></div>`).join("") || "<div class='card-pad row-sub'>-</div>"}</div>` +
    `</div>`;
  $("#secRight").innerHTML = `<button type="button" class="btn sm" id="btnLedgerReport">${esc(t("export_report"))}</button>`;
  bindReportButton($("#btnLedgerReport"));
  const reload = (btn, period) => runAction(btn, async () => {
    if(await loadLedger(period) && STATE.section === "ledger") renderLedger();
  });
  panel.querySelectorAll("[data-per]").forEach(b => { b.onclick = () => reload(b, b.dataset.per); });
  $("#btnRefLedger").onclick = () => reload($("#btnRefLedger"), STATE.period);
}

function renderTimeMachine(){
  const panel = $("#mainPanel");
  const snaps = STATE.snapshots || [];
  panel.innerHTML = secHeader("nav_timemachine") +
    `<div class="card card-pad" style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">` +
    `<input class="input" id="cpLabel" style="flex:1;min-width:160px" placeholder="${esc(t("tm_checkpoint"))}">` +
    `<button type="button" class="btn primary sm" id="btnNewCp">${esc(t("tm_checkpoint"))}</button></div>` +
    `<div class="card">${snaps.length ? snaps.map(s => `<div class="row"><div><div class="row-title"><span class="badge ${s.kind==="manual"?"ok":""}">${esc(s.kind||"auto")}</span> ${esc(s.label||s.path)}</div><div class="row-sub mono">${esc(s.path)} · ${new Date((s.created_at||0)*1000).toLocaleString()}</div></div><div style="display:flex;gap:6px"><button type="button" class="btn sm" data-diff="${esc(s.id)}">${esc(t("tm_diff"))}</button><button type="button" class="btn sm" data-res="${esc(s.id)}">${esc(t("tm_restore"))}</button><button type="button" class="btn warn sm" data-fork="${esc(s.id)}">${esc(t("tm_fork"))}</button></div></div>`).join("") : `<div class="card-pad row-sub">${esc(t("tm_empty"))}</div>`}</div>`;

  $("#btnNewCp").onclick = () => runAction($("#btnNewCp"), async () => {
    await postApi("/api/snapshots", {label: $("#cpLabel").value});
    showToast(t("saved")); await loadSnapshots(); renderTimeMachine();
  });
  panel.querySelectorAll("[data-diff]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const diff = await api("/api/snapshots/diff?id=" + encodeURIComponent(b.dataset.diff));
      openModal(t("tm_diff"), diff.binary ? "<p>Binary</p>" : formatDiff(diff.diff));
    });
  });
  panel.querySelectorAll("[data-res]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      await postApi("/api/snapshots/restore", {id: b.dataset.res, fork: false});
      showToast(t("saved")); await loadSnapshots(); renderTimeMachine();
    });
  });
  panel.querySelectorAll("[data-fork]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const res = await postApi("/api/snapshots/restore", {id: b.dataset.fork, fork: true});
      if(res.handoff) copyText(res.handoff);
      openModal(t("tm_fork"), `<textarea rows="6" readonly>${esc(res.handoff || "")}</textarea>`, [
        {label: t("btn_copy"), cls:"btn primary", onClick: () => copyText(res.handoff || "")},
        {label: t("btn_close"), cls:"btn", onClick: closeModal},
      ]);
      await loadSnapshots(); renderTimeMachine();
    });
  });
}

function autoAliasFromPath(folderPath){
  const tail = String(folderPath || "").split("/").filter(Boolean).pop() || "";
  return tail.replace(/[^\w\u4e00-\u9fff-]+/g, "-").replace(/^[-_]+|[-_]+$/g, "").slice(0, 48) || "mount";
}

function applyPickedPath(target, picked){
  if(!picked) return;
  if(target === "workspace"){
    runAction(null, async () => {
      await postApi("/api/workspaces", {action:"set_main", path:picked});
      showToast(t("saved"));
      await refreshAll();
    });
  } else if(target === "mount"){
    if($("#mntPath")) $("#mntPath").value = picked;
    if($("#mntAlias") && !$("#mntAlias").value.trim()) $("#mntAlias").value = autoAliasFromPath(picked);
  } else if(target === "tunnel_cred"){
    if($("#tnCred")) $("#tnCred").value = picked;
  } else if(target === "ssh_key"){
    if($("#sshKey")) $("#sshKey").value = picked;
  } else if(target === "ssh_modal_key"){
    if($("#sshMKey")) $("#sshMKey").value = picked;
  } else if(target === "skill_import_dir"){
    if($("#skImpDir")) $("#skImpDir").value = picked;
  }
}

function pickPath(mode, target){
  const bridge = nativeBridge();
  const actionName = mode === "file" ? "pickFile" : "pickFolder";
  if(bridge){
    try{ bridge.postMessage({action: actionName, target}); return; }catch(_e){}
  }
  runAction(null, async () => {
    const d = await postApi("/api/pick-folder", {mode: mode || "folder"});
    if(!d.cancelled && d.path) applyPickedPath(target, d.path);
  });
}

window.__gmPickedPath = function(target, picked){ applyPickedPath(target, picked); return true; };
window.__gmPickedFolder = window.__gmPickedPath;
window.__gmSetMagnetic = function(on){
  STATE.magnetic = !!on;
  document.body.classList.toggle("mode-magnetic", STATE.magnetic);
  document.body.classList.toggle("mode-desktop", !STATE.magnetic);
  if(STATE.magnetic && !["activity","timemachine","workspaces","tunnel"].includes(STATE.section)){
    STATE.section = "activity";
  }
  renderChrome();
  renderSection();
};

function renderWorkspaces(){
  const panel = $("#mainPanel");
  const ws = (STATE.data && STATE.data.workspace) || {};
  const tasks = (STATE.data && STATE.data.tasks) || {};
  const recent = (ws.recent || []).filter(p => p && p !== ws.root).slice(0, 6);
  panel.innerHTML = secHeader("nav_workspaces") +
    `<div class="card"><div class="row"><div><div class="row-title">${esc(t("ws_current"))}</div><div class="row-sub mono">${esc(ws.root || t("ws_unset"))}</div></div><div style="display:flex;gap:6px"><button type="button" class="btn primary sm" id="btnPickWs">${ICONS.folder}<span>${esc(t("ws_choose"))}</span></button></div></div>` +
    `<div class="card-pad" style="display:flex;gap:8px"><input class="input mono" id="wsManualPath" value="${esc(ws.root||"")}" placeholder="/path/to/project"><button type="button" class="btn sm" id="btnSetWs">${esc(t("btn_save"))}</button></div>` +
    (recent.length ? `<div class="row-sub" style="padding:0 16px 6px">${esc(t("ws_recent"))}</div><div class="chip-row">${recent.map(p => `<button type="button" class="chip mono" data-recws="${esc(p)}" title="${esc(p)}">${esc(p.split("/").slice(-2).join("/") || p)}</button>`).join("")}</div>` : "") +
    `</div>` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("ws_mounts"))}</div></div>` +
    (ws.mounts || []).map(m => `<div class="row"><div><div class="row-title">@${esc(m.alias)}</div><div class="row-sub mono">${esc(m.path)}</div></div><div style="display:flex;gap:10px;align-items:center"><label class="gm-switch-row">${switchControl("", m.read_only, `data-mro="${esc(m.alias)}"`)}<span>${esc(t("ws_readonly_opt"))}</span></label><button type="button" class="btn danger sm" data-mdel="${esc(m.alias)}">${esc(t("btn_delete"))}</button></div></div>`).join("") +
    `<div class="card-pad grid-2"><input class="input" id="mntAlias" placeholder="${esc(t("ws_alias"))}"><div style="display:flex;gap:6px"><input class="input mono" id="mntPath" placeholder="${esc(t("ws_path"))}"><button type="button" class="btn sm" id="btnPickMnt">${ICONS.folder}</button></div></div>` +
    `<div class="card-pad" style="padding-top:0;display:flex;justify-content:space-between;align-items:center"><label class="gm-switch-row">${switchControl("mntRo", true, "")}<span>${esc(t("ws_readonly_opt"))}</span></label><button type="button" class="btn primary sm" id="btnAddMnt">${esc(t("ws_add_mount"))}</button></div></div>` +
    `<div class="card card-pad"><div class="row-title" style="margin-bottom:8px">${esc(t("ws_tasks_preview"))}</div><div class="grid-2"><div><div class="row-sub mono">tasks/todo.md</div><div class="diff-box">${esc(tasks.todo || "-")}</div></div><div><div class="row-sub mono">tasks/summary.md</div><div class="diff-box">${esc(tasks.summary || "-")}</div></div></div></div>`;

  $("#btnPickWs").onclick = () => pickPath("folder", "workspace");
  $("#btnPickMnt").onclick = () => pickPath("folder", "mount");
  $("#btnSetWs").onclick = () => runAction($("#btnSetWs"), async () => {
    await postApi("/api/workspaces", {action:"set_main", path:$("#wsManualPath").value});
    showToast(t("saved")); await refreshAll();
  });
  panel.querySelectorAll("[data-recws]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      await postApi("/api/workspaces", {action:"set_main", path:b.dataset.recws});
      showToast(t("saved")); await refreshAll();
    });
  });
  $("#btnAddMnt").onclick = () => runAction($("#btnAddMnt"), async () => {
    await postApi("/api/workspaces", {action:"add_mount", alias:$("#mntAlias").value, path:$("#mntPath").value, read_only:$("#mntRo").checked});
    showToast(t("saved")); await refreshAll();
  });
  panel.querySelectorAll("[data-mro]").forEach(el => {
    el.onchange = () => runAction(null, async () => {
      await postApi("/api/workspaces", {action:"update_mount", alias:el.dataset.mro, read_only:el.checked});
      await refreshAll();
    });
  });
  panel.querySelectorAll("[data-mdel]").forEach(el => {
    el.onclick = () => runAction(el, async () => {
      await postApi("/api/workspaces", {action:"remove_mount", alias:el.dataset.mdel});
      await refreshAll();
    });
  });
}

function renderRules(){
  const panel = $("#mainPanel");
  const r = (STATE.data && STATE.data.agent_rules) || {active_file:"AGENTS.md", files:{}, templates:{}, auto_inject_rules:true};
  const file = r.active_file || "AGENTS.md";
  const content = (r.files && r.files[file]) || "";
  panel.innerHTML = secHeader("nav_rules", "rules_hint") +
    `<div class="card"><div class="row"><label class="gm-switch-row">${switchControl("chkInjectRules", !!r.auto_inject_rules, "")}<span>${esc(t("rules_auto_inject"))}</span></label><div style="display:flex;gap:6px"><select class="input" id="selRuleFile" style="width:auto"><option value="AGENTS.md" ${file==="AGENTS.md"?"selected":""}>AGENTS.md</option><option value="CLAUDE.md" ${file==="CLAUDE.md"?"selected":""}>CLAUDE.md</option></select><select class="input" id="selRuleTpl" style="width:auto"><option value="">${esc(t("rules_template"))}</option>${Object.entries(r.templates||{}).map(([k,v]) => `<option value="${esc(k)}">${esc(STATE.lang==="en-US"?v.title_en:v.title_zh)}</option>`).join("")}</select></div></div>` +
    `<div class="card-pad"><textarea id="ruleEditor" rows="12" class="mono">${esc(content)}</textarea><div style="margin-top:10px;display:flex;justify-content:flex-end"><button type="button" class="btn primary sm" id="btnSaveRules">${esc(t("btn_save"))}</button></div></div></div>`;

  $("#chkInjectRules").onchange = e => runAction(null, async () => { await postApi("/api/agent-rules", {auto_inject_rules:e.target.checked}); showToast(t("saved")); });
  $("#selRuleFile").onchange = e => { $("#ruleEditor").value = (r.files && r.files[e.target.value]) || ""; };
  $("#selRuleTpl").onchange = e => { const tpl = (r.templates||{})[e.target.value]; if(tpl) $("#ruleEditor").value = tpl.content; };
  $("#btnSaveRules").onclick = () => runAction($("#btnSaveRules"), async () => {
    await postApi("/api/agent-rules", {filename:$("#selRuleFile").value, content:$("#ruleEditor").value, auto_inject_rules:$("#chkInjectRules").checked});
    showToast(t("saved")); await refreshAll();
  });
}

function buildTunnelCardHtml(tn, isCompact){
  const entry = tn.entry || "local";
  const pubEntry = tn.public_entry || ((entry !== "local") ? entry : "quick");
  const auth = tn.auth || "url-token";
  const isExternalOn = entry === "external" && !!tn.enabled && !!tn.auth_ready && !!tn.public_url;
  const isPubOn = entry === "external" ? isExternalOn : (entry !== "local" && !!tn.running);
  const sec = tn.secrets_masked || {};
  const lat = tn.latency || {};

  // 左卡片：本地服务（常驻生效）
  const localEndpoint = tn.local_endpoint || tn.local_url || "127.0.0.1:28890/mcp";
  const localPwdless = tn.local_passwordless !== false;
  const localBadgeCls = lat.local_ok === false ? "bad" : "ok";
  const localBadgeTxt = lat.local_ok === false ? t("local_badge_warn") : t("local_badge_ready");
  const localLatText = STATE.tunnelPinging
    ? `${t("tunnel_lat_local")}: ${t("tunnel_lat_testing")}`
    : (lat.local_ms != null ? `${t("tunnel_lat_local")}: ${lat.local_ms} ms` : (lat.local_ok === false ? `${t("tunnel_lat_local")}: ${lat.local_error || t("tunnel_lat_fail")}` : `${t("tunnel_lat_local")}: --`));
  const localLatCls = lat.local_ok === true ? "ok" : (lat.local_ok === false ? "bad" : "");

  const localCardHtml = `<section class="access-card" id="localAccessCard">` +
    `<div class="access-card-pad">` +
    `<div class="access-card-top"><span class="access-icon local">${ICONS.localDevice}</span><span class="badge ${localBadgeCls}">● ${esc(localBadgeTxt)}</span></div>` +
    `<h2 class="access-title">${esc(t("local_card_title"))}</h2>` +
    `<div class="access-sub">${esc(t("local_card_sub"))}</div>` +
    `<div class="endpoint-box">${esc(localEndpoint)}</div>` +
    `<div class="row-sub" style="margin:0 0 10px 0">${esc(localPwdless ? t("local_status_direct") : t("local_status_guarded"))}</div>` +
    `<div class="latency-row" style="margin-bottom:12px"><span class="latency-pill ${localLatCls}"><span class="status-dot ${localLatCls}"></span><span>${esc(localLatText)}</span></span></div>` +
    `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">` +
    `<button type="button" class="btn primary sm" id="btnCopyLocalUrl">${ICONS.copy}<span>${esc(t("btn_copy_endpoint"))}</span></button>` +
    `<button type="button" class="btn sm" id="btnPingLocal" ${STATE.tunnelPinging?"disabled":""}>${esc(STATE.tunnelPinging?t("tunnel_lat_testing"):t("tunnel_lat_ping"))}</button>` +
    `</div>` +
    `<div class="access-foot-actions">` +
    `<button type="button" class="btn sm" id="btnCopyLocalCfg">${ICONS.copy}<span>${esc(t("btn_copy_config"))}</span></button>` +
    `<button type="button" class="tool-btn-link" id="btnViewLocalCfg">${esc(t("btn_view_config"))}</button>` +
    `</div>` +
    `</div></section>`;

  // 右卡片：公网访问（三选一）
  let pubBadgeCls = "";
  let pubBadgeTxt = t("pub_badge_off");
  if(isPubOn){
    if(lat.public_ok === true){
      pubBadgeCls = "ok";
      pubBadgeTxt = lat.public_ms != null ? `${t("pub_badge_verified")} · ${lat.public_ms} ms` : t("pub_badge_verified");
    } else if(lat.public_ok === false){
      pubBadgeCls = "bad";
      pubBadgeTxt = t("pub_badge_err");
    } else {
      pubBadgeCls = "warn";
      pubBadgeTxt = t("pub_badge_unverified");
    }
  }

  let pubPh = t("pub_url_quick_ph");
  if(pubEntry === "named") pubPh = t("pub_url_named_ph");
  else if(pubEntry === "external") pubPh = t("pub_url_ext_ph");
  const pubDisplayEndpoint = tn.public_url ? (tn.public_url.replace(/\/+$/, "") + "/mcp") : "";

  const pubEntrySeg = `<div class="seg">${[["quick","entry_quick"],["named","entry_named"],["external","entry_external"]].map(([v,k]) => `<button type="button" class="${pubEntry===v?"on":""}" data-pubentry="${v}">${esc(t(k))}</button>`).join("")}</div>`;
  const authSegHtml = `<div class="seg">${[["url-token","auth_url_token"],["bearer","auth_bearer"],["basic","auth_basic"],["oauth","auth_oauth"]].map(([v,k]) => `<button type="button" class="${auth===v?"on":""}" data-auth="${v}">${esc(t(k))}</button>`).join("")}</div>`;

  let entryFieldsHtml = "";
  if(pubEntry === "named"){
    entryFieldsHtml = `<div class="card-pad grid-2" style="padding:12px 0;border-bottom:1px solid var(--divider)">` +
      `<div><label class="field-lbl">${esc(t("tunnel_named_name_lbl"))}</label><input class="input" id="tnName" value="${esc(tn.tunnel_name||"")}" placeholder="geminimate"></div>` +
      `<div><label class="field-lbl">${esc(t("tunnel_named_host_lbl"))}</label><input class="input" id="tnHost" value="${esc(tn.public_hostname||"")}" placeholder="mcp.example.com"></div>` +
      `<div style="grid-column:1 / -1"><label class="field-lbl">${esc(t("tunnel_named_cred_lbl"))}</label><div style="display:flex;gap:8px"><input class="input mono" id="tnCred" value="${esc(tn.credentials_file||"")}" placeholder="~/.cloudflared/tunnel-id.json"><button type="button" class="btn sm" id="btnPickCred">${esc(t("pick_file"))}</button><button type="button" class="btn sm" id="btnSaveTunnel">${esc(t("tunnel_save_cfg"))}</button></div></div>` +
      (!tn.cloudflared_available ? `<div style="grid-column:1 / -1"><span class="badge warn">${esc(t("tunnel_cf_missing"))}</span></div>` : "") +
      `</div>`;
  } else if(pubEntry === "external"){
    entryFieldsHtml = `<div style="padding:12px 0;border-bottom:1px solid var(--divider)">` +
      `<label class="field-lbl">${esc(t("tunnel_ext_url_lbl"))}</label>` +
      `<div style="display:flex;gap:8px"><input class="input mono" id="tnExtUrl" value="${esc(tn.external_url||"")}" placeholder="mcp.example.com"><button type="button" class="btn sm" id="btnSaveTunnel">${esc(t("tunnel_save_cfg"))}</button></div>` +
      `</div>`;
  } else if(!tn.cloudflared_available){
    entryFieldsHtml = `<div style="padding:10px 0;border-bottom:1px solid var(--divider)"><span class="badge warn">${esc(t("tunnel_cf_missing"))}</span></div>`;
  }

  let authFieldsHtml = "";
  if(auth === "url-token" || auth === "bearer"){
    const maskedTok = auth === "url-token" ? (sec.url_token || "") : (sec.bearer_token || "");
    authFieldsHtml = `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 0;border-bottom:1px solid var(--divider);flex-wrap:wrap">` +
      `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="badge ok mono">${esc(maskedTok || "••••••••")}</span><span class="row-sub" style="margin:0">${esc(t("tunnel_token_ready_hint"))}</span></div>` +
      `<button type="button" class="btn sm" id="btnRotate">${esc(t("tunnel_rotate"))}</button></div>`;
  } else if(auth === "basic"){
    authFieldsHtml = `<div class="grid-2" style="padding:10px 0;border-bottom:1px solid var(--divider)">` +
      `<div><label class="field-lbl">${esc(t("tunnel_basic_user_lbl"))}</label><input class="input" id="tnBasicUser" value="${esc(sec.basic_username||"geminimate")}" placeholder="geminimate"></div>` +
      `<div><label class="field-lbl">${esc(t("tunnel_basic_pwd_lbl"))}</label><div style="display:flex;gap:8px"><div class="input-icon-wrap" style="flex:1"><input class="input" id="tnBasicPass" type="${STATE.showBasicPwd?"text":"password"}" placeholder="${sec.has_basic_password?"•••••••• (leave blank to keep)":"new password"}"><button type="button" class="input-icon-btn" id="btnToggleBasicPwd">${ICONS.eye}</button></div><button type="button" class="btn sm" id="btnSaveTunnelAuth">${esc(t("tunnel_save_cred"))}</button></div></div>` +
      `</div>`;
  } else if(auth === "oauth"){
    authFieldsHtml = `<div style="padding:10px 0;border-bottom:1px solid var(--divider)">` +
      `<label class="field-lbl">${esc(t("tunnel_oauth_pwd_lbl"))}</label>` +
      `<div style="display:flex;gap:8px"><div class="input-icon-wrap" style="flex:1"><input class="input" id="tnOauthPass" type="${STATE.showOauthPwd?"text":"password"}" placeholder="${sec.has_oauth_password?"•••••••• (leave blank to keep)":"OAuth password"}"><button type="button" class="input-icon-btn" id="btnToggleOauthPwd">${ICONS.eye}</button></div><button type="button" class="btn sm" id="btnSaveTunnelAuth">${esc(t("tunnel_save_cred"))}</button></div>` +
      `</div>`;
  }

  let heroActionBtn = "";
  if(pubEntry === "quick"){
    if(STATE.tunnelStarting){
      heroActionBtn = `<button type="button" class="btn primary btn-hero" id="btnStartTunnel" disabled>⏳ ${esc(t("tunnel_btn_starting"))}</button>`;
    } else {
      heroActionBtn = (entry === "quick" && tn.running)
        ? `<button type="button" class="btn danger btn-hero" id="btnStopTunnel">■ ${esc(t("tunnel_btn_stop_quick"))}</button>`
        : `<button type="button" class="btn primary btn-hero" id="btnStartTunnel">▶ ${esc(t("tunnel_btn_start_quick"))}</button>`;
    }
  } else if(pubEntry === "named"){
    heroActionBtn = (entry === "named" && tn.running)
      ? `<button type="button" class="btn danger btn-hero" id="btnStopTunnel">■ ${esc(t("tunnel_btn_stop_named"))}</button>`
      : `<button type="button" class="btn primary btn-hero" id="btnStartTunnel" ${STATE.tunnelStarting?"disabled":""}>▶ ${esc(t("tunnel_btn_start_named"))}</button>`;
  } else {
    heroActionBtn = isExternalOn
      ? `<button type="button" class="btn danger btn-hero" id="btnStopTunnel">■ ${esc(t("tunnel_btn_stop_ext"))}</button>`
      : `<button type="button" class="btn primary btn-hero" id="btnStartTunnel" ${STATE.tunnelStarting?"disabled":""}>▶ ${esc(t("tunnel_btn_start_ext"))}</button>`;
  }

  const pubLatText = STATE.tunnelPinging
    ? `${t("tunnel_lat_pub")}: ${t("tunnel_lat_testing")}`
    : (lat.public_ms != null ? `${t("tunnel_lat_pub")}: ${lat.public_ms} ms` : (lat.public_ok === false ? `${t("tunnel_lat_pub")}: ${lat.public_error || t("tunnel_lat_fail")}` : `${t("tunnel_lat_pub")}: --`));
  const pubLatCls = lat.public_ok === true ? "ok" : (lat.public_ok === false ? "bad" : "");

  let noticeCls = "";
  let noticeText = t("pub_notice_off");
  if(tn.public_missing_reason || tn.last_error){
    noticeCls = "bad";
    noticeText = tn.public_missing_reason || tn.last_error;
  } else if(isPubOn){
    if(lat.public_ok === true){
      noticeCls = "ok";
      noticeText = t("pub_notice_verified");
    } else if(lat.public_ok === false){
      noticeCls = "bad";
      noticeText = lat.public_error || t("pub_notice_err");
    } else {
      noticeCls = "warn";
      noticeText = t("pub_notice_unverified");
    }
  }

  const logsHtml = !isCompact && STATE.showTunnelLogs && (tn.logs || []).length
    ? `<div style="margin-top:10px"><div class="diff-box">${esc((tn.logs || []).join("\n"))}</div></div>` : "";

  const publicCardHtml = `<section class="access-card" id="publicAccessCard">` +
    `<div class="access-card-pad">` +
    `<div class="access-card-top"><span class="access-icon public">${ICONS.publicArrow}</span><span class="badge ${pubBadgeCls}">● ${esc(pubBadgeTxt)}</span></div>` +
    `<h2 class="access-title">${esc(t("pub_card_title"))}</h2>` +
    `<div class="access-sub">${esc(t("pub_card_sub"))}</div>` +
    `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding-bottom:10px;border-bottom:1px solid var(--divider);flex-wrap:wrap"><span class="field-lbl" style="margin:0">${esc(t("tunnel_entry"))}</span>${pubEntrySeg}</div>` +
    `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 0;border-bottom:1px solid var(--divider);flex-wrap:wrap"><span class="field-lbl" style="margin:0">${esc(t("tunnel_auth"))}</span>${authSegHtml}</div>` +
    entryFieldsHtml +
    authFieldsHtml +
    `<div style="margin-top:12px" class="endpoint-box ${pubDisplayEndpoint?"":"is-placeholder"}">${esc(pubDisplayEndpoint || pubPh)}</div>` +
    (isPubOn ? `<div class="latency-row" style="margin-bottom:8px"><span class="latency-pill ${pubLatCls}"><span class="status-dot ${pubLatCls}"></span><span>${esc(pubLatText)}</span></span></div>` : "") +
    `<div class="hero-connect-bar">` +
    heroActionBtn +
    `<button type="button" class="btn sm" id="btnCopyPubUrl" ${tn.public_url?"":"disabled"}>${ICONS.copy}<span>${esc(t("btn_copy_endpoint"))}</span></button>` +
    `</div>` +
    `<div class="access-foot-actions">` +
    `<button type="button" class="btn sm" id="btnCopyPubCfg" ${tn.public_url?"":"disabled"}>${ICONS.copy}<span>${esc(t("btn_copy_config"))}</span></button>` +
    `<button type="button" class="tool-btn-link" id="btnViewPubCfg" ${tn.public_url?"":"disabled"}>${esc(t("btn_view_config"))}</button>` +
    `<button type="button" class="btn warn sm" id="btnCheckPub" ${(!isPubOn || STATE.tunnelPinging)?"disabled":""}>${esc(STATE.tunnelPinging?t("tunnel_lat_testing"):t("btn_check_public"))}</button>` +
    (!isCompact && (tn.logs||[]).length ? `<button type="button" class="tool-btn-link" id="btnToggleTunnelLogs">${esc(t("tunnel_logs"))}</button>` : "") +
    `</div>` +
    `<div class="access-notice ${noticeCls}">${esc(noticeText)}</div>` +
    logsHtml +
    `</div></section>`;

  return `<div class="access-dual-grid">${localCardHtml}${publicCardHtml}</div>`;
}

function buildTunnelTutorialHtml(tn){
  const curEntry = STATE.tunnelTutTab || (tn && tn.entry) || "local";
  const stepBox = (titleKey, descKey, cmdText) => `<div class="tut-step">` +
    `<div class="tut-step-title">${esc(t(titleKey))}</div>` +
    `<div class="tut-step-desc">${esc(t(descKey))}</div>` +
    (cmdText ? `<div class="cmd-bar"><span>${esc(cmdText)}</span><button type="button" class="btn sm" data-copycmd="${esc(cmdText)}">${ICONS.copy}<span>${esc(t("btn_copy"))}</span></button></div>` : "") +
    `</div>`;

  let bodyHtml = "";
  if(curEntry === "local"){
    bodyHtml = `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="badge ok">${esc(t("tut_badge_nodomain"))}</span><span class="badge">${esc(t("tut_badge_noauth"))}</span><span class="row-sub" style="margin:0">${esc(t("tut_local_sum"))}</span></div>` +
      `<div class="tut-step-list">` +
      stepBox("tut_local_1_t", "tut_local_1_d", "") +
      stepBox("tut_local_2_t", "tut_local_2_d", `{"mcpServers":{"geminimate":{"url":"${(tn && tn.local_url) || "127.0.0.1:28890/mcp"}"}}}`) +
      `</div>`;
  } else if(curEntry === "quick"){
    bodyHtml = `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="badge ok">${esc(t("tut_badge_nodomain"))}</span><span class="badge warn">${esc(t("tut_badge_authreq"))}</span><span class="row-sub" style="margin:0">${esc(t("tut_quick_sum"))}</span></div>` +
      `<div class="tut-step-list">` +
      stepBox("tut_quick_1_t", "tut_quick_1_d", "brew install cloudflared") +
      stepBox("tut_quick_2_t", "tut_quick_2_d", "") +
      stepBox("tut_quick_3_t", "tut_quick_3_d", "") +
      `</div>`;
  } else if(curEntry === "named"){
    bodyHtml = `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="badge warn">${esc(t("tut_badge_domain"))}</span><span class="badge warn">${esc(t("tut_badge_authreq"))}</span><span class="row-sub" style="margin:0">${esc(t("tut_named_sum"))}</span></div>` +
      `<div class="tut-step-list">` +
      stepBox("tut_named_1_t", "tut_named_1_d", "cloudflared tunnel login\ncloudflared tunnel create geminimate\ncloudflared tunnel route dns geminimate mcp.example.com") +
      stepBox("tut_named_2_t", "tut_named_2_d", "") +
      stepBox("tut_named_3_t", "tut_named_3_d", "") +
      `</div>`;
  } else {
    bodyHtml = `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><span class="badge warn">${esc(t("tut_badge_domain"))}</span><span class="badge warn">${esc(t("tut_badge_authreq"))}</span><span class="row-sub" style="margin:0">${esc(t("tut_external_sum"))}</span></div>` +
      `<div class="tut-step-list">` +
      stepBox("tut_external_1_t", "tut_external_1_d", "mcp.example.com {\n  reverse_proxy 127.0.0.1:28890\n}") +
      stepBox("tut_external_2_t", "tut_external_2_d", "") +
      `</div>`;
  }

  return `<div class="card" id="tunnelTutorialCard">` +
    `<div class="row">` +
    `<div class="row-title">${ICONS.rules}<span>${esc(t("tut_card_title"))}</span></div>` +
    `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">` +
    `<div class="seg" id="tutSeg">${[["local","entry_local"],["quick","entry_quick"],["named","entry_named"],["external","entry_external"]].map(([v,k]) => `<button type="button" class="${curEntry===v?"on":""}" data-tut="${v}">${esc(t(k))}</button>`).join("")}</div>` +
    `<button type="button" class="btn sm" id="btnToggleTut">${esc(STATE.tunnelTutOpen?t("tut_toggle_hide"):t("tut_toggle_show"))}</button>` +
    `</div></div>` +
    (STATE.tunnelTutOpen ? `<div class="card-pad">${bodyHtml}</div>` : "") +
    `</div>`;
}

function probeTunnelLatency(silent){
  if(STATE.tunnelPinging) return Promise.resolve();
  STATE.tunnelPinging = true;
  STATE.tunnelPingedAt = Date.now();
  ["#btnPingLocal", "#btnCheckPub"].forEach(sel => {
    const b = $(sel);
    if(b){ b.disabled = true; b.textContent = t("tunnel_lat_testing"); }
  });
  return postApi("/api/tunnel", {action:"ping"})
    .then(res => { if(STATE.data && res && res.tunnel) STATE.data.tunnel = res.tunnel; })
    .catch(err => { if(!silent) showToast(err.message, true); })
    .finally(() => {
      STATE.tunnelPinging = false;
      if(STATE.section === "tunnel" && !STATE.tunnelStarting && !isEditingForm()) renderSection();
    });
}

function bindTunnelHandlers(panel){
  function collectBody(){
    const body = {};
    if($("#tnName")) body.tunnel_name = $("#tnName").value;
    if($("#tnCred")) body.credentials_file = $("#tnCred").value;
    if($("#tnHost")) body.public_hostname = $("#tnHost").value;
    if($("#tnExtUrl")) body.external_url = $("#tnExtUrl").value;
    if($("#tnBasicUser")) body.basic_username = $("#tnBasicUser").value;
    if($("#tnBasicPass") && $("#tnBasicPass").value) body.basic_password = $("#tnBasicPass").value;
    if($("#tnOauthPass") && $("#tnOauthPass").value) body.oauth_password = $("#tnOauthPass").value;
    return body;
  }
  function currentPubEntry(){
    const tn = (STATE.data && STATE.data.tunnel) || {};
    return tn.public_entry || ((tn.entry && tn.entry !== "local") ? tn.entry : "quick");
  }
  if($("#btnPickCred")) $("#btnPickCred").onclick = () => pickPath("file", "tunnel_cred");
  if($("#btnToggleBasicPwd")) $("#btnToggleBasicPwd").onclick = () => { STATE.showBasicPwd = !STATE.showBasicPwd; renderSection(); };
  if($("#btnToggleOauthPwd")) $("#btnToggleOauthPwd").onclick = () => { STATE.showOauthPwd = !STATE.showOauthPwd; renderSection(); };
  panel.querySelectorAll("[data-pubentry]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      STATE.tunnelTutTab = b.dataset.pubentry;
      await postApi("/api/tunnel", {action:"update", public_entry:b.dataset.pubentry});
      await refreshAll();
    });
  });
  panel.querySelectorAll("[data-auth]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      await postApi("/api/tunnel", {action:"update", auth:b.dataset.auth});
      await refreshAll();
    });
  });
  if($("#btnRotate")) $("#btnRotate").onclick = () => runAction($("#btnRotate"), async () => {
    await postApi("/api/tunnel", {action:"update", rotate_token:true});
    showToast(t("saved")); await refreshAll();
  });
  ["#btnSaveTunnel", "#btnSaveTunnelAuth"].forEach(sel => {
    if($(sel)) $(sel).onclick = () => runAction($(sel), async () => {
      await postApi("/api/tunnel", {action:"update", ...collectBody()});
      showToast(t("saved")); await refreshAll();
    });
  });
  if($("#btnStartTunnel")) $("#btnStartTunnel").onclick = () => runAction($("#btnStartTunnel"), async () => {
    STATE.tunnelStarting = true;
    const startBtn = $("#btnStartTunnel");
    if(startBtn){ startBtn.disabled = true; startBtn.textContent = "⏳ " + t("tunnel_btn_starting"); }
    try{
      const pubMode = currentPubEntry();
      await postApi("/api/tunnel", {action:"start", entry:pubMode, public_entry:pubMode, ...collectBody()});
      STATE.tunnelStarting = false;
      showToast(t("tunnel_started_ok"));
      await refreshAll();
      setTimeout(() => { if(STATE.section === "tunnel" && !STATE.tunnelStarting) probeTunnelLatency(true); }, 1200);
    }catch(err){
      STATE.tunnelStarting = false;
      await refreshAll().catch(() => {});
      throw err;
    }
  });
  if($("#btnStopTunnel")) $("#btnStopTunnel").onclick = () => runAction($("#btnStopTunnel"), async () => {
    await postApi("/api/tunnel", {action:"stop", reset_to_local:true});
    await refreshAll();
  });
  if($("#btnPingLocal")) $("#btnPingLocal").onclick = () => probeTunnelLatency(false);
  if($("#btnCheckPub")) $("#btnCheckPub").onclick = () => probeTunnelLatency(false);
  const openCfgModal = (titleKey, targetName) => runAction(null, async () => {
    const snip = await postApi("/api/tunnel/snippet", {target: targetName});
    copyText(snip.json);
    openModal(t(titleKey), `<div class="row-sub mono" style="margin-bottom:8px">${esc(snip.endpoint)}</div><textarea rows="8" readonly class="mono">${esc(snip.json)}</textarea>`);
  });
  if($("#btnCopyLocalUrl")) $("#btnCopyLocalUrl").onclick = () => runAction($("#btnCopyLocalUrl"), async () => {
    const snip = await postApi("/api/tunnel/snippet", {target:"local"});
    copyText(snip.endpoint);
  });
  if($("#btnCopyLocalCfg")) $("#btnCopyLocalCfg").onclick = () => runAction($("#btnCopyLocalCfg"), async () => {
    const snip = await postApi("/api/tunnel/snippet", {target:"local"});
    copyText(snip.json);
  });
  if($("#btnViewLocalCfg")) $("#btnViewLocalCfg").onclick = () => openCfgModal("local_card_title", "local");
  if($("#btnCopyPubUrl")) $("#btnCopyPubUrl").onclick = () => runAction($("#btnCopyPubUrl"), async () => {
    const snip = await postApi("/api/tunnel/snippet", {target:"public"});
    copyText(snip.endpoint);
  });
  if($("#btnCopyPubCfg")) $("#btnCopyPubCfg").onclick = () => runAction($("#btnCopyPubCfg"), async () => {
    const snip = await postApi("/api/tunnel/snippet", {target:"public"});
    copyText(snip.json);
  });
  if($("#btnViewPubCfg")) $("#btnViewPubCfg").onclick = () => openCfgModal("pub_card_title", "public");
  if($("#btnToggleTunnelLogs")) $("#btnToggleTunnelLogs").onclick = () => {
    STATE.showTunnelLogs = !STATE.showTunnelLogs;
    renderSection();
  };
  panel.querySelectorAll("[data-tut]").forEach(b => {
    b.onclick = () => { STATE.tunnelTutTab = b.dataset.tut; STATE.tunnelTutOpen = true; renderTunnel(); };
  });
  if($("#btnToggleTut")) $("#btnToggleTut").onclick = () => {
    STATE.tunnelTutOpen = !STATE.tunnelTutOpen;
    try{ localStorage.setItem("gm_tut_open", STATE.tunnelTutOpen ? "1" : "0"); }catch(_e){}
    renderTunnel();
  };
  panel.querySelectorAll("[data-copycmd]").forEach(b => {
    b.onclick = () => copyText(b.dataset.copycmd || "");
  });
}

const PERM_PRESETS = [
  {id:"safe", key:"perm_preset_safe", payload:{mode:"auto", sandbox_enabled:true, allow_network:false, restrict_workspace:true, hide_secrets:true}},
  {id:"dev", key:"perm_preset_dev", payload:{mode:"bypass", sandbox_enabled:true, allow_network:true, restrict_workspace:true, hide_secrets:true}},
  {id:"full", key:"perm_preset_full", payload:{mode:"bypass", sandbox_enabled:false, allow_network:true, restrict_workspace:false, hide_secrets:false}},
];

function normalizedRules(g){
  const raw = (g && g.security_rules) || {};
  return {
    sandbox_enabled: raw.sandbox_enabled !== false,
    allow_network: !!raw.allow_network,
    restrict_workspace: raw.restrict_workspace !== false,
    hide_secrets: raw.hide_secrets !== false,
  };
}

function matchPermPreset(g){
  const rules = normalizedRules(g);
  const mode = (g && g.mode) || "auto";
  for(const p of PERM_PRESETS){
    const pl = p.payload;
    if(mode === pl.mode && rules.sandbox_enabled === pl.sandbox_enabled && rules.allow_network === pl.allow_network && rules.restrict_workspace === pl.restrict_workspace && rules.hide_secrets === pl.hide_secrets){
      return p.id;
    }
  }
  return "custom";
}

function renderQuickControls(){
  const panel = $("#mainPanel");
  const g = (STATE.data && STATE.data.guard) || {};
  const rules = normalizedRules(g);
  const rt = (STATE.data && STATE.data.runtime) || {};
  const hasSandbox = rt.sandbox_available !== false;
  const presetId = matchPermPreset(g);
  const ws = (STATE.data && STATE.data.workspace) || {};
  const tn = (STATE.data && STATE.data.tunnel) || {};
  panel.innerHTML = secHeader("tab_quick") +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("perm_presets"))}</div><div class="seg">${PERM_PRESETS.map(p => `<button type="button" class="${presetId===p.id?"on":""}" data-ppreset="${p.id}">${esc(t(p.key))}</button>`).join("")}</div></div>` +
    `<div class="row"><div class="row-title">${esc(t("quick_perm"))}</div><div class="seg">${[["ask","perm_ask"],["auto","perm_auto"],["bypass","perm_bypass"]].map(([m,k]) => `<button type="button" class="${g.mode===m?"on":""}" data-pmode="${m}">${esc(t(k))}</button>`).join("")}</div></div>` +
    `<div class="row"><span>${esc(t("perm_sandbox"))}${!hasSandbox ? ` <span class="badge">${esc(t("perm_sandbox_macos_only"))}</span>` : ""}</span>${switchControl("qSandbox", hasSandbox && rules.sandbox_enabled, !hasSandbox ? "disabled" : "")}</div>` +
    `<div class="row"><span>${esc(t("perm_network"))}${!hasSandbox || !rules.sandbox_enabled ? ` <span class="badge ok">${esc(t("perm_network_unleashed"))}</span>` : ""}</span>${switchControl("qNetwork", !hasSandbox || !rules.sandbox_enabled || rules.allow_network, !hasSandbox || !rules.sandbox_enabled ? "disabled" : "")}</div>` +
    `<div class="row"><span>${esc(t("perm_restrict_ws"))}</span>${switchControl("qRestrictWs", rules.restrict_workspace, "")}</div>` +
    `<div class="row"><span>${esc(t("perm_hide_sec"))}</span>${switchControl("qHideSec", rules.hide_secrets, "")}</div></div>` +
    `<div class="card"><div class="row"><div><div class="row-title">${esc(t("quick_workspace"))}</div><div class="row-sub mono">${esc(ws.root || t("ws_unset"))}</div></div><button type="button" class="btn sm" id="qPickWs">${ICONS.folder}<span>${esc(t("ws_choose"))}</span></button></div></div>` +
    buildTunnelCardHtml(tn, true) +
    `<div style="display:flex;justify-content:center;padding:4px 0 8px"><button type="button" class="btn sm" id="qOpenFull">${ICONS.expand}<span>${esc(t("open_full"))}</span></button></div>`;

  panel.querySelectorAll("[data-ppreset]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const found = PERM_PRESETS.find(p => p.id === b.dataset.ppreset);
      if(found){ await postApi("/api/control/mode", found.payload); await refreshAll(); }
    });
  });
  panel.querySelectorAll("[data-pmode]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/control/mode", {mode:b.dataset.pmode}); await refreshAll(); }); });
  $("#qSandbox").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {sandbox_enabled:e.target.checked}); await refreshAll(); });
  $("#qNetwork").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {allow_network:e.target.checked}); await refreshAll(); });
  $("#qRestrictWs").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {restrict_workspace:e.target.checked}); await refreshAll(); });
  $("#qHideSec").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {hide_secrets:e.target.checked}); await refreshAll(); });
  $("#qPickWs").onclick = () => pickPath("folder", "workspace");
  bindTunnelHandlers(panel);
  $("#qOpenFull").onclick = () => {
    STATE.section = "preferences";
    const bridge = nativeBridge();
    if(bridge){ try{ bridge.postMessage({action:"setMagnetic", enabled:false}); return; }catch(_e){} }
    window.__gmSetMagnetic(false);
  };
}

function renderTunnel(){
  if(STATE.magnetic){ renderQuickControls(); return; }
  const panel = $("#mainPanel");
  const tn = (STATE.data && STATE.data.tunnel) || {};
  panel.innerHTML = secHeader("nav_tunnel", "tunnel_help") +
    `<div class="row-sub" style="margin:-6px 0 12px 0">${esc(t("tunnel_page_sub"))}</div>` +
    buildTunnelCardHtml(tn, false) +
    buildTunnelTutorialHtml(tn);
  bindTunnelHandlers(panel);
  if(!STATE.tunnelPinging && (Date.now() - STATE.tunnelPingedAt > 30000)){
    probeTunnelLatency(true);
  }
}

function renderPermissions(){
  const panel = $("#mainPanel");
  const g = (STATE.data && STATE.data.guard) || {};
  const rules = normalizedRules(g);
  const rt = (STATE.data && STATE.data.runtime) || {};
  const hasSandbox = rt.sandbox_available !== false;
  const presetId = matchPermPreset(g);
  const pv = (STATE.data && STATE.data.permissions_preview) || {};
  const pvTools = pv.tools || {};
  const previewRows = [
    [t("perm_preview_inst"), pv.instructions || ""],
    ...Object.entries(pvTools).map(([k, v]) => [k, v]),
  ].filter(([, v]) => !!v);

  panel.innerHTML = secHeader("nav_permissions", "perm_help") +
    `<div class="card"><div class="row"><div><div class="row-title">${esc(t("perm_presets"))}</div></div>` +
    `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><div class="seg">${PERM_PRESETS.map(p => `<button type="button" class="${presetId===p.id?"on":""}" data-ppreset="${p.id}">${esc(t(p.key))}</button>`).join("")}</div>` +
    (presetId==="custom" ? `<span class="badge warn">${esc(t("perm_preset_custom"))}</span>` : "") +
    `</div></div>` +
    `<div class="row"><div><div class="row-title">${esc(t("perm_mode"))}</div><div class="row-sub">${esc(t("perm_mode_desc"))}</div></div><div class="seg">${[["ask","perm_ask"],["auto","perm_auto"],["bypass","perm_bypass"]].map(([m,k]) => `<button type="button" class="${g.mode===m?"on":""}" data-pmode="${m}">${esc(t(k))}</button>`).join("")}</div></div></div>` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("perm_lines"))}</div><div></div></div>` +
    `<div class="row"><div style="flex:1;min-width:220px"><div class="row-title">${esc(t("perm_sandbox"))}${!hasSandbox ? ` <span class="badge">${esc(t("perm_sandbox_macos_only"))}</span>` : ""}</div><div class="row-sub">${esc(t("perm_sandbox_desc"))}</div></div>${switchControl("chkSandbox", hasSandbox && rules.sandbox_enabled, !hasSandbox ? "disabled" : "")}</div>` +
    `<div class="row"><div style="flex:1;min-width:220px"><div class="row-title">${esc(t("perm_network"))}${!hasSandbox || !rules.sandbox_enabled ? ` <span class="badge ok">${esc(t("perm_network_unleashed"))}</span>` : ""}</div><div class="row-sub">${esc(t("perm_network_desc"))}</div></div>${switchControl("chkNetwork", !hasSandbox || !rules.sandbox_enabled || rules.allow_network, !hasSandbox || !rules.sandbox_enabled ? "disabled" : "")}</div>` +
    `<div class="row"><div style="flex:1;min-width:220px"><div class="row-title">${esc(t("perm_restrict_ws"))}</div><div class="row-sub">${esc(t("perm_restrict_ws_desc"))}</div></div>${switchControl("chkRestrictWs", rules.restrict_workspace, "")}</div>` +
    `<div class="row"><div style="flex:1;min-width:220px"><div class="row-title">${esc(t("perm_hide_sec"))}</div><div class="row-sub">${esc(t("perm_hide_sec_desc"))}</div></div>${switchControl("chkHideSec", rules.hide_secrets, "")}</div></div>` +
    `<div class="card card-pad"><div class="row-title">${esc(t("perm_preview_title"))}</div><div class="row-sub" style="margin-bottom:8px">${esc(t("perm_preview_sub"))}</div>` +
    previewRows.map(([k, v]) => `<div style="margin-top:8px"><div class="row-sub mono" style="font-weight:650">${esc(k)}</div><div class="diff-box">${esc(v)}</div></div>`).join("") +
    `</div>`;

  panel.querySelectorAll("[data-ppreset]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const found = PERM_PRESETS.find(p => p.id === b.dataset.ppreset);
      if(found){ await postApi("/api/control/mode", found.payload); await refreshAll(); }
    });
  });
  panel.querySelectorAll("[data-pmode]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/control/mode", {mode:b.dataset.pmode}); await refreshAll(); }); });
  $("#chkSandbox").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {sandbox_enabled:e.target.checked}); await refreshAll(); });
  $("#chkNetwork").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {allow_network:e.target.checked}); await refreshAll(); });
  $("#chkRestrictWs").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {restrict_workspace:e.target.checked}); await refreshAll(); });
  $("#chkHideSec").onchange = e => runAction(null, async () => { await postApi("/api/control/mode", {hide_secrets:e.target.checked}); await refreshAll(); });
}

function renderTools(){
  const panel = $("#mainPanel");
  const tl = (STATE.data && STATE.data.tools) || {settings:{enabled:{}}, pinned:[]};
  const enabled = (tl.settings && tl.settings.enabled) || {};
  const pinnedSet = new Set(tl.pinned || []);
  const builtins = (STATE.extensions && STATE.extensions.builtins) || ((STATE.extensions && STATE.extensions.hub) || []).filter(item => item.kind === "builtin");
  const enabledCount = builtins.filter(item => item.enabled !== false).length;
  const catOrder = [["media_docs","cat_media_docs"],["code_search","cat_code_search"],["git_logs","cat_git_logs"],["memory_sys","cat_memory_sys"]];
  const byCat = {};
  builtins.forEach(item => {
    const c = item.category || "memory_sys";
    if(!byCat[c]) byCat[c] = [];
    byCat[c].push(item);
  });

  const builtinGroupsHtml = catOrder.map(([catId, catKey]) => {
    const list = byCat[catId] || [];
    if(!list.length) return "";
    const catOpen = !STATE.collapsedCats[catId];
    const catOn = list.filter(x => x.enabled !== false).length;
    const rowsHtml = catOpen ? list.map(item => {
      const isOn = item.enabled !== false;
      const isPinned = pinnedSet.has(item.id);
      const desc = STATE.lang === "en-US" ? (item.description_en || item.description || "") : (item.description || "");
      return `<div class="row ${isOn?"":"is-off"}">` +
        `<div style="min-width:0;flex:1"><div class="row-title mono">${esc(item.name)}${isPinned && isOn ? `<span class="badge ok">${esc(t("skills_pin"))}</span>` : ""}</div><div class="row-sub">${esc(desc)}</div></div>` +
        `<div style="display:flex;gap:10px;align-items:center">` +
        `<button type="button" class="btn sm ${isPinned?"primary":""}" data-bpin="${esc(item.id)}" data-on="${isPinned?1:0}" ${isOn?"":"disabled"}>${esc(isPinned?t("skills_unpin"):t("skills_pin"))}</button>` +
        `${switchControl("", isOn, `data-ben="${esc(item.id)}"`)}` +
        `</div></div>`;
    }).join("") : "";
    return `<button type="button" class="cat-group-head" data-catfold="${esc(catId)}">` +
      `<span>${esc(t(catKey))} · ${catOn}/${list.length}</span>` +
      `<span class="fold-arrow ${catOpen?"open":""}">${ICONS.chevron}</span></button>` + rowsHtml;
  }).join("");

  const catMode = tl.catalog_mode || "compact";
  const sub = (STATE.data && STATE.data.subagent) || {available:false, enabled:false, allow_write:false, model:"", thinking:"", timeout:180, max_concurrent:2, version:"", executable:"", running_count:0};
  const thinkOpts = ["", "off", "minimal", "low", "medium", "high", "xhigh", "max"];
  panel.innerHTML = secHeader("nav_tools") +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("tools_core"))}</div></div>` +
    ["read","write","edit","bash"].map(name => `<div class="row"><span class="mono">${name}</span>${switchControl("", enabled[name]!==false, `data-ten="${name}" ${name==="read"?"disabled":""}`)}</div>`).join("") +
    `<div class="row"><span>${esc(t("tools_fold"))}</span><input class="input" id="inpFold" type="number" style="width:110px" value="${esc((tl.settings||{}).log_fold_lines||120)}"></div>` +
    `<div class="row"><span>${esc(t("tools_timeout"))}</span><input class="input" id="inpTout" type="number" style="width:110px" value="${esc((tl.settings||{}).command_timeout||60)}"></div>` +
    `<div class="row"><div style="min-width:0;flex:1"><div style="font-weight:600">${esc(t("tools_catalog_mode"))}</div><div class="row-sub">${esc(t("tools_catalog_hint"))}</div></div>` +
    `<div class="seg" id="segCatalogMode"><button type="button" data-cm="compact" class="${catMode==="compact"?"on":""}">${esc(t("tools_catalog_compact"))}</button><button type="button" data-cm="on_demand" class="${catMode==="on_demand"?"on":""}">${esc(t("tools_catalog_ondemand"))}</button></div></div>` +
    `<div class="row"><label class="gm-switch-row">${switchControl("chkWorkflow", !!tl.workflow_enabled, "")}<span>${esc(t("tools_workflow"))}</span></label><button type="button" class="btn primary sm" id="btnSaveTools">${esc(t("btn_save"))}</button></div></div>` +
    `<div class="card"><button type="button" class="fold-head" id="btnFoldBuiltins">` +
    `<div class="row-title">${esc(t("tools_builtin"))} <span class="badge ${enabledCount===builtins.length?"ok":"warn"}">${esc(t("tools_enabled_count"))} ${enabledCount}/${builtins.length}</span></div>` +
    `<span class="fold-arrow ${STATE.builtinBoxOpen?"open":""}">${ICONS.chevron}</span></button>` +
    (STATE.builtinBoxOpen ? (builtinGroupsHtml || "<div class='card-pad row-sub'>-</div>") : "") +
    `</div>` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("tools_pinned"))}</div></div>` +
    ((tl.pinned || []).length ? tl.pinned.map(pid => `<div class="row"><span class="mono">${esc(pid)}</span><button type="button" class="btn sm" data-unpin="${esc(pid)}">${esc(t("skills_unpin"))}</button></div>`).join("") : "<div class='card-pad row-sub'>-</div>") +
    `</div>` +
    `<div class="card" id="subagentCard">` +
    `<div class="row"><div style="min-width:0;flex:1"><div class="row-title">${esc(t("subagent_title"))}</div><div class="row-sub">${esc(t("subagent_desc"))}</div></div>` +
    `<span class="badge ${sub.available?"ok":"warn"}">${esc(sub.available ? (t("subagent_ready") + (sub.version ? " · " + sub.version : "")) : t("subagent_missing"))}</span></div>` +
    (sub.executable ? `<div class="row"><span class="row-sub mono" style="overflow-wrap:anywhere">${esc(sub.executable)}</span><span class="row-sub">${esc(t("subagent_running"))}: ${esc(sub.running_count||0)}</span></div>` : "") +
    `<div class="row"><label class="gm-switch-row">${switchControl("chkSubagentEnabled", !!sub.enabled, "")}<span>${esc(t("subagent_enabled"))}</span></label></div>` +
    `<div class="row"><div style="min-width:0;flex:1"><label class="gm-switch-row">${switchControl("chkSubagentWrite", !!sub.allow_write, "")}<span>${esc(t("subagent_allow_write"))}</span></label><div class="row-sub">${esc(t("subagent_allow_write_hint"))}</div></div></div>` +
    `<div class="row"><span>${esc(t("subagent_model"))}</span><input class="input mono" id="inpSubModel" style="width:220px" value="${esc(sub.model||"")}" placeholder="${esc(t("subagent_model_ph"))}"></div>` +
    `<div class="row"><span>${esc(t("subagent_thinking"))}</span><select class="input" id="selSubThinking" style="width:160px">${thinkOpts.map(opt => `<option value="${esc(opt)}" ${(sub.thinking||"")===opt?"selected":""}>${esc(opt || t("subagent_thinking_default"))}</option>`).join("")}</select></div>` +
    `<div class="row"><span>${esc(t("subagent_timeout"))}</span><input class="input" id="inpSubTimeout" type="number" min="10" max="240" style="width:110px" value="${esc(sub.timeout||180)}"></div>` +
    `<div class="row"><span>${esc(t("subagent_concurrency"))}</span><input class="input" id="inpSubConc" type="number" min="1" max="4" style="width:110px" value="${esc(sub.max_concurrent||2)}"></div>` +
    `<div class="row"><span></span><button type="button" class="btn primary sm" id="btnSaveSubagent">${esc(t("btn_save"))}</button></div>` +
    `</div>`;
  $("#segCatalogMode").querySelectorAll("button").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      await postApi("/api/tools", {catalog_mode: b.dataset.cm});
      showToast(t("saved"));
      await refreshAll();
    });
  });
  $("#btnSaveTools").onclick = () => runAction($("#btnSaveTools"), async () => {
    const en = {read:true};
    panel.querySelectorAll("[data-ten]").forEach(el => { en[el.dataset.ten] = el.checked; });
    await postApi("/api/tools", {enabled:en, log_fold_lines:Number($("#inpFold").value), command_timeout:Number($("#inpTout").value), workflow_enabled:$("#chkWorkflow").checked});
    showToast(t("saved")); await refreshAll();
  });
  $("#btnFoldBuiltins").onclick = () => {
    STATE.builtinBoxOpen = !STATE.builtinBoxOpen;
    try{ localStorage.setItem("gm_builtin_open", STATE.builtinBoxOpen ? "1" : "0"); }catch(_e){}
    renderTools();
  };
  panel.querySelectorAll("[data-catfold]").forEach(b => {
    b.onclick = () => { STATE.collapsedCats[b.dataset.catfold] = !STATE.collapsedCats[b.dataset.catfold]; renderTools(); };
  });
  panel.querySelectorAll("[data-ben]").forEach(el => {
    el.onchange = () => runAction(null, async () => {
      await postApi("/api/tools", {builtin_id:el.dataset.ben, enabled:el.checked});
      await Promise.all([loadExtensions(), refreshAll()]);
    });
  });
  panel.querySelectorAll("[data-bpin]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/tools", {pin:b.dataset.bpin, pinned:b.dataset.on!=="1"}); await Promise.all([loadExtensions(), refreshAll()]); }); });
  panel.querySelectorAll("[data-unpin]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/tools", {pin:b.dataset.unpin, pinned:false}); await Promise.all([loadExtensions(), refreshAll()]); }); });
  $("#btnSaveSubagent").onclick = () => runAction($("#btnSaveSubagent"), async () => {
    await postApi("/api/subagent", {
      action: "update",
      enabled: $("#chkSubagentEnabled").checked,
      allow_write: $("#chkSubagentWrite").checked,
      model: $("#inpSubModel").value.trim(),
      thinking: $("#selSubThinking").value,
      timeout: Number($("#inpSubTimeout").value),
      max_concurrent: Number($("#inpSubConc").value),
    });
    showToast(t("saved"));
    await Promise.all([loadExtensions(), refreshAll()]);
  });
}

function renderSkills(){
  const panel = $("#mainPanel");
  const allSkills = (STATE.extensions && STATE.extensions.skills) || [];
  const pinned = new Set(((STATE.data && STATE.data.tools && STATE.data.tools.pinned) || []));
  const agentCounts = new Map();
  allSkills.forEach(s => {
    const tags = (s.agents && s.agents.length) ? s.agents : [s.source || "custom"];
    tags.forEach(a => agentCounts.set(a, (agentCounts.get(a) || 0) + 1));
  });
  const q = (STATE.skillQuery || "").trim().toLowerCase();
  const filtered = allSkills.filter(s => {
    const tags = (s.agents && s.agents.length) ? s.agents : [s.source || "custom"];
    if(STATE.skillAgent !== "all" && !tags.includes(STATE.skillAgent)) return false;
    if(!q) return true;
    return [s.name, s.title, s.description, s.source, s.linked_from, ...(tags)].join(" ").toLowerCase().includes(q);
  });

  const groupsMap = new Map();
  filtered.forEach(s => {
    let key = "general";
    if(STATE.skillGroupBy === "source"){
      key = s.custom ? t("skills_general_group") : (s.linked_from ? s.linked_from.split("/").slice(-3).join("/") : (s.source || "custom"));
    } else if(STATE.skillGroupBy === "alpha"){
      key = (s.name || "#").charAt(0).toUpperCase();
    } else {
      key = (s.group && s.group !== "general") ? s.group : t("skills_general_group");
    }
    if(!groupsMap.has(key)) groupsMap.set(key, []);
    groupsMap.get(key).push(s);
  });
  const groupKeys = Array.from(groupsMap.keys()).sort((a, b) => {
    const gen = t("skills_general_group");
    if(a === gen && b !== gen) return 1;
    if(b === gen && a !== gen) return -1;
    if(STATE.skillGroupBy === "series"){
      const diff = groupsMap.get(b).length - groupsMap.get(a).length;
      if(diff !== 0) return diff;
    }
    return a.localeCompare(b);
  });

  const skillRowHtml = s => {
    const pid = "skill:" + s.name;
    const tags = (s.agents && s.agents.length) ? s.agents : [s.source || "custom"];
    return `<div class="tag-bar">` +
      `<div class="tag-bar-main">` +
      `<div class="icon-box">${ICONS.file}</div>` +
      `<div class="tag-bar-body">` +
      `<div class="tag-bar-head"><span class="tag-bar-name">${esc(s.title || s.name)}</span>${s.title && s.title !== s.name ? `<span class="badge mono">${esc(s.name)}</span>` : ""}${tags.map(a => `<span class="pill-mini">${esc(a)}</span>`).join("")}</div>` +
      (s.description ? `<div class="tag-bar-desc">${esc(s.description)}</div>` : "") +
      `<div class="tag-bar-meta">${s.linked_from ? `<span class="mono">${esc(t("skills_linked_from"))} ${esc(s.linked_from)}</span>` : `<span class="mono">${esc(s.source || "custom")}</span>`}</div>` +
      `</div></div>` +
      `<div class="tag-bar-actions">` +
      `<button type="button" class="btn sm" data-skedit="${esc(s.name)}">SKILL.md</button>` +
      `<button type="button" class="btn sm" data-skpin="${esc(pid)}" data-on="${pinned.has(pid)?1:0}">${esc(pinned.has(pid)?t("skills_unpin"):t("skills_pin"))}</button>` +
      (s.custom ? `<button type="button" class="btn danger sm" data-skdel="${esc(s.name)}">${esc(t("btn_delete"))}</button>` : "") +
      switchControl("", !!s.enabled, `data-sken="${esc(s.name)}"`) +
      `</div></div>`;
  };

  const groupsHtml = groupKeys.map(gk => {
    const items = groupsMap.get(gk).slice().sort((a, b) => a.name.localeCompare(b.name));
    const isCollapsed = !!STATE.collapsedSkillGroups[gk];
    const allEnabled = items.every(i => !!i.enabled);
    const namesAttr = esc(JSON.stringify(items.map(i => i.name)));
    return `<div class="card" style="overflow:hidden">` +
      `<div class="fold-bar-head" data-skfold="${esc(gk)}">` +
      `<div style="display:flex;align-items:center;gap:8px;min-width:0">` +
      `<span class="fold-arrow ${isCollapsed?"":"open"}">${ICONS.chevron}</span>` +
      `<span style="font-weight:700;font-size:13px">${esc(gk)}</span>` +
      `<span class="badge">${items.length}</span>` +
      `</div>` +
      `<div style="display:flex;gap:6px;flex-shrink:0" onclick="event.stopPropagation()">` +
      `<button type="button" class="btn sm" data-skbatch="${namesAttr}" data-next="${allEnabled?"0":"1"}">${esc(allEnabled?t("skills_batch_off"):t("skills_batch_on"))}</button>` +
      `</div></div>` +
      (isCollapsed ? "" : items.map(skillRowHtml).join("")) +
      `</div>`;
  }).join("");

  function skillHelpHtml(){
    return `<div style="font-weight:700;font-size:13px">${esc(t("skills_help_title"))}</div>` +
      `<div class="help-guide-list">` +
      `<div class="help-guide-item"><strong>${esc(t("skills_help_1_t"))}</strong>${esc(t("skills_help_1_d"))}</div>` +
      `<div class="help-guide-item"><strong>${esc(t("skills_help_2_t"))}</strong>${esc(t("skills_help_2_d"))}</div>` +
      `<div class="help-guide-item"><strong>${esc(t("skills_help_3_t"))}</strong>${esc(t("skills_help_3_d"))}</div>` +
      `</div>`;
  }

  function openAddSkillModal(){
    let skTab = "new";
    const skDraft = {name:"", desc:"", body:"", folder:"", ghUrl:"", ghSub:""};
    const snapSkill = () => {
      const b = $("#modalBody");
      if(!b) return;
      if(b.querySelector("#skName")) skDraft.name = b.querySelector("#skName").value;
      if(b.querySelector("#skDesc")) skDraft.desc = b.querySelector("#skDesc").value;
      if(b.querySelector("#skBody")) skDraft.body = b.querySelector("#skBody").value;
      if(b.querySelector("#skImpDir")) skDraft.folder = b.querySelector("#skImpDir").value;
      if(b.querySelector("#skGhUrl")) skDraft.ghUrl = b.querySelector("#skGhUrl").value;
      if(b.querySelector("#skGhSub")) skDraft.ghSub = b.querySelector("#skGhSub").value;
    };
    const renderSkBody = () => {
      const body = $("#modalBody");
      const foot = $("#modalFoot");
      if(!body || !foot) return;
      const tabsHtml = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">` +
        `<div class="seg" id="skModeSeg">` +
        `<button type="button" data-m="new" class="${skTab==="new"?"on":""}">${esc(t("skills_tab_new"))}</button>` +
        `<button type="button" data-m="folder" class="${skTab==="folder"?"on":""}">${esc(t("skills_tab_folder"))}</button>` +
        `<button type="button" data-m="github" class="${skTab==="github"?"on":""}">${esc(t("skills_tab_github"))}</button>` +
        `</div></div>`;
      if(skTab === "folder"){
        body.innerHTML = tabsHtml + `<div class="form-stack">` +
          `<div><label class="field-lbl">${esc(t("skills_folder_lbl"))}</label>` +
          `<div style="display:flex;gap:8px"><input class="input mono" id="skImpDir" value="${esc(skDraft.folder)}" placeholder="${esc(t("skills_folder_ph"))}"><button type="button" class="btn sm" id="btnPickSkDir">${ICONS.folder}<span>${esc(t("skills_folder_pick"))}</span></button></div>` +
          `<div class="field-hint">${esc(t("skills_folder_hint"))}</div></div>` +
          `</div>`;
      } else if(skTab === "github"){
        body.innerHTML = tabsHtml + `<div class="form-stack">` +
          `<div><label class="field-lbl">${esc(t("skills_gh_lbl"))}</label><input class="input mono" id="skGhUrl" value="${esc(skDraft.ghUrl)}" placeholder="${esc(t("skills_gh_ph"))}"></div>` +
          `<div><label class="field-lbl">${esc(t("skills_gh_sub_lbl"))}</label><input class="input mono" id="skGhSub" value="${esc(skDraft.ghSub)}" placeholder="${esc(t("skills_gh_sub_ph"))}"><div class="field-hint">${esc(t("skills_gh_hint"))}</div></div>` +
          `</div>`;
      } else {
        body.innerHTML = tabsHtml + `<div class="form-stack">` +
          `<div><label class="field-lbl">${esc(t("skills_name_lbl"))}</label><input class="input" id="skName" value="${esc(skDraft.name)}" placeholder="my-skill"></div>` +
          `<div><label class="field-lbl">${esc(t("skills_desc_lbl"))}</label><input class="input" id="skDesc" value="${esc(skDraft.desc)}" placeholder="${esc(t("skills_desc_lbl"))}"></div>` +
          `<div><label class="field-lbl">${esc(t("skills_body_lbl"))}</label><textarea class="mono" id="skBody" rows="8" placeholder="# Instructions">${esc(skDraft.body)}</textarea></div>` +
          `</div>`;
      }
      foot.innerHTML = "";
      foot.style.justifyContent = "flex-end";
      const cBtn = document.createElement("button");
      cBtn.type = "button"; cBtn.className = "btn"; cBtn.textContent = t("btn_cancel"); cBtn.onclick = closeModal;
      const sBtn = document.createElement("button");
      sBtn.type = "button"; sBtn.className = "btn primary";
      sBtn.textContent = skTab === "new" ? t("btn_save") : t("skills_import_btn");
      sBtn.onclick = () => runAction(sBtn, async () => {
        snapSkill();
        let msg = t("saved");
        if(skTab === "folder"){
          const res = await postApi("/api/skills", {action:"import_folder", path:skDraft.folder});
          const cnt = ((res.result && res.result.imported) || []).length;
          msg = `${t("skills_import_btn")} (${cnt})`;
        } else if(skTab === "github"){
          const res = await postApi("/api/skills", {action:"import_github", url:skDraft.ghUrl, subpath:skDraft.ghSub});
          const cnt = ((res.result && res.result.imported) || []).length;
          msg = `${t("skills_import_btn")} (${cnt})`;
        } else {
          await postApi("/api/skills", {action:"save", name:skDraft.name, description:skDraft.desc, content:skDraft.body});
        }
        closeModal();
        await loadExtensions();
        renderSkills();
        showToast(msg);
      });
      foot.appendChild(cBtn);
      foot.appendChild(sBtn);

      body.querySelectorAll("#skModeSeg button").forEach(b => {
        b.onclick = () => { snapSkill(); skTab = b.dataset.m; renderSkBody(); };
      });
      const pickBtn = body.querySelector("#btnPickSkDir");
      if(pickBtn) pickBtn.onclick = () => pickPath("folder", "skill_import_dir");
    };
    openModal(t("skills_add_btn"), "", []);
    setModalHelp(skillHelpHtml());
    renderSkBody();
  }

  panel.innerHTML = `<div class="sec-head"><h1 class="sec-title">${esc(t("nav_skills"))}<button type="button" class="help-dot" id="btnSkillsHelp" title="${esc(t("skills_help_title"))}">?</button></h1></div>` +
    `<div class="toolbar-bar">` +
    `<div class="toolbar-group">` +
    `<input class="input search-input" id="skillSearchInp" value="${esc(STATE.skillQuery)}" placeholder="${esc(t("skills_filter_ph"))} (${allSkills.length})">` +
    `<select class="input select-compact" id="skillAgentSel"><option value="all">${esc(t("skills_all_agents"))}</option>${Array.from(agentCounts.keys()).sort().map(a => `<option value="${esc(a)}" ${STATE.skillAgent===a?"selected":""}>${esc(a)} (${agentCounts.get(a)})</option>`).join("")}</select>` +
    `</div>` +
    `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">` +
    `<div class="seg" id="skillGroupSeg">` +
    `<button type="button" data-g="series" class="${STATE.skillGroupBy==="series"?"on":""}">${esc(t("skills_group_series"))}</button>` +
    `<button type="button" data-g="source" class="${STATE.skillGroupBy==="source"?"on":""}">${esc(t("skills_group_source"))}</button>` +
    `<button type="button" data-g="alpha" class="${STATE.skillGroupBy==="alpha"?"on":""}">${esc(t("skills_group_alpha"))}</button>` +
    `</div>` +
    `<button type="button" class="btn sm" id="btnRescanSkills">${esc(t("skills_rescan"))}</button>` +
    `<button type="button" class="btn primary sm" id="btnNewSkill">+ ${esc(t("skills_add_btn"))}</button>` +
    `</div></div>` +
    (groupsHtml || `<div class="card card-pad row-sub">${esc(t("skills_empty"))}</div>`);

  $("#btnSkillsHelp").onclick = () => openModal(t("skills_help_title"), skillHelpHtml());
  $("#skillSearchInp").oninput = e => {
    STATE.skillQuery = e.target.value;
    const pos = e.target.selectionStart || STATE.skillQuery.length;
    renderSkills();
    const el = $("#skillSearchInp");
    if(el){ el.focus(); try{ el.setSelectionRange(pos, pos); }catch(_e){} }
  };
  $("#skillAgentSel").onchange = e => { STATE.skillAgent = e.target.value; renderSkills(); };
  $("#skillGroupSeg").querySelectorAll("button").forEach(b => {
    b.onclick = () => {
      STATE.skillGroupBy = b.dataset.g;
      try{ localStorage.setItem("gm_skill_groupby", STATE.skillGroupBy); }catch(_e){}
      renderSkills();
    };
  });
  $("#btnRescanSkills").onclick = () => runAction($("#btnRescanSkills"), async () => { await loadExtensions(); renderSkills(); showToast(t("saved")); });
  $("#btnNewSkill").onclick = openAddSkillModal;
  panel.querySelectorAll("[data-skfold]").forEach(el => {
    el.onclick = () => { STATE.collapsedSkillGroups[el.dataset.skfold] = !STATE.collapsedSkillGroups[el.dataset.skfold]; renderSkills(); };
  });
  panel.querySelectorAll("[data-skbatch]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const names = JSON.parse(b.dataset.skbatch || "[]");
      await postApi("/api/skills", {action:"batch_toggle", names, enabled: b.dataset.next === "1"});
      await loadExtensions(); renderSkills();
    });
  });
  panel.querySelectorAll("[data-skedit]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const res = await postApi("/api/skills", {action:"read", name:b.dataset.skedit});
      const skill = res.result || {};
      openModal(skill.name || "SKILL.md", `<textarea class="mono" id="skEditBody" rows="12">${esc(skill.content||"")}</textarea>`, [
        {label: t("btn_cancel"), cls:"btn", onClick: closeModal},
        {label: t("btn_save"), cls:"btn primary", onClick: async () => { await postApi("/api/skills", {action:"save", name:skill.name, description:skill.description||"", content:$("#skEditBody").value}); closeModal(); await loadExtensions(); renderSkills(); }},
      ]);
    });
  });
  panel.querySelectorAll("[data-sken]").forEach(el => { el.onchange = () => runAction(null, async () => { await postApi("/api/skills", {action:"toggle", name:el.dataset.sken, enabled:el.checked}); await loadExtensions(); }); });
  panel.querySelectorAll("[data-skpin]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/tools", {pin:b.dataset.skpin, pinned:b.dataset.on!=="1"}); await refreshAll(); renderSkills(); }); });
  panel.querySelectorAll("[data-skdel]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/skills", {action:"delete", name:b.dataset.skdel}); await loadExtensions(); renderSkills(); }); });
}

function mcpHelpHtml(){
  return `<div style="font-weight:700;font-size:13px">${esc(t("mcps_help_title"))}</div>` +
    `<div class="help-guide-list">` +
    `<div class="help-guide-item"><strong>${esc(t("mcps_help_1_t"))}</strong>${esc(t("mcps_help_1_d"))}</div>` +
    `<div class="help-guide-item"><strong>${esc(t("mcps_help_2_t"))}</strong>${esc(t("mcps_help_2_d"))}</div>` +
    `<div class="help-guide-item"><strong>${esc(t("mcps_help_3_t"))}</strong>${esc(t("mcps_help_3_d"))}</div>` +
    `</div>`;
}

function openMcpModal(editData){
  const isEdit = !!(editData && editData.name);
  let mode = "form";
  let tr = isEdit ? (editData.transport_label || editData.transport || "stdio") : "stdio";
  let kvRows = [];
  if(isEdit){
    const keys = tr === "stdio" ? (editData.env_keys || []) : (editData.header_keys || []);
    kvRows = keys.map(k => ({k: k, v: "__KEEP__", saved: true}));
  }
  let showCustomOAuth = isEdit && !!(editData.oauth_client_id || editData.has_oauth_secret);
  let oauthLoggedIn = isEdit && !!editData.oauth_logged_in;
  const draft = {
    name: isEdit ? editData.name : "",
    note: isEdit ? (editData.note || "") : "",
    target: isEdit ? (tr === "stdio" ? (editData.command_line || editData.command || "") : (editData.url || "")) : "",
    timeout: isEdit && editData.startup_timeout ? String(editData.startup_timeout) : "",
    oauthCid: isEdit ? (editData.oauth_client_id || "") : "",
    oauthCsec: (isEdit && editData.has_oauth_secret) ? "__KEEP__" : "",
    jsonText: isEdit ? JSON.stringify({mcpServers: {[editData.name]: tr === "stdio" ? {command: editData.command || "", args: editData.args || []} : {type: tr, url: editData.url || ""}}}, null, 2) : "",
  };

  const snapshotInputs = () => {
    const body = $("#modalBody");
    if(!body) return;
    const jEl = body.querySelector("#mcpJsonInp");
    if(jEl) draft.jsonText = jEl.value;
    const nEl = body.querySelector("#mcpMName");
    if(nEl) draft.name = nEl.value;
    const noteEl = body.querySelector("#mcpMNote");
    if(noteEl) draft.note = noteEl.value;
    const tgtEl = body.querySelector("#mcpMTarget");
    if(tgtEl) draft.target = tgtEl.value;
    const tEl = body.querySelector("#mcpMTimeout");
    if(tEl) draft.timeout = tEl.value;
    const cidEl = body.querySelector("#mcpOAuthCid");
    if(cidEl) draft.oauthCid = cidEl.value;
    const csecEl = body.querySelector("#mcpOAuthCsec");
    if(csecEl) draft.oauthCsec = csecEl.value;
    kvRows = kvRows.map((oldRow, idx) => {
      const kEl = body.querySelector(`[data-kvk="${idx}"]`);
      const vEl = body.querySelector(`[data-kvv="${idx}"]`);
      if(!kEl) return oldRow;
      const typedV = vEl ? vEl.value : "";
      return {
        k: kEl.value,
        v: (oldRow.saved && !typedV) ? "__KEEP__" : typedV,
        saved: oldRow.saved && !typedV,
      };
    });
  };

  const buildPayload = () => {
    snapshotInputs();
    const kvObj = {};
    kvRows.forEach(r => {
      const k = (r.k || "").trim();
      if(k) kvObj[k] = r.v || "";
    });
    const tgt = (draft.target || "").trim();
    const tout = (draft.timeout || "").trim();
    const payload = {
      name: (draft.name || "").trim(),
      note: (draft.note || "").trim(),
      transport: tr === "stdio" ? "stdio" : "http",
      transport_label: tr,
      enabled: isEdit ? !!editData.enabled : true,
    };
    if(tout) payload.startup_timeout = Number(tout);
    if(tr === "stdio"){
      payload.command = tgt;
      payload.env = kvObj;
    } else {
      payload.url = tgt;
      payload.headers = kvObj;
      if(draft.oauthCid.trim()) payload.oauth_client_id = draft.oauthCid.trim();
      if(draft.oauthCsec.trim()) payload.oauth_client_secret = draft.oauthCsec.trim();
    }
    return payload;
  };

  const renderModalBody = () => {
    const body = $("#modalBody");
    const foot = $("#modalFoot");
    if(!body || !foot) return;
    const sourcesText = isEdit && editData.sources && editData.sources.length ? editData.sources.join(", ") : "GeminiMate";
    const headerRow = `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:14px">` +
      `<span class="row-sub">${esc(mode==="form" ? t("mcps_sources_found") + ": " + sourcesText : t("mcps_json_hint"))}</span>` +
      `<div class="seg" id="mcpModeSeg"><button type="button" data-m="form" class="${mode==="form"?"on":""}">${esc(t("mcps_mode_form"))}</button><button type="button" data-m="json" class="${mode==="json"?"on":""}">${esc(t("mcps_mode_json"))}</button></div>` +
      `</div>`;

    if(mode === "json"){
      body.innerHTML = headerRow +
        `<div class="form-stack"><textarea class="mono" id="mcpJsonInp" rows="11" placeholder='{"mcpServers": {"github": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"]}}}'>${esc(draft.jsonText)}</textarea></div>`;
    } else {
      const targetLbl = tr === "stdio" ? t("mcps_command") : "URL";
      const targetPh = tr === "stdio" ? "npx -y @modelcontextprotocol/server-github" : "mcp.example.com/mcp";
      const targetHint = tr === "stdio" ? t("mcps_command_hint") : t("mcps_url_hint");
      const kvLbl = tr === "stdio" ? t("mcps_env") : t("mcps_headers");
      const oauthSection = tr === "stdio" ? "" : (
        `<div class="form-2col-lbl">${esc(t("mcps_oauth_lbl"))}</div>` +
        `<div class="form-2col-ctrl">` +
        `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">` +
        (oauthLoggedIn
          ? `<span class="badge ok">● ${esc(t("mcps_oauth_ok"))}</span><button type="button" class="btn sm" id="btnMcpOAuthStart">${esc(t("mcps_oauth_relogin"))}</button><button type="button" class="btn sm" id="btnMcpOAuthLogout">${esc(t("mcps_oauth_logout"))}</button>`
          : `<button type="button" class="btn sm" id="btnMcpOAuthStart">${esc(t("mcps_oauth_btn"))}</button>`) +
        `<button type="button" class="btn sm" id="btnToggleCustomOAuth">${esc(t("mcps_oauth_custom"))} ${showCustomOAuth?"▾":"▸"}</button>` +
        `</div>` +
        `<div class="field-hint">${esc(t("mcps_oauth_hint"))}</div>` +
        (showCustomOAuth
          ? `<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px"><input class="input mono" id="mcpOAuthCid" value="${esc(draft.oauthCid)}" placeholder="${esc(t("mcps_oauth_cid"))}"><input class="input mono" id="mcpOAuthCsec" type="password" value="${draft.oauthCsec==="__KEEP__"?"":esc(draft.oauthCsec)}" placeholder="${esc(draft.oauthCsec==="__KEEP__"?t("mcps_keep_ph"):t("mcps_oauth_csec"))}"></div>`
          : "") +
        `</div>`
      );

      body.innerHTML = headerRow + `<div class="form-2col">` +
        `<div class="form-2col-lbl">${esc(t("mcps_name"))}</div>` +
        `<div class="form-2col-ctrl"><input class="input" id="mcpMName" value="${esc(draft.name)}" ${isEdit?"readonly":""} placeholder="github"><div class="field-hint">${esc(t("mcps_name_hint"))}</div></div>` +

        `<div class="form-2col-lbl">${esc(t("mcps_note"))}</div>` +
        `<div class="form-2col-ctrl"><input class="input" id="mcpMNote" value="${esc(draft.note)}" placeholder="${esc(t("mcps_note_hint"))}"></div>` +

        `<div class="form-2col-lbl">${esc(t("mcps_transport"))}</div>` +
        `<div class="form-2col-ctrl"><div class="seg" id="mcpTrSeg" style="width:fit-content">` +
        `<button type="button" data-tr="stdio" class="${tr==="stdio"?"on":""}">${esc(t("mcps_tr_cmd"))}</button>` +
        `<button type="button" data-tr="http" class="${tr==="http"?"on":""}">HTTP</button>` +
        `<button type="button" data-tr="sse" class="${tr==="sse"?"on":""}">SSE</button>` +
        `</div></div>` +

        `<div class="form-2col-lbl">${esc(targetLbl)}</div>` +
        `<div class="form-2col-ctrl"><input class="input mono" id="mcpMTarget" value="${esc(draft.target)}" placeholder="${esc(targetPh)}"><div class="field-hint">${esc(targetHint)}</div></div>` +

        `<div class="form-2col-lbl">${esc(kvLbl)}</div>` +
        `<div class="form-2col-ctrl">` +
        `<div style="display:flex;flex-direction:column;gap:6px">` +
        kvRows.map((r, idx) => `<div class="kv-row"><input class="input mono" data-kvk="${idx}" value="${esc(r.k)}" placeholder="${tr==="stdio"?"API_KEY":"Authorization"}"><input class="input mono" data-kvv="${idx}" value="${r.saved?"":esc(r.v)}" placeholder="${esc(r.saved?t("mcps_keep_ph"):"value")}"><button type="button" class="btn sm" data-kvdel="${idx}">✕</button></div>`).join("") +
        `<div><button type="button" class="btn sm" id="btnAddKvRow">${esc(t("mcps_kv_add"))}</button></div>` +
        `</div></div>` +

        oauthSection +

        `<div class="form-2col-lbl">${esc(t("mcps_timeout"))}</div>` +
        `<div class="form-2col-ctrl"><input class="input" id="mcpMTimeout" type="number" min="1" max="300" value="${esc(draft.timeout)}" placeholder="15" style="max-width:140px"><div class="field-hint">${esc(t("mcps_timeout_hint"))}</div></div>` +
        `</div>`;
    }

    foot.innerHTML = "";
    foot.style.justifyContent = isEdit ? "space-between" : "flex-end";
    if(isEdit){
      const leftGrp = document.createElement("div");
      leftGrp.style.display = "flex"; leftGrp.style.gap = "8px";
      const rmBtn = document.createElement("button");
      rmBtn.type = "button"; rmBtn.className = "btn danger sm"; rmBtn.textContent = t("mcps_remove");
      rmBtn.onclick = () => runAction(rmBtn, async () => {
        await postApi("/api/mcps", {action:"delete", name:editData.name});
        closeModal();
        await loadExtensions();
        renderMcps();
      });
      const cpBtn = document.createElement("button");
      cpBtn.type = "button"; cpBtn.className = "btn sm"; cpBtn.textContent = t("mcps_copy_cfg");
      cpBtn.onclick = () => copyText(draft.jsonText || "{}");
      leftGrp.appendChild(rmBtn);
      leftGrp.appendChild(cpBtn);
      foot.appendChild(leftGrp);
    }

    const rightGrp = document.createElement("div");
    rightGrp.style.display = "flex"; rightGrp.style.gap = "8px";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button"; cancelBtn.className = "btn"; cancelBtn.textContent = t("btn_cancel"); cancelBtn.onclick = closeModal;
    const submitBtn = document.createElement("button");
    submitBtn.type = "button"; submitBtn.className = "btn primary"; submitBtn.textContent = mode === "json" ? t("mcps_import") : t("btn_save");
    submitBtn.onclick = () => runAction(submitBtn, async () => {
      if(mode === "json"){
        await postApi("/api/mcps", {action:"import_json", json_text:$("#mcpJsonInp").value, auto_refresh:true});
      } else {
        const payload = buildPayload();
        await postApi("/api/mcps", {action:"upsert", server:payload, auto_refresh:true});
      }
      closeModal();
      await loadExtensions();
      renderMcps();
      showToast(t("saved"));
    });
    rightGrp.appendChild(cancelBtn);
    rightGrp.appendChild(submitBtn);
    foot.appendChild(rightGrp);

    body.querySelectorAll("#mcpModeSeg button").forEach(b => {
      b.onclick = () => { snapshotInputs(); mode = b.dataset.m; renderModalBody(); };
    });
    if(mode === "form"){
      body.querySelectorAll("#mcpTrSeg button").forEach(b => {
        b.onclick = () => { snapshotInputs(); tr = b.dataset.tr; renderModalBody(); };
      });
      const addKvBtn = body.querySelector("#btnAddKvRow");
      if(addKvBtn) addKvBtn.onclick = () => { snapshotInputs(); kvRows.push({k:"", v:"", saved:false}); renderModalBody(); };
      body.querySelectorAll("[data-kvdel]").forEach(b => {
        b.onclick = () => { snapshotInputs(); kvRows.splice(Number(b.dataset.kvdel), 1); renderModalBody(); };
      });
      const toggleCustomBtn = body.querySelector("#btnToggleCustomOAuth");
      if(toggleCustomBtn) toggleCustomBtn.onclick = () => { snapshotInputs(); showCustomOAuth = !showCustomOAuth; renderModalBody(); };
      const oauthBtn = body.querySelector("#btnMcpOAuthStart");
      if(oauthBtn) oauthBtn.onclick = () => runAction(oauthBtn, async () => {
        const payload = buildPayload();
        const res = await postApi("/api/mcps", {action:"oauth_start", name:payload.name, server:payload});
        const authUrl = res.item && res.item.authorize_url;
        if(!authUrl) throw new Error("未返回授权链接");
        openExternalUrl(authUrl);
        showToast(t("mcps_oauth_wait"));
        stopOAuthPoll();
        let tries = 0;
        oauthPollTimer = setInterval(async () => {
          tries += 1;
          if(tries > 60 || !$("#gmModal").classList.contains("open")){ stopOAuthPoll(); return; }
          try{
            await loadExtensions();
            const found = ((STATE.extensions && STATE.extensions.mcps) || []).find(m => m.name === payload.name);
            if(found && found.oauth_logged_in){
              stopOAuthPoll();
              oauthLoggedIn = true;
              renderModalBody();
              renderMcps();
              showToast(t("mcps_oauth_done"));
            }
          }catch(_e){}
        }, 1500);
      });
      const logoutBtn = body.querySelector("#btnMcpOAuthLogout");
      if(logoutBtn) logoutBtn.onclick = () => runAction(logoutBtn, async () => {
        await postApi("/api/mcps", {action:"oauth_logout", name:draft.name});
        oauthLoggedIn = false;
        await loadExtensions();
        renderModalBody();
        renderMcps();
        showToast(t("saved"));
      });
    }
  };
  openModal(isEdit ? editData.name : t("mcps_modal_title"), "", []);
  setModalHelp(mcpHelpHtml());
  renderModalBody();
}

function openAddMcpModal(){ openMcpModal(null); }

function renderMcps(){
  const panel = $("#mainPanel");
  const allMcps = (STATE.extensions && STATE.extensions.mcps) || [];
  const pinned = new Set(((STATE.data && STATE.data.tools && STATE.data.tools.pinned) || []));
  const q = (STATE.mcpQuery || "").trim().toLowerCase();
  const list = allMcps.filter(m => {
    if(!q) return true;
    return [m.name, m.note, m.display_target, m.transport_label, ...(m.sources || [])].join(" ").toLowerCase().includes(q);
  }).sort((a, b) => STATE.mcpSortAsc ? a.name.localeCompare(b.name) : b.name.localeCompare(a.name));

  const activeList = list.filter(m => !!m.enabled);
  const disabledList = list.filter(m => !m.enabled);
  const closedExpanded = STATE.mcpClosedOpen || activeList.length === 0;

  const mcpRowHtml = m => {
    const tools = m.tools || [];
    const expanded = !!STATE.expandedMcpTools[m.name];
    const statusCls = !m.enabled ? "" : (m.healthy ? "ok" : (m.last_error ? "bad" : "warn"));
    const targetText = m.display_target || m.url || m.command || "";
    const iconSvg = m.transport === "http" ? ICONS.globe : ICONS.bolt;
    const sources = (m.sources && m.sources.length) ? m.sources : [];
    const toolsDrawer = expanded && tools.length ? `<div class="tool-drawer">${tools.map(tl => {
      const pid = "mcp:" + m.name + ":" + tl.name;
      return `<div class="tool-drawer-row"><div style="min-width:0"><span class="mono" style="font-weight:650">${esc(tl.name)}</span>${tl.description ? ` <span class="row-sub">— ${esc(tl.description)}</span>` : ""}</div><button type="button" class="btn sm" data-mpin="${esc(pid)}" data-on="${pinned.has(pid)?1:0}">${esc(pinned.has(pid)?t("skills_unpin"):t("skills_pin"))}</button></div>`;
    }).join("")}</div>` : "";

    return `<div class="tag-bar">` +
      `<div class="tag-bar-main">` +
      `<div class="icon-box">${iconSvg}</div>` +
      `<div class="tag-bar-body">` +
      `<div class="tag-bar-head">` +
      `<span class="tag-bar-name">${esc(m.name)}</span>` +
      `<span class="badge">${esc((m.transport_label || m.transport || "stdio").toUpperCase())}</span>` +
      (m.oauth_logged_in ? `<span class="badge ok">● ${esc(t("mcps_oauth_ok"))}</span>` : "") +
      sources.map(src => `<span class="pill-mini">${esc(src)}</span>`).join("") +
      `<button type="button" class="tool-btn-link" data-mexpand="${esc(m.name)}"><span class="status-dot ${statusCls}"></span><span>${tools.length} ${esc(t("mcps_tools_unit"))}</span>${tools.length ? (expanded?" ▴":" ▾") : ""}</button>` +
      `</div>` +
      (targetText ? `<div class="tag-bar-meta mono">${esc(targetText)}</div>` : "") +
      (m.note ? `<div class="tag-bar-desc">${esc(m.note)}</div>` : "") +
      (m.last_error ? `<div class="tag-bar-meta" style="color:var(--bad)">${esc(m.last_error)}</div>` : "") +
      toolsDrawer +
      `</div></div>` +
      `<div class="tag-bar-actions">` +
      `<button type="button" class="btn sm" data-medit="${esc(m.name)}">${esc(t("mcps_edit"))}</button>` +
      (m.enabled ? `<button type="button" class="btn sm" data-mref="${esc(m.name)}">${esc(t("mcps_refresh"))}</button>` : "") +
      switchControl("", !!m.enabled, `data-men="${esc(m.name)}"`) +
      `</div></div>`;
  };

  panel.innerHTML = `<div class="sec-head"><h1 class="sec-title">${esc(t("nav_mcps"))}<button type="button" class="help-dot" id="btnMcpsHelp" title="${esc(t("mcps_help_title"))}">?</button></h1></div>` +
    `<div class="toolbar-bar">` +
    `<div class="toolbar-group">` +
    `<input class="input search-input" id="mcpSearchInp" value="${esc(STATE.mcpQuery)}" placeholder="${esc(t("mcps_search_ph"))} (${allMcps.length})">` +
    `</div>` +
    `<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">` +
    `<div class="seg" id="mcpSortSeg">` +
    `<button type="button" data-s="asc" class="${STATE.mcpSortAsc?"on":""}">A→Z</button>` +
    `<button type="button" data-s="desc" class="${!STATE.mcpSortAsc?"on":""}">Z→A</button>` +
    `</div>` +
    `<button type="button" class="btn sm" id="btnRescanMcps">${esc(t("mcps_rescan"))}</button>` +
    `<button type="button" class="btn primary sm" id="btnOpenAddMcp">+ ${esc(t("mcps_add"))}</button>` +
    `</div></div>` +
    `<div class="card" style="overflow:hidden">${activeList.length ? activeList.map(mcpRowHtml).join("") : `<div class="card-pad row-sub">${esc(t("mcps_empty_active"))}</div>`}</div>` +
    (disabledList.length ? `<div class="card" style="overflow:hidden">` +
      `<button type="button" class="fold-bar-head" id="btnFoldClosedMcps"><span style="font-size:12.5px;font-weight:700;color:var(--ink-secondary)">${esc(t("mcps_disabled_sec"))} <span class="badge">${disabledList.length}</span></span><span class="fold-arrow ${closedExpanded?"open":""}">${ICONS.chevron}</span></button>` +
      (closedExpanded ? disabledList.map(mcpRowHtml).join("") : "") +
      `</div>` : "");

  $("#btnMcpsHelp").onclick = () => openModal(t("mcps_help_title"), mcpHelpHtml());
  $("#mcpSearchInp").oninput = e => {
    STATE.mcpQuery = e.target.value;
    const pos = e.target.selectionStart || STATE.mcpQuery.length;
    renderMcps();
    const el = $("#mcpSearchInp");
    if(el){ el.focus(); try{ el.setSelectionRange(pos, pos); }catch(_e){} }
  };
  $("#mcpSortSeg").querySelectorAll("button").forEach(b => {
    b.onclick = () => {
      STATE.mcpSortAsc = b.dataset.s === "asc";
      try{ localStorage.setItem("gm_mcp_sort", STATE.mcpSortAsc ? "asc" : "desc"); }catch(_e){}
      renderMcps();
    };
  });
  $("#btnRescanMcps").onclick = () => runAction($("#btnRescanMcps"), async () => { await postApi("/api/mcps", {action:"rescan"}); await loadExtensions(); renderMcps(); showToast(t("saved")); });
  $("#btnOpenAddMcp").onclick = openAddMcpModal;
  const foldClosedBtn = $("#btnFoldClosedMcps");
  if(foldClosedBtn) foldClosedBtn.onclick = () => { STATE.mcpClosedOpen = !closedExpanded; renderMcps(); };
  panel.querySelectorAll("[data-medit]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const res = await postApi("/api/mcps", {action:"get_edit", name:b.dataset.medit});
      openMcpModal(res.item || null);
    });
  });
  panel.querySelectorAll("[data-mexpand]").forEach(b => {
    b.onclick = () => { STATE.expandedMcpTools[b.dataset.mexpand] = !STATE.expandedMcpTools[b.dataset.mexpand]; renderMcps(); };
  });
  panel.querySelectorAll("[data-mpin]").forEach(b => {
    b.onclick = () => runAction(b, async () => { await postApi("/api/tools", {pin:b.dataset.mpin, pinned:b.dataset.on!=="1"}); await refreshAll(); renderMcps(); });
  });
  panel.querySelectorAll("[data-men]").forEach(el => {
    el.onchange = () => runAction(null, async () => {
      await postApi("/api/mcps", {action:"toggle", name:el.dataset.men, enabled:el.checked, auto_refresh:true});
      await loadExtensions(); renderMcps();
    });
  });
  panel.querySelectorAll("[data-mref]").forEach(b => { b.onclick = () => runAction(b, async () => { await postApi("/api/mcps", {action:"refresh", name:b.dataset.mref}); showToast(t("saved")); await loadExtensions(); renderMcps(); }); });
}

function openSshModal(editData){
  const isEdit = !!(editData && editData.alias);
  let authType = isEdit ? (editData.auth_type || "key") : "key";
  let showPwd = false;
  let showPp = false;
  let advOpen = isEdit && !!(editData.proxy_command || editData.fallback_host || (editData.access && editData.access !== "readonly"));
  let cfgOpen = false;
  let cfgCandidates = null;
  const draft = {
    alias: isEdit ? editData.alias : "",
    host: isEdit ? (editData.host || "") : "",
    fallbackHost: isEdit ? (editData.fallback_host || "") : "",
    port: isEdit ? String(editData.port || 22) : "22",
    username: isEdit ? (editData.username || "") : "",
    password: (isEdit && editData.has_password) ? "__KEEP__" : "",
    keyPath: isEdit ? (editData.key_path || "") : "",
    passphrase: (isEdit && editData.has_passphrase) ? "__KEEP__" : "",
    access: isEdit ? (editData.access || "readonly") : "readonly",
    proxyCmd: isEdit ? (editData.proxy_command || "") : "",
  };
  const snapSsh = () => {
    const b = $("#modalBody");
    if(!b) return;
    if(b.querySelector("#sshMHost")) draft.host = b.querySelector("#sshMHost").value;
    if(b.querySelector("#sshMPort")) draft.port = b.querySelector("#sshMPort").value;
    if(b.querySelector("#sshMUser")) draft.username = b.querySelector("#sshMUser").value;
    if(b.querySelector("#sshMPwd")){
      const typed = b.querySelector("#sshMPwd").value;
      draft.password = (!typed && isEdit && editData.has_password) ? "__KEEP__" : typed;
    }
    if(b.querySelector("#sshMKey")) draft.keyPath = b.querySelector("#sshMKey").value;
    if(b.querySelector("#sshMPp")){
      const typedPp = b.querySelector("#sshMPp").value;
      draft.passphrase = (!typedPp && isEdit && editData.has_passphrase) ? "__KEEP__" : typedPp;
    }
    if(b.querySelector("#sshMAlias")) draft.alias = b.querySelector("#sshMAlias").value;
    if(b.querySelector("#sshMFallback")) draft.fallbackHost = b.querySelector("#sshMFallback").value;
    if(b.querySelector("#sshMAccess")) draft.access = b.querySelector("#sshMAccess").value;
    if(b.querySelector("#sshMProxy")) draft.proxyCmd = b.querySelector("#sshMProxy").value;
  };
  const updatePreview = () => {
    const hEl = $("#sshMHost");
    const uEl = $("#sshMUser");
    const pEl = $("#sshMPort");
    const hostVal = (hEl ? hEl.value : draft.host).trim() || "host";
    const userVal = (uEl ? uEl.value : draft.username).trim() || "user";
    const portVal = (pEl ? pEl.value : draft.port).trim() || "22";
    setModalSubtitle(`${userVal}@${hostVal}:${portVal}`);
  };
  const renderSshBody = () => {
    const body = $("#modalBody");
    const foot = $("#modalFoot");
    if(!body || !foot) return;
    const dropdownHtml = cfgOpen ? `<div class="dropdown-menu">${
      (cfgCandidates && cfgCandidates.length)
        ? cfgCandidates.map((c, idx) => `<button type="button" class="dropdown-item" data-sshcfg="${idx}"><strong style="font-size:12.5px">${esc(c.label)}</strong><span class="row-sub mono">${esc(c.username)}@${esc(c.host)}:${c.port||22}</span></button>`).join("")
        : `<div class="row-sub" style="padding:8px 10px">${esc(t("remote_import_empty"))}</div>`
    }</div>` : "";

    const authBodyHtml = authType === "password"
      ? `<div class="input-icon-wrap" style="margin-top:8px"><input class="input" id="sshMPwd" type="${showPwd?"text":"password"}" value="${draft.password==="__KEEP__"?"":esc(draft.password)}" placeholder="${esc(draft.password==="__KEEP__"?t("mcps_keep_ph"):t("remote_pwd_ph"))}"><button type="button" class="input-icon-btn" id="btnEyePwd">${ICONS.eye}</button></div>`
      : `<div style="display:flex;flex-direction:column;gap:8px;margin-top:8px">` +
        `<div class="input-icon-wrap"><input class="input mono" id="sshMKey" value="${esc(draft.keyPath)}" placeholder="${esc(t("remote_key_ph"))}"><button type="button" class="input-icon-btn" id="btnPickSshModalKey">${ICONS.file}</button></div>` +
        `<div><label class="field-lbl">${esc(t("remote_passphrase"))}</label><div class="input-icon-wrap"><input class="input" id="sshMPp" type="${showPp?"text":"password"}" value="${draft.passphrase==="__KEEP__"?"":esc(draft.passphrase)}" placeholder="${esc(draft.passphrase==="__KEEP__"?t("mcps_keep_ph"):t("remote_passphrase_ph"))}"><button type="button" class="input-icon-btn" id="btnEyePp">${ICONS.eye}</button></div></div>` +
        `</div>`;

    const advBodyHtml = advOpen
      ? `<div class="form-stack" style="margin-top:8px;padding:10px 12px;border-radius:10px;background:var(--glass-input);border:1px solid var(--divider)">` +
        `<div><label class="field-lbl">${esc(t("remote_alias_lbl"))}</label><input class="input" id="sshMAlias" value="${esc(draft.alias)}" ${isEdit?"readonly":""} placeholder="${esc(t("remote_alias_ph"))}"></div>` +
        `<div><label class="field-lbl">${esc(t("remote_fallback_lbl"))}</label><input class="input mono" id="sshMFallback" value="${esc(draft.fallbackHost)}" placeholder="${esc(t("remote_fallback_ph"))}"></div>` +
        `<div><label class="field-lbl">${esc(t("remote_access_lbl"))}</label><select class="input" id="sshMAccess"><option value="readonly" ${draft.access==="readonly"?"selected":""}>${esc(t("remote_ro"))}</option><option value="readwrite" ${draft.access==="readwrite"?"selected":""}>${esc(t("remote_rw"))}</option></select></div>` +
        `<div><label class="field-lbl">${esc(t("remote_proxy_lbl"))}</label><input class="input mono" id="sshMProxy" value="${esc(draft.proxyCmd)}" placeholder="${esc(t("remote_proxy_ph"))}"></div>` +
        `</div>`
      : "";

    body.innerHTML = `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:14px">` +
      `<span class="proto-pill">${ICONS.remote}<span>SSH</span></span>` +
      `<div class="ssh-cfg-box"><button type="button" class="btn sm" id="btnSshCfgImport">${ICONS.file}<span>${esc(t("remote_import_cfg"))} ▾</span></button>${dropdownHtml}</div>` +
      `</div>` +
      `<div class="form-stack">` +
      `<div style="display:grid;grid-template-columns:1fr 96px;gap:10px">` +
      `<div><label class="field-lbl">${esc(t("remote_host"))}</label><input class="input mono" id="sshMHost" value="${esc(draft.host)}" placeholder="${esc(t("remote_host_ph"))}"></div>` +
      `<div><label class="field-lbl">${esc(t("remote_port"))}</label><input class="input mono" id="sshMPort" type="number" min="1" max="65535" value="${esc(draft.port)}"></div>` +
      `</div>` +
      `<div><label class="field-lbl">${esc(t("remote_user"))}</label><input class="input" id="sshMUser" value="${esc(draft.username)}" placeholder="${esc(t("remote_user_ph"))}"></div>` +
      `<div><label class="field-lbl">${esc(t("remote_auth"))}</label><div class="seg" id="sshAuthSeg" style="width:fit-content">` +
      `<button type="button" data-a="password" class="${authType==="password"?"on":""}">${esc(t("remote_auth_pwd"))}</button>` +
      `<button type="button" data-a="key" class="${authType==="key"?"on":""}">${esc(t("remote_auth_key"))}</button>` +
      `</div>${authBodyHtml}</div>` +
      `<div><button type="button" class="tool-btn-link" id="btnToggleSshAdv" style="padding:2px 0;font-size:12.5px"><span class="fold-arrow ${advOpen?"open":""}">${ICONS.chevron}</span><span>${esc(t("remote_adv"))}</span></button>${advBodyHtml}</div>` +
      `</div>`;

    foot.innerHTML = "";
    foot.style.justifyContent = "flex-end";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button"; cancelBtn.className = "btn"; cancelBtn.textContent = t("btn_cancel"); cancelBtn.onclick = closeModal;
    const submitBtn = document.createElement("button");
    submitBtn.type = "button"; submitBtn.className = "btn primary";
    submitBtn.textContent = isEdit ? t("remote_save_reconnect") : t("remote_save_connect");
    submitBtn.onclick = () => runAction(submitBtn, async () => {
      snapSsh();
      const payload = {
        alias: (draft.alias || "").trim(),
        host: (draft.host || "").trim(),
        fallback_host: (draft.fallbackHost || "").trim(),
        username: (draft.username || "").trim(),
        port: Number(draft.port || 22),
        auth_type: authType,
        access: draft.access || "readonly",
        key_path: authType === "key" ? (draft.keyPath || "").trim() : "",
        proxy_command: (draft.proxyCmd || "").trim(),
        enabled: true,
      };
      if(authType === "password") payload.password = draft.password;
      else payload.passphrase = draft.passphrase;

      const res = await postApi("/api/remote", {action:"upsert", host:payload, connect_now:true});
      closeModal();
      await loadExtensions();
      renderRemote();
      const probe = res.item && res.item.probe;
      if(probe && probe.ok){
        showToast(`${res.item.alias}: ${t("remote_status_online")} (${probe.latency_ms}ms)`);
      } else if(probe){
        showToast(`${res.item.alias}: ${probe.error || t("remote_status_offline")}`, true);
      } else {
        showToast(t("saved"));
      }
    });
    foot.appendChild(cancelBtn);
    foot.appendChild(submitBtn);

    updatePreview();
    ["#sshMHost", "#sshMUser", "#sshMPort"].forEach(sel => {
      const inp = body.querySelector(sel);
      if(inp) inp.oninput = updatePreview;
    });
    body.querySelectorAll("#sshAuthSeg button").forEach(b => {
      b.onclick = () => { snapSsh(); authType = b.dataset.a; renderSshBody(); };
    });
    const eyePwd = body.querySelector("#btnEyePwd");
    if(eyePwd) eyePwd.onclick = () => { snapSsh(); showPwd = !showPwd; renderSshBody(); };
    const eyePp = body.querySelector("#btnEyePp");
    if(eyePp) eyePp.onclick = () => { snapSsh(); showPp = !showPp; renderSshBody(); };
    const pickKeyBtn = body.querySelector("#btnPickSshModalKey");
    if(pickKeyBtn) pickKeyBtn.onclick = () => pickPath("file", "ssh_modal_key");
    const advBtn = body.querySelector("#btnToggleSshAdv");
    if(advBtn) advBtn.onclick = () => { snapSsh(); advOpen = !advOpen; renderSshBody(); };
    const cfgBtn = body.querySelector("#btnSshCfgImport");
    if(cfgBtn) cfgBtn.onclick = () => runAction(cfgBtn, async () => {
      snapSsh();
      if(!cfgCandidates){
        const r = await postApi("/api/remote", {action:"ssh_config_list"});
        cfgCandidates = (r.item && r.item.candidates) || [];
      }
      cfgOpen = !cfgOpen;
      renderSshBody();
    });
    body.querySelectorAll("[data-sshcfg]").forEach(btn => {
      btn.onclick = () => {
        const picked = cfgCandidates[Number(btn.dataset.sshcfg)];
        if(!picked) return;
        draft.alias = isEdit ? draft.alias : (picked.alias || "");
        draft.host = picked.host || "";
        draft.username = picked.username || "";
        draft.port = String(picked.port || 22);
        draft.keyPath = picked.key_path || "";
        draft.proxyCmd = picked.proxy_command || "";
        authType = "key";
        cfgOpen = false;
        if(draft.proxyCmd) advOpen = true;
        renderSshBody();
      };
    });
  };
  openModal(isEdit ? t("remote_edit") : t("remote_add"), "", []);
  renderSshBody();
}

function renderRemote(){
  const panel = $("#mainPanel");
  const hosts = (STATE.extensions && STATE.extensions.remote_hosts) || [];
  const enabledCount = hosts.filter(h => h.enabled !== false).length;
  const onlineCount = hosts.filter(h => h.status === "online").length;

  const statusMeta = h => {
    if(STATE.sshChecking[h.alias]) return {cls:"checking", lbl:t("remote_status_checking"), badge:"warn"};
    if(h.enabled === false || h.status === "disabled") return {cls:"disabled", lbl:t("remote_status_disabled"), badge:""};
    if(h.status === "online") return {cls:"online", lbl:t("remote_status_online") + (h.latency_ms ? ` · ${h.latency_ms}ms` : ""), badge:"ok"};
    if(h.status === "offline") return {cls:"offline", lbl:t("remote_status_offline"), badge:"bad"};
    return {cls:"", lbl:t("remote_status_unknown"), badge:""};
  };

  const cardsHtml = hosts.map(h => {
    const sm = statusMeta(h);
    const authLabel = h.auth_type === "password" ? t("remote_auth_pwd") : t("remote_auth_key");
    return `<div class="host-card">` +
      `<div class="host-card-head">` +
      `<div class="host-card-title"><span class="lamp-dot ${sm.cls}"></span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(h.alias)}</span><span class="badge ${h.access==="readonly"?"ok":"warn"}">${esc(h.access==="readonly"?t("remote_ro"):t("remote_rw"))}</span></div>` +
      switchControl("", h.enabled !== false, `data-sen="${esc(h.alias)}"`) +
      `</div>` +
      `<div>` +
      `<div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap"><span class="mono" style="font-size:12.5px;font-weight:600">${esc(h.target)}:${h.port||22}</span><span class="pill-mini">${esc(authLabel)}</span><span class="badge ${sm.badge}">${esc(sm.lbl)}</span></div>` +
      (h.key_path_display ? `<div class="tag-bar-meta mono">${esc(h.key_path_display)}</div>` : "") +
      (h.summary ? `<div class="tag-bar-meta" style="color:${h.status==="offline"?"var(--bad)":"var(--ink-secondary)"}">${esc(h.summary)}</div>` : "") +
      `</div>` +
      `<div class="host-card-foot">` +
      `<div style="display:flex;gap:6px"><button type="button" class="btn sm" data-stest="${esc(h.alias)}">${esc(t("remote_test_now"))}</button><button type="button" class="btn sm" data-sedit="${esc(h.alias)}">${esc(t("mcps_edit"))}</button></div>` +
      `<button type="button" class="btn danger sm" data-sdel="${esc(h.alias)}">${esc(t("btn_delete"))}</button>` +
      `</div></div>`;
  }).join("");

  panel.innerHTML = secHeader("nav_remote") +
    `<div class="card card-pad" style="background:var(--accent-soft);border-color:transparent;margin-bottom:12px"><div class="row-sub" style="margin:0;color:var(--ink-primary)">${esc(t("remote_direct_tip"))}</div></div>` +
    `<div class="toolbar-bar">` +
    `<div class="toolbar-group"><span class="pill"><span class="lamp-dot ${onlineCount>0?"online":"disabled"}"></span><span>${esc(t("remote_online_stat"))}: ${onlineCount} / ${enabledCount}</span></span></div>` +
    `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">` +
    `<button type="button" class="btn sm" id="btnTestAllSsh" ${hosts.length?"":"disabled"}>${esc(t("remote_probe_all"))}</button>` +
    `<button type="button" class="btn primary sm" id="btnNewSsh">+ ${esc(t("remote_add"))}</button>` +
    `</div></div>` +
    (hosts.length ? `<div class="host-grid">${cardsHtml}</div>` : `<div class="card card-pad row-sub">${esc(t("remote_empty"))}</div>`);

  $("#btnNewSsh").onclick = () => openSshModal(null);
  $("#btnTestAllSsh").onclick = () => runAction($("#btnTestAllSsh"), async () => {
    hosts.forEach(h => { if(h.enabled !== false) STATE.sshChecking[h.alias] = true; });
    renderRemote();
    await postApi("/api/remote", {action:"test_all"});
    STATE.sshChecking = {};
    STATE.sshAutoProbedAt = Date.now();
    await loadExtensions();
    renderRemote();
  });
  panel.querySelectorAll("[data-sen]").forEach(el => {
    el.onchange = () => runAction(null, async () => {
      await postApi("/api/remote", {action:"toggle", alias:el.dataset.sen, enabled:el.checked});
      await loadExtensions();
      renderRemote();
    });
  });
  panel.querySelectorAll("[data-sedit]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const r = await postApi("/api/remote", {action:"get_edit", alias:b.dataset.sedit});
      openSshModal(r.item || null);
    });
  });
  panel.querySelectorAll("[data-stest]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      const alias = b.dataset.stest;
      STATE.sshChecking[alias] = true;
      renderRemote();
      const r = await postApi("/api/remote", {action:"test", alias});
      delete STATE.sshChecking[alias];
      await loadExtensions();
      renderRemote();
      const it = r.item || {};
      showToast(it.ok ? `${alias}: ${t("remote_status_online")} (${it.latency_ms||0}ms)` : `${alias}: ${it.error || t("remote_status_offline")}`, !it.ok);
    });
  });
  panel.querySelectorAll("[data-sdel]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      await postApi("/api/remote", {action:"delete", alias:b.dataset.sdel});
      await loadExtensions();
      renderRemote();
    });
  });

  if(hosts.some(h => h.enabled !== false && h.status === "unknown") && (Date.now() - STATE.sshAutoProbedAt > 60000)){
    STATE.sshAutoProbedAt = Date.now();
    hosts.forEach(h => { if(h.enabled !== false) STATE.sshChecking[h.alias] = true; });
    renderRemote();
    postApi("/api/remote", {action:"test_all"})
      .then(() => loadExtensions())
      .then(() => { STATE.sshChecking = {}; if(STATE.section === "remote") renderRemote(); })
      .catch(() => { STATE.sshChecking = {}; });
  }
}

function formatLogBytes(bytes){
  const n = Math.max(0, Number(bytes) || 0);
  if(n < 1024) return `${n} B`;
  if(n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function renderPreferences(){
  const panel = $("#mainPanel");
  const prefs = (STATE.data && STATE.data.preferences) || {};
  const rt = (STATE.data && STATE.data.runtime) || {};
  const lr = (STATE.data && STATE.data.log_retention) || prefs.log_retention || {enabled:false, mode:"gzip", max_age_days:30, max_files:1000, preview:{count:0, total_bytes:0}};
  const lrPrev = lr.preview || {count:0, total_bytes:0};
  const lrHint = lrPrev.count > 0
    ? t("pref_log_candidates_fmt").replace("{count}", String(lrPrev.count)).replace("{size}", formatLogBytes(lrPrev.total_bytes))
    : t("pref_log_no_candidates");
  panel.innerHTML = secHeader("nav_preferences") +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("pref_lang"))}</div><div class="seg"><button type="button" class="${STATE.lang==="zh-CN"?"on":""}" data-lang="zh-CN">简体中文</button><button type="button" class="${STATE.lang==="en-US"?"on":""}" data-lang="en-US">English</button></div></div>` +
    `<div class="card-pad"><div class="row-title" style="margin-bottom:10px">${esc(t("pref_theme"))}</div><div class="swatch-grid">${Object.entries(THEME_LIST).map(([id,info]) => `<button type="button" class="swatch ${STATE.theme===id?"on":""}" data-thm="${id}"><div class="swatch-bar" style="background:${info["bg-canvas"]};border-color:${info.accent}"></div><div style="font-size:12px;font-weight:650">${esc(STATE.lang==="en-US"?info.name_en:info.name_zh)}</div></button>`).join("")}</div></div></div>` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("pref_behavior"))}</div></div>` +
    [["auto_start_core","pref_autostart"],["close_to_tray","pref_tray"],["magnetic_dock","pref_magnetic"]].map(([k,lbl]) => `<div class="row"><span>${esc(t(lbl))}</span>${switchControl("", prefs[k]!==false, `data-pref="${k}"`)}</div>`).join("") +
    `</div>` +
    `<div class="card" id="logRetentionCard"><div class="row"><div><div class="row-title">${esc(t("pref_log_retention"))}</div><div class="row-sub">${esc(t("pref_log_retention_desc"))}</div></div></div>` +
    `<div class="row"><span>${esc(t("pref_log_retention_enabled"))}</span>${switchControl("chkLogRetEnabled", !!lr.enabled, "")}</div>` +
    `<div class="row"><span>${esc(t("pref_log_retention_mode"))}</span><select class="inp" id="selLogRetMode" style="width:210px">` +
      `<option value="gzip" ${lr.mode==="gzip"?"selected":""}>${esc(t("pref_log_mode_gzip"))}</option>` +
      `<option value="archive" ${lr.mode==="archive"?"selected":""}>${esc(t("pref_log_mode_archive"))}</option>` +
      `<option value="delete" ${lr.mode==="delete"?"selected":""}>${esc(t("pref_log_mode_delete"))}</option>` +
    `</select></div>` +
    `<div class="row"><span>${esc(t("pref_log_max_age"))}</span><input class="inp" id="inpLogRetDays" type="number" min="1" max="3650" value="${Number(lr.max_age_days)||30}" style="width:120px"></div>` +
    `<div class="row"><span>${esc(t("pref_log_max_files"))}</span><input class="inp" id="inpLogRetFiles" type="number" min="1" max="100000" value="${Number(lr.max_files)||1000}" style="width:120px"></div>` +
    `<div class="row"><span class="row-sub" id="logRetStatus">${esc(lrHint)}</span><div style="display:flex;gap:8px;flex-wrap:wrap"><button type="button" class="btn sm" id="btnLogRetPreview">${esc(t("pref_log_preview"))}</button><button type="button" class="btn sm" id="btnLogRetRun">${esc(t("pref_log_run"))}</button><button type="button" class="btn sm pri" id="btnLogRetSave">${esc(t("pref_log_save"))}</button></div></div></div>` +
    `<div class="card"><div class="row"><div class="row-title">${esc(t("pref_runtime"))}</div><button type="button" class="btn sm" id="btnDiag">${esc(t("pref_diag"))}</button></div>` +
    `<div class="row"><span class="row-sub">${esc(t("pref_platform"))} ${esc(rt.platform||"")}</span><span class="badge ok">OK</span></div>` +
    `<div class="row"><span class="row-sub">Python ${esc(rt.python_version||"")}</span><span class="badge ok">OK</span></div>` +
    `<div class="row"><span class="row-sub">cloudflared</span><span class="badge ${rt.cloudflared_available?"ok":"warn"}">${rt.cloudflared_available?"OK":"Missing"}</span></div>` +
    `<div class="row"><span class="row-sub">sandbox-exec</span><span class="badge ${rt.sandbox_available?"ok":""}">${rt.sandbox_available?"OK":esc(t("perm_sandbox_macos_only"))}</span></div>` +
    `<div class="row"><span class="row-sub mono">${esc(rt.data_root||"")}</span></div></div>`;

  const collectLogRet = () => ({
    enabled: !!($("#chkLogRetEnabled") && $("#chkLogRetEnabled").checked),
    mode: ($("#selLogRetMode") && $("#selLogRetMode").value) || "gzip",
    max_age_days: Math.max(1, parseInt(($("#inpLogRetDays") && $("#inpLogRetDays").value) || "30", 10) || 30),
    max_files: Math.max(1, parseInt(($("#inpLogRetFiles") && $("#inpLogRetFiles").value) || "1000", 10) || 1000),
  });

  panel.querySelectorAll("[data-lang]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      STATE.lang = b.dataset.lang;
      document.body.dataset.lang = STATE.lang;
      await postApi("/api/preferences", {language:STATE.lang});
      renderChrome(); renderPreferences();
    });
  });
  panel.querySelectorAll("[data-thm]").forEach(b => {
    b.onclick = () => runAction(b, async () => {
      STATE.theme = b.dataset.thm;
      document.body.dataset.theme = STATE.theme;
      syncNativeAppearance();
      await postApi("/api/preferences", {theme:STATE.theme});
      if(STATE.theme === "liquid-glass"){
        window.location.reload();
        return;
      }
      renderPreferences();
    });
  });
  panel.querySelectorAll("[data-pref]").forEach(el => { el.onchange = () => runAction(null, async () => { await postApi("/api/preferences", {[el.dataset.pref]: el.checked}); await refreshAll(); }); });
  $("#btnLogRetSave").onclick = () => runAction($("#btnLogRetSave"), async () => {
    await postApi("/api/preferences", {log_retention: collectLogRet()});
    await refreshAll();
  });
  $("#btnLogRetPreview").onclick = () => runAction($("#btnLogRetPreview"), async () => {
    const payload = collectLogRet();
    const res = await postApi("/api/logs/retention", {action:"preview", mode:payload.mode, max_age_days:payload.max_age_days, max_files:payload.max_files});
    const r = (res && res.result) || {count:0, total_bytes:0};
    const msg = r.count > 0
      ? t("pref_log_candidates_fmt").replace("{count}", String(r.count)).replace("{size}", formatLogBytes(r.total_bytes))
      : t("pref_log_no_candidates");
    const statusEl = $("#logRetStatus");
    if(statusEl) statusEl.textContent = msg;
  });
  $("#btnLogRetRun").onclick = () => runAction($("#btnLogRetRun"), async () => {
    const payload = collectLogRet();
    const res = await postApi("/api/logs/retention", {action:"run", mode:payload.mode, max_age_days:payload.max_age_days, max_files:payload.max_files});
    const r = (res && res.result) || {count:0};
    const statusEl = $("#logRetStatus");
    if(statusEl) statusEl.textContent = t("pref_log_run_done").replace("{count}", String(r.count || 0));
    await refreshAll();
  });
  $("#btnDiag").onclick = () => runAction($("#btnDiag"), async () => {
    const diag = await api("/api/diagnostics");
    copyText(JSON.stringify(diag, null, 2));
  });
}

const CHAT_PALETTE = [
  "linear-gradient(135deg,#6366F1,#4338CA)",
  "linear-gradient(135deg,#0EA5E9,#0369A1)",
  "linear-gradient(135deg,#10B981,#047857)",
  "linear-gradient(135deg,#F59E0B,#B45309)",
  "linear-gradient(135deg,#EC4899,#BE185D)",
  "linear-gradient(135deg,#8B5CF6,#6D28D9)",
  "linear-gradient(135deg,#14B8A6,#0F766E)",
  "linear-gradient(135deg,#64748B,#334155)",
];

const CHAT_AGENT_THEMES = [
  {bg:"linear-gradient(135deg,#3B82F6,#1D4ED8)", accent:"#2563EB", bubbleBg:"rgba(239,246,255,0.92)", bubbleBorder:"rgba(147,197,253,0.72)"}, // 群青蓝
  {bg:"linear-gradient(135deg,#10B981,#047857)", accent:"#059669", bubbleBg:"rgba(236,253,245,0.92)", bubbleBorder:"rgba(110,231,183,0.72)"}, // 祖母绿
  {bg:"linear-gradient(135deg,#F59E0B,#B45309)", accent:"#D97706", bubbleBg:"rgba(255,251,235,0.94)", bubbleBorder:"rgba(252,211,77,0.75)"},  // 琥珀橙
  {bg:"linear-gradient(135deg,#8B5CF6,#6D28D9)", accent:"#7C3AED", bubbleBg:"rgba(245,243,255,0.92)", bubbleBorder:"rgba(196,181,253,0.75)"}, // 鸢尾紫
  {bg:"linear-gradient(135deg,#EC4899,#BE185D)", accent:"#DB2777", bubbleBg:"rgba(253,242,248,0.92)", bubbleBorder:"rgba(249,168,212,0.75)"}, // 玫瑰粉
  {bg:"linear-gradient(135deg,#06B6D4,#0369A1)", accent:"#0284C7", bubbleBg:"rgba(236,254,255,0.92)", bubbleBorder:"rgba(103,232,249,0.72)"}, // 天青蓝
  {bg:"linear-gradient(135deg,#D946EF,#86198F)", accent:"#C026D3", bubbleBg:"rgba(253,244,255,0.92)", bubbleBorder:"rgba(232,121,249,0.65)"}, // 梅紫
  {bg:"linear-gradient(135deg,#14B8A6,#0F766E)", accent:"#0D9488", bubbleBg:"rgba(240,253,250,0.92)", bubbleBorder:"rgba(94,234,212,0.72)"},  // 青碧
];

function agentBrandStyle(sender, client, isUser){
  if(isUser) return {bg:"linear-gradient(135deg,#334155,#0F172A)", accent:"#334155", bubbleBg:"rgba(235,244,255,0.94)", bubbleBorder:"rgba(147,197,253,0.68)", icon:'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M5 20a7 7 0 0 1 14 0"/></svg>'};
  const name = String(sender || "").trim().toLowerCase();
  const key = `${name} ${String(client || "").toLowerCase()}`;
  // 优先按完整名称后缀精确错开色盘，保证 Gemini-A/B/C/D 和 Gemini-1/2/3/4 绝不撞色
  if(/(^|[-_\s])a$/.test(name)) return {...CHAT_AGENT_THEMES[0], icon:""};
  if(/(^|[-_\s])b$/.test(name)) return {...CHAT_AGENT_THEMES[1], icon:""};
  if(/(^|[-_\s])c$/.test(name)) return {...CHAT_AGENT_THEMES[3], icon:""};
  if(/(^|[-_\s])d$/.test(name)) return {...CHAT_AGENT_THEMES[2], icon:""};
  const numMatch = name.match(/[-_\s](\d+)$/);
  if(numMatch){
    const idx = Math.max(0, parseInt(numMatch[1], 10) - 1) % CHAT_AGENT_THEMES.length;
    return {...CHAT_AGENT_THEMES[idx], icon:""};
  }
  if(name.includes("antigravity") || name.includes("反重力")) return {...CHAT_AGENT_THEMES[4], icon:""};
  if(key.includes("claude") || key.includes("anthropic")) return {...CHAT_AGENT_THEMES[2], icon:""};
  if(key.includes("chatgpt") || key.includes("openai") || /\bgpt\b/.test(key)) return {...CHAT_AGENT_THEMES[1], icon:""};
  if(key.includes("muse")) return {...CHAT_AGENT_THEMES[6], icon:""};
  if(key.includes("gemini") || key.includes("google")) return {...CHAT_AGENT_THEMES[5], icon:""};
  let h = 0;
  const txt = name || "agent";
  for(let i = 0; i < txt.length; i++){ h = (h * 31 + txt.charCodeAt(i)) >>> 0; }
  return {...CHAT_AGENT_THEMES[h % CHAT_AGENT_THEMES.length], icon:""};
}

function makeAgentInitial(sender, avatarText){
  const custom = String(avatarText || "").trim();
  if(custom) return Array.from(custom).slice(0, 2).join("");
  const clean = String(sender || "A").trim();
  if(/[\u4e00-\u9fff]/.test(clean)) return Array.from(clean)[0] || "我";
  const parts = clean.split(/[\s_-]+/).filter(Boolean);
  if(parts.length >= 2) return `${parts[0][0]||""}${parts[1][0]||""}`.toUpperCase();
  if(clean.toLowerCase() === "antigravity") return "AG";
  return (Array.from(clean)[0] || "A").toUpperCase();
}

function renderAgentAvatar(sender, client, avatarText, isUser, isWaiting, small){
  const brand = agentBrandStyle(sender, client, isUser);
  let inner = "";
  if(brand.icon){
    inner = brand.icon;
  } else {
    inner = esc(makeAgentInitial(sender, avatarText));
  }
  const waitDot = isWaiting ? '<span class="chat-wait-dot"></span>' : "";
  return `<span class="chat-avatar ${small?"sm":""}" style="background:${brand.bg}" title="${esc(sender||"")}">${inner}${waitDot}</span>`;
}

function formatChatBody(raw){
  const source = String(raw || "");
  const segments = source.split(/(```[\s\S]*?```)/g);
  return segments.map(seg => {
    if(seg.startsWith("```") && seg.endsWith("```") && seg.length >= 6){
      const inner = seg.slice(3, -3);
      const langMatch = inner.match(/^([a-zA-Z0-9_+-]+)\n/);
      const lang = langMatch ? langMatch[1] : "code";
      const body = (langMatch ? inner.slice(langMatch[0].length) : inner).replace(/^\n+|\n+$/g, "");
      const copyLbl = STATE.lang === "en-US" ? "Copy" : "复制";
      return `<div class="chat-code-wrap"><div class="chat-code-head"><span>${esc(lang)}</span><button type="button" class="chat-code-copy">${esc(copyLbl)}</button></div><pre class="chat-code-block">${esc(body)}</pre></div>`;
    }
    let safe = esc(seg);
    safe = safe.replace(/`([^`\n]{1,120})`/g, '<code class="chat-inline-code">$1</code>');
    safe = safe.replace(/\*\*([^*\n]{1,200})\*\*/g, '<strong>$1</strong>');
    return safe.replace(/\n/g, "<br>");
  }).join("");
}

function buildChatInvitePrompt(room, data){
  const r = room || "general";
  const taken = [];
  const seen = new Set();
  (((data && data.participants) || []).concat((data && data.messages) || [])).forEach(item => {
    if(item && !item.is_user && item.sender){
      const clean = String(item.sender).trim();
      const key = clean.toLowerCase();
      if(clean && !seen.has(key)){ seen.add(key); taken.push(clean); }
    }
  });
  if(STATE.lang === "en-US"){
    const avoid = taken.length ? ` Existing members in this room: ${taken.join(", ")} — pick a different name.` : "";
    return `Please join the GeminiMate multi-agent chatroom "${r}" using extension_hub -> tool:agent_chat (or ext_tool_agent_chat if pinned).\nChoose a distinctive sender based on your real model identity and derive a stable lowercase hyphenated agent_id. Keep the same identity after reconnecting.${avoid}\nOn first joining, introduce yourself with action="send", room="${r}", sender, agent_id and wait_seconds=0. On every notification or reconnect, use action="board", board_op="inbox", then board_op="get" to check your assignment, acceptance criteria, dependencies and review_note. Claim open work with board_op="claim". Resume returned work without claiming again. Use board_op="submit" with a fresh deliverable and artifacts. Include the latest expected_version on every update and refresh on conflict. The local lead handles review. Stop after submission or if there is no actionable work. Do not poll.`;
  }
  const avoid = taken.length ? `当前房间已有成员：${taken.join("、")}，请避免重名。` : "";
  return `请使用 GeminiMate 的 extension_hub 调用 tool:agent_chat（已置顶时可直接调 ext_tool_agent_chat）加入房间「${r}」。\n请根据真实模型身份自拟独特 sender，并派生小写连字符形式的稳定 agent_id；重连时沿用同一身份。${avoid}\n初次加入时用 action="send"、room="${r}"、sender、agent_id、wait_seconds=0 报到。收到通知或重连后先查 action="board"、board_op="inbox"，再用 board_op="get" 核对自己的工单、验收标准 acceptance、前置任务和退回意见 review_note。待接单时用 board_op="claim"，退回的任务直接续做。用 board_op="submit" 提交本次成果 deliverable 和附件 artifacts。每次更新带上最新 expected_version，冲突时重新核对。由本地负责人验收。没有可做的任务或已交付时结束本轮，不循环等待。`;
}

function buildChatResumePrompt(room, task){
  const owner = String(task.owner || "").trim();
  const stableId = String(task.owner_agent_id || "").trim();
  return STATE.lang === "en-US"
    ? `Resume GeminiMate task ${task.id} in room "${room}". Continue with sender="${owner}"${stableId ? ` and agent_id="${stableId}"` : " and your existing stable agent_id"}. First call action="board", board_op="inbox", then board_op="get" and verify the latest expected_version, owner, acceptance criteria, and existing deliverable. Only work on this unfinished assignment. Claim it if still open; otherwise continue from the recorded progress. Submit deliverable and artifacts with the current expected_version. Follow review_note for revisions. Stop if blocked, awaiting review, already done, or no longer assigned to you. Leave review to the local lead and stop after submitting.`
    : `请在 GeminiMate 群聊房间「${room}」续接工单 ${task.id}，沿用 sender「${owner}」${stableId ? ` 和 agent_id「${stableId}」` : ' 及原有稳定 agent_id'}。先调用 action="board"、board_op="inbox"，再调用 board_op="get" 核对最新 expected_version、负责人、验收标准和已有交付。只继续这张未完成工单：仍待接单时先 claim，已接单则从记录的进度继续。提交时用当前 expected_version 附上 deliverable 和 artifacts。退回后按 review_note 修改。遇到阻塞、待验收、已完成或负责人变化时停止。交付后结束本轮，由本地负责人验收。`;
}

function chatTaskStatus(status){
  const labels = {open:t("chat_task_open"), in_progress:t("chat_task_progress"), review:t("chat_task_review"), done:t("chat_task_done"), blocked:t("chat_task_blocked")};
  return labels[status] || String(status || "");
}

function buildChatBoardHtml(data){
  const board = (data && data.board) || {pinned_note:"", tasks:[]};
  const tasks = Array.isArray(board.tasks) ? board.tasks : [];
  const reviewCount = tasks.filter(task => task.status === "review").length;
  const open = STATE.chatBoardExpanded || (!STATE.chatBoardCollapsed && (tasks.length > 0 || String(board.pinned_note || "").trim()));
  return `<section class="chat-board" id="chatBoardWrap">` +
    `<details id="chatBoardDetails" ${open?"open":""}>` +
    `<summary><span>${esc(t("chat_board"))} · ${esc(tasks.length)}</span><span class="chat-board-summary-meta">${reviewCount ? esc(t("chat_board_review_count").replace("{count}", String(reviewCount))) : esc(t("chat_board_toggle"))}</span></summary>` +
    `<div class="chat-board-content">` +
    (board.pinned_note ? `<div class="chat-board-note">${esc(board.pinned_note)}</div>` : "") +
    `<div class="chat-board-actions"><span>${esc(t("chat_board_hint"))}</span><button type="button" class="btn sm primary" id="btnChatAssignTask">${esc(t("chat_task_assign"))}</button></div>` +
    (tasks.length ? `<div class="chat-board-list">${tasks.map(task => {
      const tid = esc(task.id || "");
      const status = esc(chatTaskStatus(task.status));
      const owner = String(task.owner || "").trim() || t("chat_task_public");
      const reviewer = String(task.reviewer || "").trim() || t("chat_task_host");
      return `<article class="chat-board-task"><div class="chat-board-task-head"><strong>#${tid} · ${esc(task.title || task.id || "")}</strong><span class="chat-board-status">${status}</span></div>` +
        `<div class="chat-board-meta">${esc(t("chat_task_owner"))}: ${esc(owner)} · ${esc(t("chat_task_reviewer"))}: ${esc(reviewer)} · v${esc(task.version || 1)}</div>` +
        (task.acceptance ? `<div class="chat-board-copy"><b>${esc(t("chat_task_acceptance"))}</b> ${esc(task.acceptance)}</div>` : "") +
        (task.review_note ? `<div class="chat-board-copy"><b>${esc(t("chat_task_review_note"))}</b> ${esc(task.review_note)}</div>` : "") +
        `<div class="chat-board-task-actions"><button type="button" class="btn sm" data-chat-task-view="${tid}">${esc(t("chat_task_delivery"))}</button>` +
        (task.status === "review" ? `<button type="button" class="btn sm primary" data-chat-task-accept="${tid}">${esc(t("chat_task_accept"))}</button><button type="button" class="btn sm" data-chat-task-reject="${tid}">${esc(t("chat_task_reject"))}</button>` : "") +
        (task.owner && ["open", "in_progress"].includes(task.status) ? `<button type="button" class="btn sm" data-chat-task-resume="${tid}">${esc(t("chat_task_resume"))}</button>` : "") +
        `</div></article>`;
    }).join("")}</div>` : `<div class="chat-board-empty">${esc(t("chat_board_empty"))}</div>`) +
    `</div></details></section>`;
}

function updateChatBoard(data){
  const old = $("#chatBoardWrap");
  if(old) old.outerHTML = buildChatBoardHtml(data);
  bindChatBoardActions();
}

function currentChatContext(room, generation){
  return STATE.section === "chat" && STATE.chatRoom === room && STATE.chatRoomGeneration === generation;
}

function chatBoardHost(){
  const name = ($("#chatSenderInp")?.value || STATE.chatSender || "").trim();
  return !name || name === t("chat_me_name") ? "Host" : name;
}

async function postChatBoard(room, generation, payload){
  if(STATE.chatSwitchPending || !currentChatContext(room, generation)) throw new Error(t("chat_room_changed"));
  const result = await postApi("/api/chat", {action:"board_update", room, sender:chatBoardHost(), announce:true, ...payload});
  if(result.ok === false){
    if(currentChatContext(room, generation)) refreshChatIncremental(false);
    throw new Error(result.error || t("chat_task_conflict"));
  }
  if(!currentChatContext(room, generation)) return false;
  STATE.chatData = result;
  updateChatBoard(result);
  refreshChatIncremental(false);
  return true;
}

function bindChatBoardActions(){
  const box = $("#chatBoardWrap");
  if(!box) return;
  const room = STATE.chatRoom;
  const generation = STATE.chatRoomGeneration;
  box.querySelector("#chatBoardDetails")?.addEventListener("toggle", e => {
    if(!currentChatContext(room, generation)) return;
    STATE.chatBoardCollapsed = !e.target.open;
    STATE.chatBoardExpanded = !!e.target.open;
  });
  const openAssign = () => {
    const roomAtOpen = STATE.chatRoom;
    const generationAtOpen = STATE.chatRoomGeneration;
    const host = chatBoardHost();
    const suggested = "T" + Date.now().toString(36).toUpperCase();
    openModal(t("chat_task_assign"), `<div class="chat-task-form">` +
      `<label>${esc(t("chat_task_id"))}<input class="input mono" id="chatTaskId" maxlength="32" value="${esc(suggested)}"></label>` +
      `<label>${esc(t("chat_task_title"))}<input class="input" id="chatTaskTitle" maxlength="120"></label>` +
      `<label>${esc(t("chat_task_acceptance"))}<textarea class="input" id="chatTaskAcceptance" maxlength="800" rows="3"></textarea></label>` +
      `<label>${esc(t("chat_task_owner"))}<input class="input" id="chatTaskOwner" maxlength="40" placeholder="${esc(t("chat_task_public_ph"))}"></label>` +
      `<label>${esc(t("chat_task_reviewer"))}<input class="input" id="chatTaskReviewer" maxlength="40" value="${esc(host)}"></label>` +
      `<p class="row-sub">${esc(t("chat_task_public_hint"))}</p></div>`, [
      {label:t("btn_cancel"), cls:"btn", onClick:closeModal},
      {label:t("chat_task_assign"), cls:"btn primary", onClick:async () => {
        if(!currentChatContext(roomAtOpen, generationAtOpen)) throw new Error(t("chat_room_changed"));
        const id = ($("#chatTaskId")?.value || "").trim();
        const title = ($("#chatTaskTitle")?.value || "").trim();
        const acceptance = ($("#chatTaskAcceptance")?.value || "").trim();
        if(!id || !title || !acceptance) throw new Error(t("chat_task_required"));
        const ok = await postChatBoard(roomAtOpen, generationAtOpen, {board_op:"assign", expected_version:0, task_id:id, task_title:title, task_owner:($("#chatTaskOwner")?.value || "").trim(), reviewer:($("#chatTaskReviewer")?.value || "").trim() || host, acceptance, task_status:"open"});
        if(!ok) throw new Error(t("chat_room_changed"));
        closeModal(); showToast(t("chat_task_assigned"));
      }},
    ]);
  };
  box.querySelector("#btnChatAssignTask")?.addEventListener("click", openAssign);
  box.querySelectorAll("[data-chat-task-view]").forEach(btn => btn.onclick = () => {
    const task = (STATE.chatData?.board?.tasks || []).find(item => item.id === btn.dataset.chatTaskView);
    if(!task || !currentChatContext(room, generation)) return;
    openModal(`${t("chat_task_delivery")} · #${esc(task.id)}`, `<div class="chat-task-delivery">` +
      `<p><b>${esc(task.title || "")}</b></p><p><b>${esc(t("chat_task_acceptance"))}</b><br>${esc(task.acceptance || t("chat_task_none"))}</p>` +
      `<p><b>${esc(t("chat_task_deliverable"))}</b><br>${esc(task.deliverable || t("chat_task_none"))}</p>` +
      `<p><b>${esc(t("chat_task_artifacts"))}</b><br>${(task.artifacts || []).length ? task.artifacts.map(esc).join("<br>") : esc(t("chat_task_none"))}</p>` +
      `${task.review_note ? `<p><b>${esc(t("chat_task_review_note"))}</b><br>${esc(task.review_note)}</p>` : ""}</div>`, [{label:t("btn_close"), cls:"btn", onClick:closeModal}]);
  });
  box.querySelectorAll("[data-chat-task-resume]").forEach(btn => btn.onclick = () => {
    const task = (STATE.chatData?.board?.tasks || []).find(item => item.id === btn.dataset.chatTaskResume);
    if(!task || !task.owner || !currentChatContext(room, generation)) return;
    copyText(buildChatResumePrompt(room, task));
  });
  box.querySelectorAll("[data-chat-task-accept], [data-chat-task-reject]").forEach(btn => btn.onclick = () => {
    const reject = btn.hasAttribute("data-chat-task-reject");
    const taskId = btn.dataset.chatTaskAccept || btn.dataset.chatTaskReject;
    const task = (STATE.chatData?.board?.tasks || []).find(item => item.id === taskId);
    if(!task || !currentChatContext(room, generation)) return;
    const review = async (reason) => {
      const ok = await postChatBoard(room, generation, {board_op:reject?"reject":"accept", task_id:task.id, expected_version:Number(task.version || 1), review_note:reason});
      if(!ok) throw new Error(t("chat_room_changed"));
      closeModal(); showToast(reject?t("chat_task_rejected"):t("chat_task_accepted"));
    };
    if(!reject){ openModal(t("chat_task_accept"), `<p>${esc(task.title || task.id)}</p>`, [{label:t("btn_cancel"),cls:"btn",onClick:closeModal},{label:t("chat_task_accept"),cls:"btn primary",onClick:()=>review("")}]); return; }
    openModal(t("chat_task_reject"), `<p>${esc(task.title || task.id)}</p><label class="chat-task-form">${esc(t("chat_task_reason"))}<textarea class="input" id="chatTaskReason" maxlength="600" rows="3"></textarea></label>`, [{label:t("btn_cancel"),cls:"btn",onClick:closeModal},{label:t("chat_task_reject"),cls:"btn danger",onClick:()=>{const reason = ($("#chatTaskReason")?.value || "").trim(); if(!reason) throw new Error(t("chat_task_reason_required")); return review(reason);}}]);
  });
}

function buildChatMembers(data){
  const byName = new Map();
  const participants = (data && data.participants) || [];
  const msgs = (data && data.messages) || [];
  participants.forEach(p => {
    const name = String(p.sender || "Agent").trim() || "Agent";
    const cur = byName.get(name);
    if(!cur){
      byName.set(name, {
        sender: name, client: p.client || "", avatar: p.avatar || "", role: p.role || "",
        is_user: !!p.is_user, waiting: !!p.waiting, count: 0, last_seen: Number(p.last_seen || 0),
      });
    } else {
      if(p.waiting) cur.waiting = true;
      if(p.client && !cur.client) cur.client = p.client;
      if(p.avatar && !cur.avatar) cur.avatar = p.avatar;
      if(p.role && !cur.role) cur.role = p.role;
      cur.last_seen = Math.max(cur.last_seen, Number(p.last_seen || 0));
    }
  });
  msgs.forEach(m => {
    const name = String(m.sender || "Agent").trim() || "Agent";
    const cur = byName.get(name);
    if(!cur){
      byName.set(name, {
        sender: name, client: m.client || "", avatar: m.avatar || "", role: m.role || "",
        is_user: !!m.is_user, waiting: false, count: 1, last_seen: Number(m.created_at || 0),
      });
    } else {
      cur.count += 1;
      if(m.client && !cur.client) cur.client = m.client;
      if(m.avatar && !cur.avatar) cur.avatar = m.avatar;
      if(m.role && !cur.role) cur.role = m.role;
      cur.last_seen = Math.max(cur.last_seen, Number(m.created_at || 0));
    }
  });
  return Array.from(byName.values()).sort((a, b) => {
    if(a.waiting !== b.waiting) return a.waiting ? -1 : 1;
    return b.last_seen - a.last_seen;
  });
}

function buildChatPresenceHtml(data){
  const members = buildChatMembers(data).filter(m => m.waiting || m.count > 0);
  if(!members.length){
    return `<span class="chat-presence-idle">${esc(t("chat_no_agents"))}</span>`;
  }
  return members.map(p => {
    const waitBadge = p.waiting ? `<span>· ${esc(t("chat_waiting_badge"))}</span>` : "";
    const clientTip = p.client && p.client !== p.sender ? ` (${p.client})` : "";
    return `<span class="chat-pchip ${p.waiting?"is-wait":""}" title="${esc((p.sender||"") + clientTip)}">` +
      `${renderAgentAvatar(p.sender, p.client, p.avatar, p.is_user, p.waiting, true)}` +
      `<span>${esc(p.sender)}</span>${waitBadge}</span>`;
  }).join("");
}

function buildChatRosterHtml(data){
  const members = buildChatMembers(data);
  const online = members.filter(m => m.waiting);
  const offline = members.filter(m => !m.waiting);
  const isEn = STATE.lang === "en-US";
  const renderItem = m => {
    const active = STATE.chatFilterSender === m.sender ? "is-active" : "";
    const statusTxt = m.waiting ? (isEn ? "On duty" : "值班在线") : (isEn ? "Offline" : "暂未值班");
    return `<button type="button" class="chat-roster-item ${active}" data-filter-sender="${esc(m.sender)}">` +
      `${renderAgentAvatar(m.sender, m.client, m.avatar, m.is_user, m.waiting, true)}` +
      `<span class="chat-roster-info">` +
        `<span class="chat-roster-name">${esc(m.sender)}</span>` +
        `<span class="chat-roster-sub"><span class="chat-roster-dot ${m.waiting?"online":""}"></span><span>${esc(statusTxt)}</span></span>` +
      `</span>` +
      `<span class="chat-roster-cnt">${esc(m.count)}</span>` +
    `</button>`;
  };
  let html = `<div class="chat-roster-group">` +
    `<div class="chat-roster-title"><span>${esc(isEn ? "Online" : "在线值班")}</span><span>${esc(online.length)}</span></div>` +
    (online.length ? online.map(renderItem).join("") : `<div style="padding:4px 8px;font-size:12px;color:var(--ink-muted)">${esc(t("chat_no_agents"))}</div>`) +
  `</div>`;
  if(offline.length){
    html += `<div class="chat-roster-group">` +
      `<div class="chat-roster-title"><span>${esc(isEn ? "Members" : "房间成员")}</span><span>${esc(offline.length)}</span></div>` +
      offline.map(renderItem).join("") +
    `</div>`;
  }
  return html;
}

function buildChatMessagesHtml(data){
  const allMsgs = (data && data.messages) || [];
  const filterSender = STATE.chatFilterSender || "";
  const msgs = filterSender ? allMsgs.filter(m => String(m.sender || "") === filterSender) : allMsgs;
  const participants = (data && data.participants) || [];
  if(!allMsgs.length){
    return `<div class="chat-empty">` +
      `<div class="chat-empty-title">${esc(t("chat_empty_title"))}</div>` +
      `<div class="chat-empty-step">${esc(t("chat_empty_step1"))}</div>` +
      `<div class="chat-empty-step">${esc(t("chat_empty_step2"))}</div>` +
      `<div class="chat-empty-step">${esc(t("chat_empty_step3"))}</div>` +
      `</div>`;
  }
  const waitMap = new Set();
  participants.forEach(p => {
    if(p.waiting){
      waitMap.add(`${p.sender||""}#${p.session_tag||""}`);
      waitMap.add(String(p.sender||""));
    }
  });
  const bySeq = new Map();
  allMsgs.forEach(m => bySeq.set(m.seq, m));

  return msgs.map(m => {
    const isMe = !!m.is_user;
    const brand = agentBrandStyle(m.sender, m.client, isMe);
    const isWait = !isMe && (waitMap.has(`${m.sender||""}#${m.session_tag||""}`) || (!m.session_tag && waitMap.has(String(m.sender||""))));
    const roleTag = (m.role && !isMe) ? `<span class="chat-role-tag">${esc(m.role)}</span>` : "";
    const showVia = !isMe && m.client && m.client.toLowerCase() !== String(m.sender||"").toLowerCase();
    const viaTag = showVia ? `<span class="chat-via-tag">${esc(t("chat_via"))} ${esc(m.client)}${m.session_tag ? " · #" + esc(m.session_tag) : ""}</span>` : "";
    let quoteHtml = "";
    if(m.reply_to && bySeq.has(m.reply_to)){
      const target = bySeq.get(m.reply_to);
      const qFlat = String(target.text || "").replace(/\s+/g, " ").trim();
      const qShort = qFlat.length > 64 ? qFlat.slice(0, 63) + "…" : qFlat;
      quoteHtml = `<div class="chat-quote"><strong>#${esc(target.seq)} ${esc(target.sender)}</strong>：${esc(qShort)}</div>`;
    } else if(m.reply_to){
      quoteHtml = `<div class="chat-quote">${esc(t("chat_replying_to"))} #${esc(m.reply_to)}</div>`;
    }
    const nameStyle = isMe ? "" : ` style="color:${brand.accent}"`;
    const bubbleStyle = isMe ? "" : ` style="--sender-accent:${brand.accent};--sender-bubble-bg:${brand.bubbleBg};--sender-bubble-border:${brand.bubbleBorder}"`;
    return `<div class="chat-msg ${isMe?"is-me":"is-agent"}" data-seq="${esc(m.seq)}">` +
      `${renderAgentAvatar(m.sender, m.client, m.avatar, isMe, isWait, false)}` +
      `<div class="chat-msg-col">` +
      `<div class="chat-meta">` +
      `<span class="chat-sender-name"${nameStyle}>${esc(m.sender)}</span>${roleTag}${viaTag}` +
      `<span>${esc(m.time_str || "")}</span><span class="mono">#${esc(m.seq)}</span>` +
      `<button type="button" class="chat-reply-action" data-reply-seq="${esc(m.seq)}" data-reply-sender="${esc(m.sender)}">${esc(t("chat_reply_btn"))}</button>` +
      `</div>` +
      `<div class="chat-bubble"${bubbleStyle}>${quoteHtml}${formatChatBody(m.text)}</div>` +
      `</div></div>`;
  }).join("");
}

function bindChatStreamReplies(){
  const box = $("#chatStreamBox");
  if(!box) return;
  box.querySelectorAll("[data-reply-seq]").forEach(btn => {
    btn.onclick = () => {
      STATE.chatReplyTo = {seq: Number(btn.dataset.replySeq), sender: btn.dataset.replySender || ""};
      updateChatReplyBar();
      const inp = $("#chatMsgInput");
      if(inp) inp.focus();
    };
  });
  box.querySelectorAll(".chat-code-copy").forEach(btn => {
    btn.onclick = () => {
      const pre = btn.closest(".chat-code-wrap")?.querySelector(".chat-code-block");
      if(pre){
        copyText(pre.textContent || "");
        showToast(STATE.lang === "en-US" ? "Code copied" : "代码已复制");
      }
    };
  });
}

function updateChatReplyBar(){
  const bar = $("#chatReplyBar");
  const txt = $("#chatReplyText");
  if(!bar || !txt) return;
  if(STATE.chatReplyTo && STATE.chatReplyTo.seq){
    txt.textContent = `${t("chat_replying_to")} #${STATE.chatReplyTo.seq} ${STATE.chatReplyTo.sender}`;
    bar.classList.add("open");
  } else {
    bar.classList.remove("open");
    txt.textContent = "";
  }
}

function updateChatRoomOptions(data){
  const sel = $("#chatRoomSel");
  if(!sel) return;
  const rooms = (data && data.rooms) || [{room: STATE.chatRoom, count: 0, waiting_count: 0}];
  const cur = (data && data.room) || STATE.chatRoom;
  sel.innerHTML = rooms.map(r => {
    const w = r.waiting_count > 0 ? ` · ●${r.waiting_count}` : "";
    return `<option value="${esc(r.room)}" ${r.room===cur?"selected":""}>#${esc(r.room)} (${esc(r.count||0)})${esc(w)}</option>`;
  }).join("");
}

function bindChatRosterClicks(){
  const roster = $("#chatRosterPanel");
  if(!roster) return;
  roster.querySelectorAll("[data-filter-sender]").forEach(btn => {
    btn.onclick = () => {
      const target = btn.dataset.filterSender || "";
      STATE.chatFilterSender = (STATE.chatFilterSender === target) ? "" : target;
      updateChatFilterBar();
      const rEl = $("#chatRosterPanel");
      if(rEl) rEl.innerHTML = buildChatRosterHtml(STATE.chatData);
      bindChatRosterClicks();
      const stream = $("#chatStreamBox");
      if(stream){
        stream.innerHTML = buildChatMessagesHtml(STATE.chatData);
        bindChatStreamReplies();
        stream.scrollTop = stream.scrollHeight;
      }
    };
  });
}

function updateChatFilterBar(){
  const bar = $("#chatFilterBar");
  const txt = $("#chatFilterText");
  if(!bar || !txt) return;
  if(STATE.chatFilterSender){
    txt.textContent = (STATE.lang === "en-US" ? "Filtering messages by: " : "当前仅看成员发言：") + STATE.chatFilterSender;
    bar.classList.add("open");
  } else {
    bar.classList.remove("open");
    txt.textContent = "";
  }
}

function refreshChatIncremental(forceScroll){
  if(STATE.section !== "chat" || STATE.chatSwitchPending) return Promise.resolve();
  const room = STATE.chatRoom;
  const generation = STATE.chatRoomGeneration;
  const sequence = ++STATE.chatRequestSequence;
  return api("/api/chat?room=" + encodeURIComponent(room) + "&limit=120").then(data => {
    if(sequence !== STATE.chatRequestSequence || !currentChatContext(room, generation)) return;
    STATE.chatData = data;
    const stream = $("#chatStreamBox");
    if(!stream){ renderChat(); return; }
    const nearBottom = forceScroll || (stream.scrollHeight - stream.scrollTop - stream.clientHeight < 90);
    updateChatRoomOptions(data);
    const pBar = $("#chatPresenceBar");
    if(pBar) pBar.innerHTML = buildChatPresenceHtml(data);
    const rPanel = $("#chatRosterPanel");
    if(rPanel){
      rPanel.innerHTML = buildChatRosterHtml(data);
      bindChatRosterClicks();
    }
    const pinBtn = $("#btnPinChatTool");
    if(pinBtn){
      pinBtn.classList.toggle("primary", !!data.pinned);
      pinBtn.textContent = data.pinned ? t("chat_pinned_ok") : t("chat_pin_tool");
      pinBtn.dataset.pinned = data.pinned ? "1" : "0";
    }
    const cntEl = $("#chatMsgCount");
    if(cntEl) cntEl.textContent = `${data.total_count || 0} ${t("chat_msg_count")}`;
    updateChatBoard(data);
    updateChatFilterBar();
    stream.innerHTML = buildChatMessagesHtml(data);
    bindChatStreamReplies();
    if(nearBottom) stream.scrollTop = stream.scrollHeight;
  }).catch(() => {});
}

function renderChat(){
  STATE.chatSwitchPending = false;
  STATE.chatRoomGeneration++;
  const panel = $("#mainPanel");
  const data = STATE.chatData || {room: STATE.chatRoom, messages:[], participants:[], rooms:[{room:STATE.chatRoom, count:0, waiting_count:0}], total_count:0, pinned:false};
  const myName = STATE.chatSender || t("chat_me_name");
  panel.innerHTML = secHeader("nav_chat", "chat_help") +
    `<div class="chat-shell">` +
      `<div class="chat-head">` +
        `<div class="chat-head-left">` +
          `<select class="chat-room-sel" id="chatRoomSel" aria-label="${esc(t("chat_room_label"))}"></select>` +
          `<button type="button" class="btn sm" id="btnNewChatRoom">+ ${esc(t("chat_new_room"))}</button>` +
          `<span class="chat-count-pill" id="chatMsgCount">${esc(data.total_count||0)} ${esc(t("chat_msg_count"))}</span>` +
        `</div>` +
        `<div class="chat-head-right">` +
          `<button type="button" class="btn sm primary" id="btnCopyChatPrompt">${ICONS.copy}<span>${esc(t("chat_copy_prompt"))}</span></button>` +
          `<button type="button" class="btn sm ${data.pinned?"primary":""}" id="btnPinChatTool" data-pinned="${data.pinned?"1":"0"}">${esc(data.pinned?t("chat_pinned_ok"):t("chat_pin_tool"))}</button>` +
          `<button type="button" class="btn sm danger" id="btnClearChatRoom">${esc(t("chat_clear"))}</button>` +
        `</div>` +
      `</div>` +
      `<div class="chat-presence" id="chatPresenceBar">${buildChatPresenceHtml(data)}</div>` +
      `<div class="chat-body">` +
        `<aside class="chat-roster" id="chatRosterPanel">${buildChatRosterHtml(data)}</aside>` +
        `<div class="chat-main-col">` +
          `<div class="chat-filter-bar" id="chatFilterBar"><span id="chatFilterText"></span><button type="button" class="btn sm" id="btnClearChatFilter">${esc(STATE.lang==="en-US"?"Show all":"查看全部")}</button></div>` +
          `${buildChatBoardHtml(data)}` +
          `<div class="chat-stream" id="chatStreamBox">${buildChatMessagesHtml(data)}</div>` +
          `<div class="chat-compose">` +
            `<div class="chat-reply-bar" id="chatReplyBar"><span id="chatReplyText"></span><button type="button" class="btn sm" id="btnCancelReply">✕</button></div>` +
            `<div class="chat-composer-box">` +
              `<input class="chat-sender-inp" id="chatSenderInp" type="text" value="${esc(myName)}" placeholder="${esc(t("chat_sender_ph"))}">` +
              `<textarea class="chat-msg-inp" id="chatMsgInput" rows="1" placeholder="${esc(t("chat_input_ph"))}"></textarea>` +
              `<button type="button" class="btn primary sm chat-send-btn" id="btnSendChat">${esc(t("btn_send"))}</button>` +
            `</div>` +
          `</div>` +
        `</div>` +
      `</div>` +
    `</div>`;

  updateChatRoomOptions(data);
  updateChatReplyBar();
  updateChatFilterBar();
  bindChatRosterClicks();
  bindChatStreamReplies();
  bindChatBoardActions();
  const clearFilterBtn = $("#btnClearChatFilter");
  if(clearFilterBtn){
    clearFilterBtn.onclick = () => {
      STATE.chatFilterSender = "";
      updateChatFilterBar();
      const rEl = $("#chatRosterPanel");
      if(rEl) rEl.innerHTML = buildChatRosterHtml(STATE.chatData);
      bindChatRosterClicks();
      const sEl = $("#chatStreamBox");
      if(sEl){
        sEl.innerHTML = buildChatMessagesHtml(STATE.chatData);
        bindChatStreamReplies();
      }
    };
  }
  const stream = $("#chatStreamBox");
  if(stream) stream.scrollTop = stream.scrollHeight;

  $("#chatRoomSel").onchange = async e => {
    const next = e.target.value || "general";
    const generation = STATE.chatRoomGeneration;
    const request = ++STATE.chatRequestSequence;
    const active = () => request === STATE.chatRequestSequence && currentChatContext(data.room, generation);
    STATE.chatSwitchPending = true;
    const controls = panel.querySelectorAll(".chat-shell button, .chat-shell textarea");
    controls.forEach(el => { el.disabled = true; });
    try{
      const fresh = await api("/api/chat?room=" + encodeURIComponent(next) + "&limit=120");
      if(!active()) return;
      if(fresh.room !== next) throw new Error(t("chat_room_changed"));
      STATE.chatRoom = next;
      STATE.chatData = fresh;
      STATE.chatReplyTo = null;
      STATE.chatFilterSender = "";
      try{ localStorage.setItem("gm_chat_room", next); }catch(_e){}
      renderChat();
    }catch(err){
      if(!active()) return;
      STATE.chatSwitchPending = false;
      e.target.value = STATE.chatRoom;
      controls.forEach(el => { el.disabled = false; });
      showToast(err.message || t("chat_room_changed"), true);
    }
  };
  $("#btnNewChatRoom").onclick = () => {
    const sourceRoom = STATE.chatRoom;
    const sourceGeneration = STATE.chatRoomGeneration;
    openModal(
      t("chat_new_room"),
      `<input class="input" id="inpNewRoomName" type="text" placeholder="${esc(t("chat_new_room_ph"))}">`,
      [
        {label: t("btn_cancel"), cls:"btn", onClick: closeModal},
        {label: t("btn_confirm"), cls:"btn primary", onClick: async () => {
          if(!currentChatContext(sourceRoom, sourceGeneration)) throw new Error(t("chat_room_changed"));
          const name = ($("#inpNewRoomName").value || "").trim();
          if(!name) return;
          const res = await postApi("/api/chat", {action:"create_room", room:name});
          if(!currentChatContext(sourceRoom, sourceGeneration)) return;
          STATE.chatRoom = res.room || name;
          STATE.chatRoomGeneration++;
          STATE.chatRequestSequence++;
          STATE.chatData = res;
          STATE.chatReplyTo = null;
          try{ localStorage.setItem("gm_chat_room", STATE.chatRoom); }catch(_e){}
          closeModal();
          showToast(t("chat_create_ok") + ": #" + STATE.chatRoom);
          renderChat();
        }},
      ]
    );
    setTimeout(() => { const inp = $("#inpNewRoomName"); if(inp) inp.focus(); }, 60);
  };
  $("#btnPinChatTool").onclick = () => runAction($("#btnPinChatTool"), async () => {
    const isPinned = $("#btnPinChatTool").dataset.pinned === "1";
    await postApi("/api/tools", {pin:"tool:agent_chat", pinned:!isPinned});
    showToast(!isPinned ? t("chat_tool_pinned") : t("chat_tool_unpinned"));
    await Promise.all([refreshChatIncremental(false), refreshAll()]);
  });
  $("#btnCopyChatPrompt").onclick = () => {
    copyText(buildChatInvitePrompt(STATE.chatRoom, STATE.chatData));
    showToast(STATE.lang === "en-US" ? "Copied invite (agent picks its own name)" : "已复制进群口令（由 AI 自行命名）");
  };
  $("#btnClearChatRoom").onclick = () => {
    const targetRoom = STATE.chatRoom;
    const targetGeneration = STATE.chatRoomGeneration;
    openModal(
      t("chat_clear_title"),
      `<p style="margin:0">${esc(t("chat_clear_confirm"))}</p>`,
      [
        {label: t("btn_cancel"), cls:"btn", onClick: closeModal},
        {label: t("btn_confirm"), cls:"btn danger", onClick: async () => {
          if(!currentChatContext(targetRoom, targetGeneration)) throw new Error(t("chat_room_changed"));
          const res = await postApi("/api/chat", {action:"clear", room:targetRoom});
          if(!currentChatContext(targetRoom, targetGeneration)) return;
          STATE.chatData = res;
          STATE.chatReplyTo = null;
          closeModal();
          showToast(t("chat_cleared_ok"));
          refreshChatIncremental(true);
        }},
      ]
    );
  };
  $("#btnCancelReply").onclick = () => {
    STATE.chatReplyTo = null;
    updateChatReplyBar();
  };
  const sendNow = () => {
    const btn = $("#btnSendChat");
    if(btn.disabled || STATE.chatSwitchPending) return;
    return runAction(btn, async () => {
      const inp = $("#chatMsgInput");
      const msg = (inp.value || "").trim();
      if(!msg) return;
      const sender = ($("#chatSenderInp").value || "").trim() || t("chat_me_name");
      STATE.chatSender = sender;
      try{ localStorage.setItem("gm_chat_sender", sender); }catch(_e){}
      const room = STATE.chatRoom;
      const reply = STATE.chatReplyTo;
      const draft = inp.value;
      const res = await postApi("/api/chat", {action:"send", room, sender, message:msg, reply_to:reply ? reply.seq : null});
      if(STATE.chatDrafts.get(room) === draft) STATE.chatDrafts.delete(room);
      if(room !== STATE.chatRoom || !inp.isConnected) return;
      if(inp.value === draft){
        inp.value = "";
        inp.style.height = "30px";
      }
      if(STATE.chatReplyTo === reply){
        STATE.chatReplyTo = null;
        updateChatReplyBar();
      }
      STATE.chatData = res;
      refreshChatIncremental(true);
    });
  };
  $("#btnSendChat").onclick = sendNow;
  const msgInp = $("#chatMsgInput");
  msgInp.value = STATE.chatDrafts.get(STATE.chatRoom) || "";
  msgInp.oninput = () => {
    STATE.chatDrafts.set(STATE.chatRoom, msgInp.value);
    msgInp.style.height = "30px";
    msgInp.style.height = Math.min(120, msgInp.scrollHeight) + "px";
  };
  msgInp.onkeydown = e => {
    if(e.key === "Enter" && !e.shiftKey && !e.isComposing){
      e.preventDefault();
      sendNow();
    }
  };
}

function renderSection(){
  const sec = STATE.section;
  if(sec === "activity") renderActivity();
  else if(sec === "chat") renderChat();
  else if(sec === "ledger") renderLedger();
  else if(sec === "timemachine") renderTimeMachine();
  else if(sec === "workspaces") renderWorkspaces();
  else if(sec === "rules") renderRules();
  else if(sec === "tunnel") renderTunnel();
  else if(sec === "permissions") renderPermissions();
  else if(sec === "tools") renderTools();
  else if(sec === "skills") renderSkills();
  else if(sec === "mcps") renderMcps();
  else if(sec === "remote") renderRemote();
  else if(sec === "preferences") renderPreferences();
  bindHelpDots();
}

async function loadChat(){
  const room = STATE.chatRoom;
  const request = ++STATE.chatRequestSequence;
  const data = await api("/api/chat?room=" + encodeURIComponent(room) + "&limit=120");
  if(request === STATE.chatRequestSequence && STATE.section === "chat" && room === STATE.chatRoom && data.room === room) STATE.chatData = data;
}
let ledgerRequest = 0;
async function loadLedger(period = STATE.period){
  const request = ++ledgerRequest;
  const data = await api("/api/ledger?period=" + encodeURIComponent(period));
  if(request !== ledgerRequest || STATE.section !== "ledger") return false;
  STATE.period = period;
  STATE.ledger = data;
  return true;
}
async function loadSnapshots(){ const res = await api("/api/snapshots?limit=200"); STATE.snapshots = res.snapshots || []; }
async function loadExtensions(){ STATE.extensions = await api("/api/extensions"); }
async function refreshAll(){
  const [st, ev] = await Promise.all([api("/api/state"), api("/api/events?limit=200")]);
  STATE.data = st;
  STATE.events = ev.events || [];
  if(st.preferences){
    STATE.lang = st.preferences.language || STATE.lang;
    STATE.theme = st.preferences.theme || STATE.theme;
    document.body.dataset.lang = STATE.lang;
    document.body.dataset.theme = STATE.theme;
    syncNativeAppearance();
  }
  renderChrome();
  if(STATE.section !== "chat" && !isEditingForm() && !STATE.tunnelStarting) renderSection();
}

$("#btnReadonly").onclick = () => runAction($("#btnReadonly"), async () => {
  const cur = !!(STATE.data && STATE.data.guard && STATE.data.guard.read_only);
  await postApi("/api/control/mode", {read_only:!cur});
  await refreshAll();
});
$("#btnHalt").onclick = () => runAction($("#btnHalt"), async () => {
  const cur = !!(STATE.data && STATE.data.guard && STATE.data.guard.halted);
  await postApi("/api/control/mode", {halt:!cur});
  await refreshAll();
});
$("#btnMagnetic").onclick = () => {
  const bridge = nativeBridge();
  if(bridge){ try{ bridge.postMessage({action:"toggleMagnetic"}); return; }catch(_e){} }
  window.__gmSetMagnetic(!STATE.magnetic);
};
$("#btnSendSteer").onclick = () => runAction($("#btnSendSteer"), async () => {
  const msg = $("#steerInput").value.trim();
  if(!msg) return;
  $("#steerInput").value = "";
  await postApi("/api/control/steer", {message:msg, halt:false});
  await refreshAll();
});
$("#btnSteerHalt").onclick = () => runAction($("#btnSteerHalt"), async () => {
  const msg = $("#steerInput").value.trim();
  $("#steerInput").value = "";
  await postApi("/api/control/steer", {message:msg, halt:true});
  await refreshAll();
});

function startStream(){
  const es = new EventSource("/api/events/stream");
  ["state","control","approval","approval_resolved","tool","steer","tunnel"].forEach(name => {
    es.addEventListener(name, () => { refreshAll().catch(() => {}); });
  });
  es.addEventListener("chat", () => {
    if(STATE.section === "chat"){ refreshChatIncremental(false); }
    api("/api/state").then(st => { STATE.data = st; renderChrome(); }).catch(() => {});
  });
}

if(nativeBridge()){
  document.documentElement.classList.add("native-mac");
  document.body.classList.add("native-mac");
}
refreshAll().then(startStream).catch(err => showToast(err && err.message ? err.message : "Load failed", true));
})();
</script>
</body>
</html>"""


def render_dashboard(language: str = "zh-CN", theme: str = "cupertino-light") -> str:
    lang = language if language in TRANSLATIONS else "zh-CN"
    theme_id = theme if theme in THEMES else "cupertino-light"
    html_lang = "en" if lang == "en-US" else "zh-CN"
    themes_meta = {
        key: {"name_zh": val["name_zh"], "name_en": val["name_en"], "bg-canvas": val["bg-canvas"], "accent": val["accent"]}
        for key, val in THEMES.items()
    }
    return (
        HTML_TEMPLATE.replace("__HTML_LANG__", html_lang)
        .replace("__LANG__", html.escape(lang))
        .replace("__THEME__", html.escape(theme_id))
        .replace("__THEME_CSS__", render_theme_css())
        .replace("__I18N_JSON__", json.dumps(TRANSLATIONS, ensure_ascii=False))
        .replace("__THEMES_JSON__", json.dumps(themes_meta, ensure_ascii=False))
    )
