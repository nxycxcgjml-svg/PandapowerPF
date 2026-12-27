# -*- coding: utf-8 -*-
"""PFBench visual language: soft daylight workbench theme and HTML helpers."""
from __future__ import annotations

import html

import streamlit as st

_THEME_CSS = r"""
<style>
:root {
  --pf-bg: #F4F7FB;
  --pf-panel: #FFFFFF;
  --pf-panel-strong: #FFFFFF;
  --pf-line: rgba(71, 85, 105, .14);
  --pf-text: #1F2937;
  --pf-muted: #64748B;
  --pf-cyan: #0E7490;
  --pf-blue: #2563EB;
  --pf-violet: #6D28D9;
  --pf-amber: #B45309;
  --pf-green: #047857;
  --pf-red: #B91C1C;
}
.stApp {
  background:
    radial-gradient(circle at 90% -10%, rgba(37, 99, 235, .08), transparent 32rem),
    radial-gradient(circle at 6% 18%, rgba(14, 165, 233, .06), transparent 28rem),
    linear-gradient(180deg, #F8FAFC 0%, #F2F5F9 100%);
  color: var(--pf-text);
}
[data-testid="stAppViewContainer"] { background: transparent; }
header[data-testid="stHeader"] { background: transparent; }
[data-testid="stToolbar"] { opacity: .55; }
.block-container { padding-top: 1.7rem; padding-bottom: 4rem; max-width: 1500px; }
[data-testid="stSidebar"] {
  background: #FFFFFF;
  border-right: 1px solid var(--pf-line);
  box-shadow: 6px 0 22px rgba(30, 58, 95, .04);
}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] { padding-top: 1.2rem; }
h1, h2, h3, h4 { color: #172B4D !important; letter-spacing: -.025em; }
p, li, label, [data-testid="stMarkdownContainer"] { color: var(--pf-text); }
hr { border-color: var(--pf-line); }

.pf-brand { display: flex; align-items: center; gap: 11px; padding: 4px 2px 14px; }
.pf-brand-mark {
  width: 38px; height: 38px; border-radius: 12px; display: grid; place-items: center;
  background: linear-gradient(135deg, #0891B2, #2563EB 62%, #7C3AED);
  box-shadow: 0 6px 18px rgba(37, 99, 235, .22); font-size: 20px;
}
.pf-brand-name { font-size: 1rem; font-weight: 750; color: #172B4D; line-height: 1.2; }
.pf-brand-sub { font-size: .68rem; letter-spacing: .12em; color: #7B8DA5; text-transform: uppercase; margin-top: 3px; }
.pf-side-card {
  border: 1px solid var(--pf-line); border-radius: 14px; padding: 11px 12px;
  background: linear-gradient(145deg, #FBFDFF, #F2F6FB); margin: 4px 0 10px;
}
.pf-side-label { color: #7B8DA5; font-size: .67rem; letter-spacing: .11em; text-transform: uppercase; }
.pf-side-value { color: #24364B; font-weight: 650; font-size: .9rem; margin-top: 4px; }
.pf-user-row { display: flex; align-items: center; gap: 9px; }
.pf-avatar {
  width: 29px; height: 29px; border-radius: 999px; display: grid; place-items: center;
  color: #FFFFFF; font-weight: 800; font-size: .74rem;
  background: linear-gradient(135deg, #0EA5E9, #6366F1);
}
.pf-role { color: #5B6F87; font-size: .7rem; margin-left: auto; border: 1px solid var(--pf-line);
  border-radius: 999px; padding: 2px 7px; background: #FFFFFF; }

.pf-hero {
  position: relative; overflow: hidden; border: 1px solid rgba(37, 99, 235, .16);
  border-radius: 22px; padding: 24px 28px 22px; margin: 2px 0 20px;
  background:
    radial-gradient(circle at 91% 13%, rgba(124, 58, 237, .12), transparent 23rem),
    radial-gradient(circle at 8% 125%, rgba(14, 165, 233, .13), transparent 28rem),
    linear-gradient(135deg, #FFFFFF 0%, #F3F8FF 55%, #F5F3FF 100%);
  box-shadow: 0 14px 34px rgba(30, 58, 95, .10), inset 0 1px 0 rgba(255, 255, 255, .8);
}
.pf-hero::before {
  content: ""; position: absolute; inset: 0; pointer-events: none; opacity: .42;
  background-image: linear-gradient(rgba(37, 99, 235, .07) 1px, transparent 1px),
    linear-gradient(90deg, rgba(37, 99, 235, .07) 1px, transparent 1px);
  background-size: 38px 38px;
  mask-image: linear-gradient(120deg, black, transparent 70%);
  -webkit-mask-image: linear-gradient(120deg, black, transparent 70%);
}
.pf-hero > * { position: relative; z-index: 1; }
.pf-kicker { color: #0E7490; font-size: .69rem; font-weight: 750; letter-spacing: .18em; text-transform: uppercase; }
.pf-hero h1 { color: #172B4D !important; font-size: clamp(1.55rem, 2.5vw, 2.18rem); line-height: 1.14; margin: 8px 0 7px; font-weight: 760; }
.pf-hero p { color: #4B5F77; margin: 0; max-width: 900px; font-size: .95rem; line-height: 1.65; }
.pf-pill {
  display: inline-flex; align-items: center; gap: 5px; border-radius: 999px; padding: 4px 10px;
  border: 1px solid rgba(71, 85, 105, .16); background: #FFFFFF;
  color: #52657D; font-size: .72rem; font-weight: 650; margin: 9px 6px 0 0;
}
.pf-pill.cyan { color: #0E6678; border-color: rgba(14, 116, 144, .26); background: #ECFEFF; }
.pf-pill.violet { color: #5B21B6; border-color: rgba(109, 40, 217, .22); background: #F5F3FF; }
.pf-pill.amber { color: #92400E; border-color: rgba(180, 83, 9, .22); background: #FFFBEB; }
.pf-pill.green { color: #065F46; border-color: rgba(4, 120, 87, .22); background: #ECFDF5; }
.pf-pill.red { color: #991B1B; border-color: rgba(185, 28, 28, .22); background: #FEF2F2; }
.pf-pill.muted { color: #52657D; }
.pf-pills { margin-top: 2px; }

.pf-section-head { display: flex; align-items: baseline; gap: 10px; margin: 18px 0 10px; }
.pf-section-head .title { color: #1F2F45; font-size: 1.06rem; font-weight: 720; }
.pf-section-head .hint { color: #7B8DA5; font-size: .78rem; }
.pf-card {
  border: 1px solid var(--pf-line); border-radius: 16px; padding: 15px 16px 14px;
  background: linear-gradient(160deg, #FFFFFF, #F9FBFE);
  box-shadow: 0 8px 22px rgba(30, 58, 95, .06);
  transition: transform .18s ease, border-color .18s ease, box-shadow .18s ease;
  height: 100%;
}
.pf-card:hover { border-color: rgba(37, 99, 235, .34); transform: translateY(-2px); box-shadow: 0 14px 30px rgba(30, 58, 95, .10); }
.pf-card-icon { font-size: 1.35rem; line-height: 1; margin-bottom: 9px; }
.pf-card h3 { color: #1B2C42 !important; font-size: .94rem; margin: 0 0 5px; font-weight: 700; }
.pf-card p { color: #5D7189; font-size: .78rem; line-height: 1.55; margin: 0; }
.pf-card .pf-card-tag { display: inline-block; color: #2563EB; font-size: .66rem; font-weight: 700; letter-spacing: .07em; margin-bottom: 7px; }
.pf-card.feature { min-height: 128px; }
.pf-project-card { display: flex; flex-direction: column; min-height: 138px; }
.pf-project-title { color: #1F2F45; font-size: .92rem; font-weight: 700; line-height: 1.35; margin: 3px 0 6px; }
.pf-project-meta { color: #71839B; font-size: .72rem; margin-top: 2px; }
.pf-project-spacer { flex: 1; }

.pf-steps { display: flex; gap: 8px; margin: 4px 0 18px; }
.pf-step {
  flex: 1; min-width: 0; border: 1px solid var(--pf-line); border-radius: 12px; padding: 9px 10px;
  background: #FFFFFF;
}
.pf-step .num { color: #8193AA; font-size: .67rem; font-weight: 750; letter-spacing: .12em; }
.pf-step .label { color: #536780; font-size: .75rem; margin-top: 3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pf-step.done { border-color: rgba(4, 120, 87, .22); background: #F0FDF4; }
.pf-step.done .num { color: #047857; }
.pf-step.done .label { color: #065F46; }
.pf-step.active { border-color: rgba(37, 99, 235, .28); background: #EFF6FF; box-shadow: 0 4px 14px rgba(37, 99, 235, .08); }
.pf-step.active .num { color: #2563EB; }
.pf-step.active .label { color: #1E40AF; }

.pf-note { border-left: 3px solid rgba(37, 99, 235, .55); padding: 9px 12px; color: #52657D; font-size: .79rem; background: #F3F8FF; border-radius: 0 10px 10px 0; margin: 10px 0; }
.pf-kv { display: flex; justify-content: space-between; gap: 16px; padding: 6px 0; border-bottom: 1px solid rgba(71, 85, 105, .09); font-size: .79rem; }
.pf-kv:last-child { border-bottom: 0; }
.pf-kv .k { color: #71839B; }
.pf-kv .v { color: #24364B; font-weight: 600; text-align: right; }
.pf-auth-shell { max-width: 450px; margin: 1.5rem auto 0; }
.pf-auth-title { text-align: center; margin-top: 16px; color: #172B4D; font-size: 1.22rem; font-weight: 720; }
.pf-auth-sub { text-align: center; color: #71839B; font-size: .8rem; margin: 5px 0 16px; }
.pf-auth-aside { color: #536780; font-size: .84rem; line-height: 1.8; margin-top: 18px; }
.pf-auth-aside strong { color: #1F2F45; }
.pf-welcome-hero { padding: 34px 32px 30px; }
.pf-welcome-grid { margin-top: 4px; }

/* Streamlit component styling */
[data-testid="stMetric"] {
  background: #FFFFFF; border: 1px solid var(--pf-line); border-radius: 15px; padding: 13px 14px;
  box-shadow: 0 8px 22px rgba(30, 58, 95, .05);
}
[data-testid="stMetricLabel"] { color: #71839B !important; }
[data-testid="stMetricLabel"] p { color: #71839B !important; font-size: .76rem !important; }
[data-testid="stMetricValue"] { color: #1F2F45 !important; }
[data-testid="stMetricDelta"] { font-size: .7rem; }
[data-testid="stForm"] {
  border: 1px solid var(--pf-line); border-radius: 16px; padding: 12px 16px 8px;
  background: #FFFFFF; box-shadow: 0 10px 28px rgba(30, 58, 95, .06);
}
.stTabs [data-baseweb="tab-list"] {
  gap: 4px; background: #EEF2F7; border: 1px solid var(--pf-line);
  border-radius: 14px; padding: 5px; margin-bottom: 14px;
}
.stTabs [data-baseweb="tab"] {
  border-radius: 10px; padding: 0 12px; height: 37px; color: #536780;
  font-weight: 620; font-size: .82rem;
}
.stTabs [data-baseweb="tab"]:hover { color: #1E40AF; background: rgba(37, 99, 235, .06); }
.stTabs [aria-selected="true"] {
  color: #1D4ED8 !important; background: #FFFFFF;
  box-shadow: 0 3px 10px rgba(30, 58, 95, .10), inset 0 0 0 1px rgba(37, 99, 235, .16);
}
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"] { display: none; }
[data-testid="stTabs"] [role="tablist"] {
  gap: 4px; background: #EEF2F7; border: 1px solid var(--pf-line);
  border-radius: 14px; padding: 5px; margin-bottom: 14px;
}
[data-testid="stTab"] {
  border-radius: 10px; padding: 8px 13px; color: #536780; font-weight: 620; font-size: .82rem;
  transition: background .15s ease, color .15s ease, box-shadow .15s ease;
}
[data-testid="stTab"]:hover { color: #1E40AF; background: rgba(37, 99, 235, .06); }
[data-testid="stTab"][aria-selected="true"] {
  color: #1D4ED8 !important; background: #FFFFFF;
  box-shadow: 0 3px 10px rgba(30, 58, 95, .10), inset 0 0 0 1px rgba(37, 99, 235, .16);
}
[data-testid="stTabs"] .react-aria-SelectionIndicator { display: none; }
.stButton > button, .stDownloadButton > button {
  border-radius: 10px; border: 1px solid rgba(71, 85, 105, .20);
  background: #FFFFFF; color: #24364B; font-weight: 620;
  transition: transform .15s ease, border-color .15s ease, box-shadow .15s ease, background .15s ease;
}
.stButton > button:hover, .stDownloadButton > button:hover {
  border-color: rgba(37, 99, 235, .45); background: #F5F9FF;
  box-shadow: 0 4px 14px rgba(30, 58, 95, .08); transform: translateY(-1px);
}
.stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {
  border: 1px solid rgba(37, 99, 235, .28);
  background: linear-gradient(135deg, #0E7490 0%, #1D4ED8 56%, #6D28D9 100%);
  color: white; box-shadow: 0 8px 20px rgba(37, 99, 235, .20);
}
.stButton > button[kind="primary"]:hover { box-shadow: 0 10px 24px rgba(37, 99, 235, .28); }
.stButton > button p, .stDownloadButton > button p { color: inherit !important; }
.stButton > button[kind="primary"] p, .stDownloadButton > button[kind="primary"] p { color: #FFFFFF !important; }
.stButton > button:disabled { opacity: .5; }
.stTextInput input, .stNumberInput input, .stTextArea textarea,
.stSelectbox [data-baseweb="select"] > div, .stMultiSelect [data-baseweb="select"] > div,
.stFileUploader [data-testid="stFileUploaderDropzone"] {
  background: #FFFFFF !important; color: #1F2F45 !important;
  border-color: rgba(71, 85, 105, .22) !important; border-radius: 10px !important;
}
.stTextInput input:focus, .stNumberInput input:focus { border-color: rgba(37, 99, 235, .55) !important; }
.stRadio [role="radiogroup"] { gap: 4px 0; }
.stExpander { border-color: var(--pf-line) !important; border-radius: 12px !important; background: #FFFFFF !important; }
[data-testid="stDataFrame"] { border: 1px solid var(--pf-line); border-radius: 13px; overflow: hidden; background: #FFFFFF; }
[data-testid="stAlert"] { border-radius: 12px; }
.stCaption, [data-testid="stCaptionContainer"] { color: #71839B !important; }
.small-note { color: #71839B; font-size: 12.5px; }
[data-testid="stSidebar"] .stButton > button { width: 100%; border-radius: 9px; }
[data-testid="stSidebar"] [data-testid="stExpander"] { background: #F8FAFC !important; }
[data-testid="stSidebar"] [data-testid="stSelectbox"] label { color: #536780 !important; }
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
