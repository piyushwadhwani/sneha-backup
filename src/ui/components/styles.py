"""Global stylesheet — emitted at the top of every page render.

All page-level chrome (pills, KPI cards, banners, section titles, top bar)
uses class names defined here. Components emit class-based HTML via
``st.html()``; this module is the SINGLE exception that uses
``st.markdown(..., unsafe_allow_html=True)`` because it's the only reliable
way to inject a top-level ``<style>`` block that applies to the whole page.

``st.html()`` was tried first but caused FOUC on the first page render —
the page paints before the style block attaches, and the screen looks
"unstyled until you navigate away and back". The canonical Streamlit
pattern for global CSS is ``st.markdown(<style>, unsafe_allow_html=True)``.

The Phase 6 "no unsafe_allow_html anywhere" invariant still holds at every
other call site; only this one stylesheet injection is permitted.

Call :func:`inject_global_styles` at the top of every page render. It is
idempotent and cheap (Streamlit deduplicates identical markdown payloads).
"""
from __future__ import annotations

import streamlit as st


_GLOBAL_CSS = """
<style>
:root {
  --color-bg:           #f6f7fb;
  --color-surface:      #ffffff;
  --color-border:       #e5e7eb;
  --color-border-soft:  #eef0f4;
  --color-text:         #111827;
  --color-text-muted:   #6b7280;
  --color-text-subtle:  #9ca3af;
  --color-primary:      #2563eb;
  --color-primary-bg:   #eff6ff;
  --color-amber:        #d97706;
  --color-amber-bg:     #fef3c7;
  --color-green:        #059669;
  --color-green-bg:     #d1fae5;
  --color-red:          #dc2626;
  --color-red-bg:       #fee2e2;
  --color-violet:       #7c3aed;
  --color-violet-bg:    #ede9fe;
  --radius-sm: 6px;
  --radius-md: 8px;
  --radius-lg: 12px;
  --shadow-sm: 0 1px 2px rgba(15,23,42,0.04);
  --shadow-md: 0 4px 14px rgba(15,23,42,0.06);
}

/* ----- Streamlit chrome polish ------------------------------------ */
.block-container { padding-top: 0.6rem; padding-bottom: 2.2rem; max-width: 1480px; }
section[data-testid="stSidebar"] { min-width: 260px; background:#0f172a; }
section[data-testid="stSidebar"] * { color:#e2e8f0; }
section[data-testid="stSidebar"] a { color:#cbd5f5; }
section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h1,
section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h2,
section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h3 { color:#f8fafc; }
[data-testid="stSidebarNav"] { padding-top: 0.25rem; }

/* ----- Top bar ---------------------------------------------------- */
.top-bar {
  display:flex; align-items:center; gap:14px;
  background:var(--color-surface);
  border:1px solid var(--color-border);
  border-radius:var(--radius-md);
  padding:10px 14px;
  margin:0 0 12px 0;
  box-shadow:var(--shadow-sm);
}
.top-bar__label { font-size:0.78rem; color:var(--color-text-muted); text-transform:uppercase; letter-spacing:0.06em; font-weight:600; }
.top-bar__spacer { flex:1 1 auto; }
.top-bar__env {
  display:inline-flex; align-items:center; gap:6px;
  background:var(--color-violet-bg); color:var(--color-violet);
  border:1px solid var(--color-violet);
  padding:3px 10px; border-radius:999px;
  font-size:0.72rem; font-weight:700; letter-spacing:0.04em;
}
.top-bar__icon {
  display:inline-flex; align-items:center; justify-content:center;
  width:30px; height:30px; border-radius:6px;
  border:1px solid var(--color-border);
  color:var(--color-text-muted);
  background:var(--color-surface);
  font-size:0.95rem;
}

/* ----- Status pill ----------------------------------------------- */
.status-pill {
  display:inline-flex; align-items:center; gap:6px;
  padding:2px 10px; border-radius:999px;
  font-size:0.74rem; font-weight:700;
  letter-spacing:0.04em;
  border:1px solid var(--color-border);
  background:#f3f4f6; color:var(--color-text-muted);
}
.status-pill__dot { display:inline-block; width:6px; height:6px; border-radius:50%; background:currentColor; }
.status-pill--empty { background:#f3f4f6; color:#6b7280; border-color:#6b7280; }
.status-pill--draft { background:var(--color-amber-bg); color:var(--color-amber); border-color:var(--color-amber); }
.status-pill--final { background:var(--color-green-bg); color:var(--color-green); border-color:var(--color-green); }
.status-pill--ok    { background:var(--color-green-bg); color:var(--color-green); border-color:var(--color-green); }
.status-pill--warn  { background:var(--color-amber-bg); color:var(--color-amber); border-color:var(--color-amber); }
.status-pill--err   { background:var(--color-red-bg);   color:var(--color-red);   border-color:var(--color-red); }
.status-pill--info  { background:var(--color-primary-bg); color:var(--color-primary); border-color:var(--color-primary); }

/* ----- KPI card --------------------------------------------------- */
.kpi-card {
  background:var(--color-surface);
  border:1px solid var(--color-border);
  border-radius:var(--radius-md);
  padding:14px 16px;
  box-shadow:var(--shadow-sm);
  min-height:96px;
  display:flex; flex-direction:column; gap:4px;
}
.kpi-card--accent { border-top:3px solid var(--color-primary); }
.kpi-card__label { font-size:0.74rem; color:var(--color-text-muted); text-transform:uppercase; letter-spacing:0.06em; font-weight:600; }
.kpi-card__value { font-size:1.6rem; font-weight:600; color:var(--color-text); line-height:1.1; margin-top:2px; }
.kpi-card__delta-pos { font-size:0.76rem; color:var(--color-green); font-weight:600; margin-top:2px; }
.kpi-card__delta-neg { font-size:0.76rem; color:var(--color-red);   font-weight:600; margin-top:2px; }
.kpi-card__delta-neutral { font-size:0.76rem; color:var(--color-text-muted); font-weight:500; margin-top:2px; }

/* ----- Status banner --------------------------------------------- */
.status-banner {
  display:flex; align-items:center; gap:10px;
  padding:12px 16px;
  border-left:4px solid var(--color-text-muted);
  background:#f3f4f6;
  color:var(--color-text);
  border-radius:var(--radius-sm);
  margin:0 0 12px 0;
  font-size:0.94rem;
}
.status-banner__label { font-weight:700; letter-spacing:0.04em; }
.status-banner__sep   { color:var(--color-text-subtle); }
.status-banner--empty { background:#f3f4f6; border-left-color:#6b7280; }
.status-banner--empty .status-banner__label { color:#6b7280; }
.status-banner--draft { background:var(--color-amber-bg); border-left-color:var(--color-amber); }
.status-banner--draft .status-banner__label { color:var(--color-amber); }
.status-banner--final { background:var(--color-green-bg); border-left-color:var(--color-green); }
.status-banner--final .status-banner__label { color:var(--color-green); }
.status-banner--info  { background:var(--color-primary-bg); border-left-color:var(--color-primary); }
.status-banner--info  .status-banner__label { color:var(--color-primary); }
.status-banner--warn  { background:var(--color-amber-bg); border-left-color:var(--color-amber); }
.status-banner--warn  .status-banner__label { color:var(--color-amber); }
.status-banner--err   { background:var(--color-red-bg);   border-left-color:var(--color-red); }
.status-banner--err   .status-banner__label { color:var(--color-red); }

/* ----- Section title --------------------------------------------- */
.section-title {
  display:flex; align-items:center; gap:12px;
  margin:18px 0 10px 0;
}
.section-title__text {
  font-size:1.15rem; font-weight:700; color:var(--color-text);
  letter-spacing:-0.01em;
}
.section-title__lead {
  font-size:0.85rem; color:var(--color-text-muted);
  margin-left:4px;
}
.section-title__spacer { flex:1 1 auto; }

/* ----- Page title (h1-ish) --------------------------------------- */
.page-title {
  font-size:1.5rem; font-weight:700; color:var(--color-text);
  letter-spacing:-0.015em;
  margin:4px 0 14px 0;
}
.page-subtitle {
  font-size:0.92rem; color:var(--color-text-muted);
  margin:-8px 0 14px 0;
}

/* ----- Sidebar header chip --------------------------------------- */
.sidebar-header {
  display:flex; align-items:center; gap:10px;
  padding:6px 4px 14px 4px;
  border-bottom:1px solid rgba(255,255,255,0.08);
  margin-bottom:10px;
}
.sidebar-header__glyph {
  display:inline-flex; align-items:center; justify-content:center;
  width:34px; height:34px; border-radius:8px;
  background:linear-gradient(135deg,#2563eb,#7c3aed);
  color:#fff; font-weight:700; font-size:1.05rem;
}
.sidebar-header__text {
  font-size:0.92rem; font-weight:700; color:#f8fafc;
  line-height:1.2;
}
.sidebar-header__sub  {
  font-size:0.72rem; color:#94a3b8;
}
.sidebar-user {
  display:flex; align-items:center; gap:10px;
  padding:10px 8px;
  border-top:1px solid rgba(255,255,255,0.08);
  margin-top:10px;
}
.sidebar-user__avatar {
  display:inline-flex; align-items:center; justify-content:center;
  width:30px; height:30px; border-radius:50%;
  background:#1e293b; color:#e2e8f0; font-weight:700; font-size:0.78rem;
  border:1px solid rgba(255,255,255,0.12);
}
.sidebar-user__meta { line-height:1.15; }
.sidebar-user__name { font-size:0.86rem; font-weight:600; color:#f8fafc; }
.sidebar-user__role { font-size:0.7rem;  color:#94a3b8; }

/* ----- Misc utility ---------------------------------------------- */
.muted-caption { font-size:0.82rem; color:var(--color-text-muted); }
.detail-grid { display:grid; grid-template-columns: 160px 1fr; row-gap:8px; column-gap:14px; }
.detail-grid__k { font-size:0.78rem; color:var(--color-text-muted); text-transform:uppercase; letter-spacing:0.04em; }
.detail-grid__v { font-size:0.92rem; color:var(--color-text); font-weight:500; }
.summary-card {
  background:var(--color-surface);
  border:1px solid var(--color-border);
  border-radius:var(--radius-md);
  padding:16px 18px;
  box-shadow:var(--shadow-sm);
}
.icon-ok    { color:var(--color-green);  font-weight:700; }
.icon-warn  { color:var(--color-amber);  font-weight:700; }
.icon-err   { color:var(--color-red);    font-weight:700; }
.icon-muted { color:var(--color-text-muted); }

/* ----- Step list -------------------------------------------------- */
.step-list { list-style:none; padding:0; margin:0; }
.step-list li {
  display:flex; align-items:center; gap:10px;
  padding:8px 10px;
  border-bottom:1px solid var(--color-border-soft);
  font-size:0.9rem;
}
.step-list li:last-child { border-bottom:none; }
.step-list .step-status { width:18px; display:inline-flex; justify-content:center; }
.step-list .step-label  { flex:1 1 auto; color:var(--color-text); }
.step-list .step-meta   { font-size:0.78rem; color:var(--color-text-muted); }
</style>
"""


def inject_global_styles() -> None:
    """Emit the global stylesheet at the top of every page render.

    Uses ``st.markdown(..., unsafe_allow_html=True)`` because ``st.html()``
    has unreliable attachment timing for top-level ``<style>`` blocks
    (causes FOUC on the first render). This is the ONLY call site in the
    project permitted to use unsafe_allow_html — see module docstring.
    """
    st.markdown(_GLOBAL_CSS, unsafe_allow_html=True)
