# -*- coding: utf-8 -*-
"""PFBench visual language: dark electric-grid theme and compact HTML helpers."""
from __future__ import annotations

import html

import streamlit as st

_THEME_CSS = r"""
<style>
:root {
  --pf-bg: #07111f;
  --pf-panel: rgba(13, 25, 43, .78);
  --pf-panel-strong: rgba(15, 29, 50, .95);
  --pf-line: rgba(148, 163, 184, .16);
  --pf-text: #edf6ff;
  --pf-muted: #9fb2c9;
  --pf-cyan: #3ce6ff;
  --pf-blue: #60a5fa;
  --pf-violet: #b197fc;
  --pf-amber: #ffc857;
  --pf-green: #5ee6a8;
  --pf-red: #ff7b8a;
}
.stApp {
  background:
    radial-gradient(circle at 88% -8%, rgba(60, 230, 255, .14), transparent 32rem),
    radial-gradient(circle at 8% 22%, rgba(177, 151, 252, .10), transparent 28rem),
    radial-gradient(circle at 55% 110%, rgba(96, 165, 250, .08), transparent 36rem),
    var(--pf-bg);
  color: var(--pf-text);
}
[data-testid="stAppViewContainer"] { background: transparent; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stToolbar"] { opacity: .55; }
.block-container { padding-top: 1.7rem; padding-bottom: 4rem; max-width: 1500px; }
[data-testid="stSidebar"] {
  background: linear-gradient(180deg, #081324 0%, #0a172b 58%, #07101d 100%);
  border-right: 1px solid var(--pf-line);
}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { padding-top: 1.2rem; }
h1, h2, h3, h4 { color: #f4f9ff !important; letter-spacing: -.025em; }
p, li, label, [data-testid="stMarkdownContainer"] { color: var(--pf-text); }
hr { border-color: var(--pf-line); }

.pf-brand {
  display: flex; align-items: center; gap: 11px; padding: 4px 2px 14px;
}
.pf-brand-mark {
  width: 38px; height: 38px; border-radius: 12px; display: grid; place-items: center;
  background: linear-gradient(135deg, #0ea5e9, #6366f1 62%, #a855f7);
  box-shadow: 0 0 28px rgba(56, 189, 248, .30);
  font-size: 20px;
}
.pf-brand-name { font-size: 1rem; font-weight: 750; color: #f5faff; line-height: 1.2; }
.pf-brand-sub { font-size: .68rem; letter-spacing: .12em; color: #7f9dbd; text-transform: uppercase; margin-top: 3px; }
.pf-side-card {
  border: 1px solid var(--pf-line); border-radius: 14px; padding: 11px 12px;
  background: linear-gradient(145deg, rgba(17, 34, 58, .72), rgba(8, 18, 34, .62));
  margin: 4px 0 10px;
}
.pf-side-label { color: #7892b0; font-size: .67rem; letter-spacing: .11em; text-transform: uppercase; }
.pf-side-value { color: #e8f5ff; font-weight: 650; font-size: .9rem; margin-top: 4px; }
.pf-user-row { display: flex; align-items: center; gap: 9px; }
.pf-avatar {
  width: 29px; height: 29px; border-radius: 999px; display: grid; place-items: center;
  color: #06111f; font-weight: 800; font-size: .74rem;
  background: linear-gradient(135deg, #3ce6ff, #b197fc);
}
.pf-role { color: #8ea8c5; font-size: .7rem; margin-left: auto; border: 1px solid var(--pf-line);
  border-radius: 999px; padding: 2px 7px; }

.pf-hero {
  position: relative; overflow: hidden; border: 1px solid rgba(60, 230, 255, .18);
  border-radius: 22px; padding: 24px 28px 22px; margin: 2px 0 20px;
  background:
    radial-gradient(circle at 91% 13%, rgba(177, 151, 252, .20), transparent 23rem),
    radial-gradient(circle at 8% 125%, rgba(60, 230, 255, .18), transparent 28rem),
    linear-gradient(135deg, #0a1c30 0%, #0e2943 54%, #171d3e 100%);
  box-shadow: 0 22px 50px rgba(2, 8, 23, .32), inset 0 1px 0 rgba(255, 255, 255, .05);
}
.pf-hero::before {
  content: ""; position: absolute; inset: 0; pointer-events: none; opacity: .32;
  background-image: linear-gradient(rgba(125, 211, 252, .10) 1px, transparent 1px),
    linear-gradient(90deg, rgba(125, 211, 252, .10) 1px, transparent 1px);
  background-size: 38px 38px;
  mask-image: linear-gradient(120deg, black, transparent 70%);
  -webkit-mask-image: linear-gradient(120deg, black, transparent 70%);
}
.pf-hero > * { position: relative; z-index: 1; }
.pf-kicker { color: #6ee7f9; font-size: .69rem; font-weight: 750; letter-spacing: .18em; text-transform: uppercase; }
.pf-hero h1 { color: #f9fcff !important; font-size: clamp(1.55rem, 2.5vw, 2.18rem); line-height: 1.14; margin: 8px 0 7px; font-weight: 760; }
.pf-hero p { color: #b2c6dc; margin: 0; max-width: 900px; font-size: .95rem; line-height: 1.65; }
.pf-pill {
  display: inline-flex; align-items: center; gap: 5px; border-radius: 999px; padding: 4px 10px;
  border: 1px solid rgba(148, 163, 184, .20); background: rgba(8, 18, 34, .55);
  color: #c8d9ec; font-size: .72rem; font-weight: 650; margin: 9px 6px 0 0;
}
.pf-pill.cyan { color: #8ff2ff; border-color: rgba(60, 230, 255, .28); background: rgba(34, 211, 238, .10); }
.pf-pill.violet { color: #d8c8ff; border-color: rgba(177, 151, 252, .28); background: rgba(167, 139, 250, .11); }
.pf-pill.amber { color: #ffe0a0; border-color: rgba(255, 200, 87, .28); background: rgba(245, 158, 11, .11); }
.pf-pill.green { color: #a8f6d2; border-color: rgba(94, 230, 168, .28); background: rgba(16, 185, 129, .10); }
.pf-pill.red { color: #ffc2ca; border-color: rgba(255, 123, 138, .28); background: rgba(244, 63, 94, .10); }
.pf-pill.muted { color: #a9bdd3; }
.pf-pills { margin-top: 2px; }

.pf-section-head { display: flex; align-items: baseline; gap: 10px; margin: 18px 0 10px; }
.pf-section-head .title { color: #eaf6ff; font-size: 1.06rem; font-weight: 720; }
.pf-section-head .hint { color: #7892b0; font-size: .78rem; }
.pf-card {
  border: 1px solid var(--pf-line); border-radius: 16px; padding: 15px 16px 14px;
  background: linear-gradient(160deg, rgba(15, 30, 51, .90), rgba(8, 18, 33, .74));
  box-shadow: 0 10px 28px rgba(2, 8, 23, .18);
  transition: transform .18s ease, border-color .18s ease, box-shadow .18s ease;
  height: 100%;
}
.pf-card:hover { border-color: rgba(60, 230, 255, .35); transform: translateY(-2px); box-shadow: 0 16px 34px rgba(2, 8, 23, .30); }
.pf-card-icon { font-size: 1.35rem; line-height: 1; margin-bottom: 9px; }
.pf-card h3 { color: #f1f9ff !important; font-size: .94rem; margin: 0 0 5px; font-weight: 700; }
.pf-card p { color: #93a8c1; font-size: .78rem; line-height: 1.55; margin: 0; }
.pf-card .pf-card-tag { display: inline-block; color: #6ee7f9; font-size: .66rem; font-weight: 700; letter-spacing: .07em; margin-bottom: 7px; }
.pf-card.feature { min-height: 128px; }
.pf-project-card { display: flex; flex-direction: column; min-height: 138px; }
.pf-project-title { color: #edf8ff; font-size: .92rem; font-weight: 700; line-height: 1.35; margin: 3px 0 6px; }
.pf-project-meta { color: #8098b4; font-size: .72rem; margin-top: 2px; }
.pf-project-spacer { flex: 1; }

.pf-steps { display: flex; gap: 8px; margin: 4px 0 18px; }
.pf-step {
  flex: 1; min-width: 0; border: 1px solid var(--pf-line); border-radius: 12px; padding: 9px 10px;
  background: rgba(10, 22, 39, .55);
}
.pf-step .num { color: #6f8caa; font-size: .67rem; font-weight: 750; letter-spacing: .12em; }
.pf-step .label { color: #9fb6ce; font-size: .75rem; margin-top: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pf-step.done { border-color: rgba(94, 230, 168, .24); background: rgba(16, 185, 129, .07); }
.pf-step.done .num { color: #72e7b8; }
.pf-step.done .label { color: #c6f6df; }
.pf-step.active { border-color: rgba(60, 230, 255, .34); background: rgba(34, 211, 238, .09); box-shadow: 0 0 18px rgba(34, 211, 238, .08); }
.pf-step.active .num { color: #7deeff; }
.pf-step.active .label { color: #e5f8ff; }

.pf-note { border-left: 3px solid rgba(60, 230, 255, .60); padding: 9px 12px; color: #a3b9d1; font-size: .79rem; background: rgba(8, 20, 37, .45); border-radius: 0 10px 10px 0; margin: 10px 0; }
.pf-kv { display: flex; justify-content: space-between; gap: 16px; padding: 6px 0; border-bottom: 1px solid rgba(148, 163, 184, .09); font-size: .79rem; }
.pf-kv:last-child { border-bottom: 0; }
.pf-kv .k { color: #7f99b5; }
.pf-kv .v { color: #e8f4ff; font-weight: 600; text-align: right; }
.pf-auth-shell { max-width: 450px; margin: 1.5rem auto 0; }
.pf-auth-title { text-align: center; margin-top: 16px; color: #f3f9ff; font-size: 1.22rem; font-weight: 720; }
.pf-auth-sub { text-align: center; color: #8ca4bf; font-size: .8rem; margin: 5px 0 16px; }
.pf-auth-aside { color: #a6bbd3; font-size: .84rem; line-height: 1.8; margin-top: 18px; }
.pf-auth-aside strong { color: #e9f7ff; }
.pf-welcome-hero { padding: 34px 32px 30px; }
.pf-welcome-grid { margin-top: 4px; }

/* Streamlit component styling */
[data-testid="stMetric"] {
  background: linear-gradient(160deg, rgba(17, 34, 57, .9), rgba(8, 18, 34, .72));
  border: 1px solid var(--pf-line); border-radius: 15px; padding: 13px 14px;
  box-shadow: 0 10px 28px rgba(2, 8, 23, .15);
}
[data-testid="stMetricLabel"] { color: #8da5c0 !important; }
[data-testid="stMetricLabel"] p { color: #8da5c0 !important; font-size: .76rem !important; }
[data-testid="stMetricValue"] { color: #f3f9ff !important; }
[data-testid="stMetricDelta"] { font-size: .7rem; }
[data-testid="stForm"] {
  border: 1px solid var(--pf-line); border-radius: 16px; padding: 12px 16px 8px;
  background: linear-gradient(160deg, rgba(14, 29, 50, .84), rgba(6, 15, 29, .72));
  box-shadow: 0 16px 40px rgba(2, 8, 23, .22);
}
.stTabs [data-baseweb="tab-list"] {
  gap: 4px; background: rgba(7, 17, 31, .72); border: 1px solid var(--pf-line);
  border-radius: 14px; padding: 5px; margin-bottom: 14px;
}
[data-testid="stTabs"] [role="tablist"] {
  gap: 4px; background: rgba(7, 17, 31, .72); border: 1px solid var(--pf-line);
  border-radius: 14px; padding: 5px; margin-bottom: 14px;
}
[data-testid="stTab"] {
  border-radius: 10px; padding: 8px 13px; color: #91a9c3; font-weight: 620; font-size: .82rem;
  transition: background .15s ease, color .15s ease, box-shadow .15s ease;
}
[data-testid="stTab"]:hover { color: #e5f6ff; background: rgba(34, 211, 238, .07); }
[data-testid="stTab"][aria-selected="true"] {
  color: #effcff !important; background: linear-gradient(135deg, rgba(34, 211, 238, .17), rgba(167, 139, 250, .16));
  box-shadow: inset 0 0 0 1px rgba(60, 230, 255, .26);
}
[data-testid="stTabs"] .react-aria-SelectionIndicator { display: none; }
.stTabs [data-baseweb="tab"] {
  border-radius: 10px; padding: 0 12px; height: 37px; color: #91a9c3;
  font-weight: 620; font-size: .82rem;
}
.stTabs [data-baseweb="tab"]:hover { color: #e5f6ff; background: rgba(34, 211, 238, .07); }
.stTabs [aria-selected="true"] {
  color: #effcff !important; background: linear-gradient(135deg, rgba(34, 211, 238, .17), rgba(167, 139, 250, .16));
  box-shadow: inset 0 0 0 1px rgba(60, 230, 255, .26);
}
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"] { display: none; }
.stButton > button, .stDownloadButton > button {
  border-radius: 10px; border: 1px solid rgba(148, 163, 184, .22);
  background: rgba(13, 27, 47, .72); color: #e8f4ff; font-weight: 620;
  transition: transform .15s ease, border-color .15s ease, box-shadow .15s ease, background .15s ease;
}
.stButton > button:hover, .stDownloadButton > button:hover {
  border-color: rgba(60, 230, 255, .50); background: rgba(18, 36, 61, .92);
  box-shadow: 0 0 0 1px rgba(60, 230, 255, .10), 0 8px 22px rgba(2, 8, 23, .28);
  transform: translateY(-1px);
}
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {
  border: 1px solid rgba(103, 232, 249, .45);
  background: linear-gradient(135deg, #0891b2 0%, #2563eb 55%, #6d28d9 100%);
  color: white; box-shadow: 0 10px 24px rgba(37, 99, 235, .28);
}
.stButton > button[kind="primary"]:hover { box-shadow: 0 14px 28px rgba(37, 99, 235, .36); }
.stButton > button:disabled { opacity: .45; }
.stTextInput input, .stNumberInput input, .stTextArea textarea,
.stSelectbox [data-baseweb="select"] > div, .stMultiSelect [data-baseweb="select"] > div,
.stFileUploader [data-testid="stFileUploaderDropzone"] {
  background: rgba(7, 17, 31, .70) !important; color: #eaf6ff !important;
  border-color: rgba(148, 163, 184, .20) !important; border-radius: 10px !important;
}
.stTextInput input:focus, .stNumberInput input:focus { border-color: rgba(60, 230, 255, .55) !important; }
.stRadio [role="radiogroup"] { gap: 4px 0; }
.stExpander { border-color: var(--pf-line) !important; border-radius: 12px !important; }
[data-testid="stDataFrame"] { border: 1px solid var(--pf-line); border-radius: 13px; overflow: hidden; }
[data-testid="stAlert"] { border-radius: 12px; }
.stCaption, [data-testid="stCaptionContainer"] { color: #839bb6 !important; }
.small-note { color: #8da5c0; font-size: 12.5px; }
[data-testid="stSidebar"] .stButton > button { width: 100%; border-radius: 9px; }
[data-testid="stSidebar"] [data-testid="stExpander"] { background: rgba(7, 17, 31, .40); }
[data-testid="stSidebar"] [data-testid="stSelectbox"] label { color: #8fa7c2 !important; }
@media (max-width: 900px) {
  .pf-steps { flex-wrap: wrap; }
  .pf-step { min-width: 30%; }
  .pf-hero { padding: 20px 18px; }
  .stTabs [data-baseweb="tab-list"] { overflow-x: auto; flex-wrap: nowrap; }
}
</style>
"""


def inject_theme() -> None:
    st.markdown(_THEME_CSS, unsafe_allow_html=True)


def login_theme() -> None:
    st.markdown(
        "<style>"
        "section[data-testid='stSidebar']{display:none !important;}"
        ".block-container{max-width:1180px;padding-top:5vh;}"
        "[data-testid='stAppViewContainer']{min-height:100vh;}"
        "</style>",
        unsafe_allow_html=True,
    )


def pill(text: str, tone: str = "cyan") -> str:
    safe_tone = tone if tone in {"cyan", "violet", "amber", "green", "red", "muted"} else "cyan"
    return f'<span class="pf-pill {safe_tone}">{html.escape(str(text))}</span>'


def hero(title: str, subtitle: str, kicker: str = "PFBENCH · ENGINEERING WORKBENCH",
         pills: list[tuple[str, str]] | None = None, extra_class: str = "") -> str:
    pill_html = ""
    if pills:
        pill_html = '<div class="pf-pills">' + "".join(pill(text, tone) for text, tone in pills) + "</div>"
    return (
        f'<div class="pf-hero {extra_class}">'
        f'<div class="pf-kicker">{html.escape(kicker)}</div>'
        f"<h1>{html.escape(title)}</h1>"
        f"<p>{html.escape(subtitle)}</p>{pill_html}</div>"
    )


def section_title(title: str, hint: str = "") -> None:
    hint_html = f'<span class="hint">{html.escape(hint)}</span>' if hint else ""
    st.markdown(
        f'<div class="pf-section-head"><span class="title">{html.escape(title)}</span>{hint_html}</div>',
        unsafe_allow_html=True,
    )


__all__ = ["inject_theme", "login_theme", "pill", "hero", "section_title"]
