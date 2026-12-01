"""Streamlit dashboard. Run from the repo root: streamlit run pipeline/app.py

ThistleSearch. One page at a time: Home, Waiting for review,
Saved for later, Rejected papers, All papers, Taxonomy, History. Details sit inside expanders so
each page starts short.
"""

import csv
import html
import io
import os
import re
import sqlite3
import sys
import textwrap
from urllib.parse import quote as url_quote, urlencode
from pathlib import Path

import requests
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import cite, db, llm, orchestrator, review, terms, updater  # noqa: E402
from pipeline.extractor import HIDDEN_REASONS, REASONS  # noqa: E402

st.set_page_config(page_title="ThistleSearch", page_icon="\U0001F4C4", layout="wide")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;12..96,700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;1,8..60,400&display=swap');
:root { --ink:#151B2B; --muted:#5E6A7D; --rule:#D9DEE7; --blue:#2B44C7; --mark:#FFE066; --red:#C0392B; }
h1, h2, h3, .display, [data-testid="stMetricValue"] {
  font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif; letter-spacing: -0.015em; }
.block-container, [data-testid="stMainBlockContainer"] { max-width: 1180px; padding-top: 4.6rem; padding-bottom: 5rem; }
.app-title { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 2.1rem; line-height: 1.1; letter-spacing: -0.02em; margin: 0; }
.app-status { color: var(--muted); font-size: .92rem; margin: .4rem 0 1.2rem; }

/* page navigation: a radio styled as underlined tabs (only the one with key "page") */
.st-key-page [data-testid="stRadio"] [role="radiogroup"] { gap: 1.5rem; border-bottom: 1px solid var(--rule); margin-bottom: 1.4rem; flex-wrap: wrap; }
.st-key-page [data-testid="stRadio"] [role="radiogroup"] label { padding: .2rem 0 .6rem; margin: 0 0 -1px; border-bottom: 2px solid transparent; }
.st-key-page [data-testid="stRadio"] [data-testid="stRadioOption"] > div > div:first-child,
.st-key-page [data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child { display: none; }
.st-key-page [data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) { border-bottom-color: var(--blue); }
.st-key-page [data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p { font-weight: 700; }
.st-key-page [data-testid="stRadioGroup"] > div p::after { vertical-align: 1px; }

/* next step panel (bordered container; the first selector is for newer Streamlit, the second for older) */
[data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .next-marker),
[data-testid="stVerticalBlockBorderWrapper"]:has(.next-marker) {
  border: 0; border-left: 4px solid var(--blue); border-radius: 0; background: #fff; padding: .5rem .8rem .6rem 1.2rem; }
.next-title { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 1.55rem; line-height: 1.2; letter-spacing: -0.015em; margin-bottom: .3rem; }
.next-body { color: var(--muted); max-width: 60ch; margin-bottom: .6rem; }

/* expanders: flat list rows by default, dashed for candidates */
[data-testid="stExpander"], [data-testid="stExpander"] details { border-radius: 0; }
[data-testid="stExpander"] { border: 0; border-bottom: 1px solid var(--rule); background: transparent; }
[data-testid="stExpander"] details { border: 0; background: transparent; }
[data-testid="stExpander"] summary { padding: .85rem .2rem; }
[data-testid="stExpander"]:has(.mk-candidate) { border: 1px dashed var(--blue); border-radius: 10px; background: #fff; margin: .5rem 0; }
[data-testid="stExpander"]:has(.mk-candidate) summary { padding: .85rem 1.1rem; }
[data-testid="stForm"] { border: 0; padding: 0; }
.stButton > button, [data-testid="stFormSubmitButton"] > button, [data-testid="stDownloadButton"] > button { border-radius: 6px; }

/* evidence: a verified quote is highlighted like marked-up text, a missing one is underlined in red */
.quote { font-family: "Source Serif 4", Georgia, "Times New Roman", serif; font-size: 1.04rem; line-height: 1.65;
  margin: 0 0 .15rem 1.75rem; max-width: 62ch; }
.quote mark { background: linear-gradient(transparent 36%, var(--mark) 36%, var(--mark) 90%, transparent 90%);
  color: inherit; padding: 0 .08em; }
.quote .miss { text-decoration: underline wavy var(--red); text-underline-offset: 4px; }
.quote:last-child { margin-bottom: .8rem; }
.qnote { margin: 0 0 1rem 1.75rem; font-size: .82rem; color: var(--muted); }
.qnote.bad { color: var(--red); }

/* keywords: plain for the seed taxonomy, highlighted when they came from an approved paper */
.kw { display: inline-block; margin: 0 .35rem .45rem 0; padding: .1rem .55rem; border: 1px solid var(--rule);
  border-radius: 6px; font-size: .88rem; background: #fff; }
.kw-new { background: #FFF1A8; border-color: #EBD25F; }
.muted { color: var(--muted); font-size: .9rem; }

/* windows and cards: white bordered blocks (the first selector is for newer Streamlit, the second for older) */
[data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .mk-window),
[data-testid="stVerticalBlockBorderWrapper"]:has(.mk-window) {
  background: #fff; border: 1px solid var(--rule); border-radius: 10px; padding: 1.1rem 1.25rem 1.2rem; }
[data-testid="stElementContainer"]:has(> [data-testid="stMarkdown"] .mk-window) { display: none; }
[data-testid="stColumn"]:has(.mk-sticky) { position: sticky; top: 4.2rem; align-self: flex-start; }
.paper-title { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 1.25rem; line-height: 1.25; letter-spacing: -0.01em; margin: 0 0 .25rem; }
.paper-abstract { font-family: "Source Serif 4", Georgia, "Times New Roman", serif; font-size: 1.04rem;
  line-height: 1.7; margin: .6rem 0 .4rem; }
.paper-abstract mark { background: linear-gradient(transparent 36%, var(--mark) 36%, var(--mark) 90%, transparent 90%);
  color: inherit; padding: 0 .08em; }
.card-label { font-weight: 600; margin-bottom: .1rem; }
.card-number { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 2.6rem; line-height: 1.1; letter-spacing: -0.02em; }
.card-caption { color: var(--muted); font-size: .88rem; margin: .1rem 0 .7rem; min-height: 2.4em; }
.dot { display: inline-block; width: .6rem; height: .6rem; border-radius: 50%; background: var(--red);
  margin-left: .5rem; vertical-align: 1px; }

/* accept / reject choice for each keyword: two small pills */
[class*="st-key-dec-"] [role="radiogroup"] { gap: .35rem; justify-content: flex-end; flex-wrap: nowrap; }
[class*="st-key-dec-"] [data-testid="stRadioOption"] > div > div:first-child,
[class*="st-key-dec-"] label[data-baseweb="radio"] > div:first-child { display: none; }
[class*="st-key-dec-"] [role="radiogroup"] label { border: 1px solid var(--rule); border-radius: 6px;
  padding: .1rem .75rem; background: #fff; margin: 0; }
[class*="st-key-dec-"] [role="radiogroup"] > div:nth-child(1) label:has(input:checked) { border-color: var(--blue); background: #EEF1FF; }
[class*="st-key-dec-"] [role="radiogroup"] > div:nth-child(2) label:has(input:checked) { border-color: var(--red); background: #FBEDEB; }
[class*="st-key-dec-"] [role="radiogroup"] label:has(input:checked) p { font-weight: 700; }

/* key at the bottom of the taxonomy page */
.key { margin-top: 2.4rem; }
.key-title { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 1.1rem; margin-bottom: .8rem; }
.key-grid { display: grid; grid-template-columns: 1fr 1fr; gap: .9rem 2.2rem; }
@media (max-width: 760px) { .key-grid { grid-template-columns: 1fr; } }
.key-row { display: flex; gap: .9rem; align-items: flex-start; font-size: .9rem; line-height: 1.45; }
.key-sample { flex: 0 0 4.2rem; display: flex; align-items: center; min-height: 1.6rem; }
.key-sample .kw { margin: 0; }
.key-box { display: inline-block; width: 3.2rem; height: 1.3rem; border: 1.6px solid var(--blue);
  border-radius: 6px; background: #fff; }
.key-box.dashed { border-style: dashed; }
.key-box.root { background: var(--ink); border-color: var(--ink); }
.key-line { display: inline-block; width: 3.2rem; border-top: 2px solid var(--blue); }
.key-line.dashed { border-top-style: dashed; }

/* History filter: one choice from a few, shown as pills */
.st-key-hist_who [role="radiogroup"] { gap: .4rem; flex-wrap: wrap; }
.st-key-hist_who [data-testid="stRadioOption"] > div > div:first-child,
.st-key-hist_who label[data-baseweb="radio"] > div:first-child { display: none; }
.st-key-hist_who [role="radiogroup"] label { border: 1px solid var(--rule); border-radius: 6px;
  padding: .15rem .9rem; background: #fff; margin: 0; }
.st-key-hist_who [role="radiogroup"] label:has(input:checked) { border-color: var(--blue); background: #EEF1FF; }
.st-key-hist_who [role="radiogroup"] label:has(input:checked) p { font-weight: 700; }

/* taxonomy chart: every term with the papers that cite it right next to it */
.tx { border-top: 1px solid var(--rule); }
.tx-head, .tx-row { display: grid; grid-template-columns: minmax(11rem, 2fr) 5fr; gap: 0 1.6rem;
  padding: .75rem .6rem; border-bottom: 1px solid var(--rule); border-left: 3px solid transparent; }
.tx-head { color: var(--muted); font-size: .85rem; font-weight: 600; padding-top: .55rem; padding-bottom: .55rem; }
.tx-cat { background: #fff; border-left-color: var(--blue); margin-top: .9rem; }
.tx-head + .tx-cat { margin-top: 0; }
.tx-cat.candidate { border-left-style: dashed; }
.tx-cat-name { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 1.05rem; letter-spacing: -0.01em; }
.tx-tag { color: var(--blue); font-size: .85rem; margin-left: .6rem; }
.tx-term .kw { margin: 0; }
.tx-cite { font-size: .88rem; line-height: 1.5; margin: 0 0 .45rem; max-width: 80ch; }
.tx-cite:last-child { margin-bottom: 0; }
.tx-id { color: var(--blue); font-weight: 600; margin-right: .45rem; }
.tx-quote { font-family: "Source Serif 4", Georgia, "Times New Roman", serif; font-size: .95rem; line-height: 1.55;
  margin: .1rem 0 0 .2rem; padding-left: .7rem; border-left: 2px solid var(--mark); }
@media (max-width: 760px) { .tx-head { display: none; } .tx-head, .tx-row { grid-template-columns: 1fr; gap: .4rem 0; } }
</style>
"""


def db_ready():
    """True when demo.db exists and has been seeded. An empty file does not count."""
    if not db.db_path().exists():
        return False
    try:
        return db.row("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sources'") is not None
    except sqlite3.Error:
        return False  # not a database, so seed again and report the real error if that fails too


DB_HELP = ("Close anything else that is using the demo (another Streamlit window, reset_demo.py), then press "
           "Start over. If it keeps failing, stop Streamlit, delete pipeline/demo.db and start it again.")


def problem(e):
    """A readable message for an error in an action. Validation errors are already readable."""
    if isinstance(e, ValueError):
        return str(e)
    if isinstance(e, (sqlite3.Error, OSError)):
        return f"The database could not be used ({e.__class__.__name__}: {e}). {DB_HELP}"
    return f"Something went wrong ({e.__class__.__name__}: {e})."


try:
    if not db_ready():
        db.reset_and_seed(os.environ.get("FAKE_SITE_URL", "http://localhost:8001"))
    db.init_db()  # adds columns that an older demo.db is missing
except (sqlite3.Error, OSError) as e:
    st.error(problem(e))
    st.stop()
SITE = orchestrator.site_url()
START_SITE = "uvicorn fake_site.main:app --port 8001"
PAGES = ["Home", "Waiting for review", "Saved for later", "Rejected papers", "All papers", "Taxonomy", "History"]

st.markdown(CSS, unsafe_allow_html=True)


def md_escape(text):
    """Paper text is untrusted: show it as plain text, not markdown."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|>~:$])", r"\\\1", text or "")


def h(text):
    return html.escape(str(text if text is not None else ""))


def keyword_chips(items):
    """items: (term, is_new) pairs. Terms can come from a model, so they are escaped."""
    return "".join(f'<span class="kw{" kw-new" if new else ""}">{h(t)}</span>' for t, new in items)


def csv_safe(value):
    """Stop spreadsheet programs from running a cell that starts like a formula."""
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def flash(msg, kind="success"):
    st.session_state["flash"] = (msg, kind)


def site_get(path):
    try:
        return requests.get(f"{SITE}{path}", timeout=3).json()
    except (requests.RequestException, ValueError):
        return None


def site_post(path):
    try:
        return requests.post(f"{SITE}{path}", timeout=5).json()
    except (requests.RequestException, ValueError):
        flash(f"The publisher is not running at {SITE}. Start it in a second terminal: {START_SITE}", "error")
        return None


def go_to(page):
    st.session_state["page"] = page


def window_marker(extra=""):
    """An empty element that CSS uses to style the bordered container it sits in."""
    st.markdown(f'<span class="mk-window {extra}"></span>', unsafe_allow_html=True)


def show_flash():
    if "flash" in st.session_state:
        msg, kind = st.session_state.pop("flash")
        getattr(st, kind)(msg)


# ---------- actions (each ends with a rerun so the page shows the new state) ----------

def release_batch():
    r = site_post("/admin/advance")
    if r:
        flash(f"Released batch {r['batch']} of {r['max_batch']}. Fetch and analyse papers to collect it.")
    st.rerun()


def fetch_and_analyse():
    try:
        with st.spinner("Fetching and analysing. A local model can take a minute per paper."):
            s = orchestrator.run_pipeline()
        n = len(s["included"])
        left_out = len([x for x in s["excluded"] if x[1] not in HIDDEN_REASONS])
        text = f"{n} paper{'s' if n != 1 else ''} to review"
        text += f", {left_out} saved for later." if left_out else "."
        if s["rescreened"]:
            text += f" {len(s['rescreened'])} saved earlier now match the new keywords."
        flash(text)
    except requests.RequestException as e:
        flash(f"Could not reach a service ({e.__class__.__name__}). Check that the publisher is running "
              "and, if you use a local model, that Ollama is running.", "error")
    except Exception as e:  # shown on the page so a demo does not end on a traceback
        flash(problem(e), "error")
    st.rerun()


def start_over():
    try:
        db.reset_and_seed(SITE)
    except (sqlite3.Error, OSError) as e:
        flash(problem(e), "error")
        st.rerun()
    if site_post("/admin/reset"):
        flash("Started over. The database is reseeded and the publisher is back at batch 1.")
    st.session_state["goto"] = "Home"
    st.rerun()


def save_one(item_id):
    paper_id = review.save_for_later(item_id, reviewer)
    flash(f"Saved {md_escape(cite.label(paper_id))} for later." if paper_id else "That paper is no longer open.",
          "success" if paper_id else "info")
    st.rerun()


def restore_one(item_id):
    paper_id = review.back_to_review(item_id, reviewer)
    flash(f"{md_escape(cite.label(paper_id))} is back in the review queue." if paper_id else "That paper is no longer saved.",
          "success" if paper_id else "info")
    st.rerun()


def reopen_one(item_id):
    paper_id = review.reopen(item_id, reviewer)
    flash(f"{md_escape(cite.label(paper_id))} is back in the review queue." if paper_id else "That paper is not rejected any more.",
          "success" if paper_id else "info")
    st.rerun()


def send_screened(paper_ref):
    try:
        with st.spinner("Collecting the paper and analysing it. A local model can take a minute."):
            reason = orchestrator.send_screened_to_review(paper_ref, reviewer)
        flash(f"{md_escape(cite.label(paper_ref))} is in Waiting for review. Screening had left it out: {REASONS[reason]}.")
    except requests.RequestException as e:
        flash(f"Could not reach the publisher ({e.__class__.__name__}). Check that it is running.", "error")
    except Exception as e:  # shown on the page so a demo does not end on a traceback
        flash(md_escape(problem(e)), "error")
    st.rerun()


def move_in_queue(delta):
    st.session_state["rv_pos"] = st.session_state.get("rv_pos", 0) + delta


# ---------- data shared by the pages ----------

site = site_get("/admin/status")
try:
    papers = db.rows("SELECT * FROM papers ORDER BY added_at")
    skipped = db.rows("SELECT * FROM exclusions WHERE active = 1 ORDER BY id")
    waiting_items = review.waiting()
    saved_items = review.saved()
    rejected_items = review.rejected()
    version = db.get_setting("taxonomy_version", 1)
except sqlite3.Error as e:  # missing or damaged tables: offer the reset instead of a traceback
    show_flash()
    st.error(problem(e))
    if st.button("Start over", key="db-reset", type="primary"):
        start_over()
    st.stop()
CITES = cite.citations(papers)


def paper_label(paper_id):
    """What people see for a paper: its author-date citation. Ids from other sources stay as they are."""
    return CITES.get(paper_id) or str(paper_id)


def show_origin(origin):
    """Keyword origins are stored as 'approved from <paper id>'. Show the citation instead."""
    return re.sub(r"(approved|added by hand) from ([^\s(]+)",
                  lambda m: f"{m.group(1)} from {paper_label(m.group(2))}", str(origin or ""))


no_match = [e for e in skipped if e["reason"] == "no_match"]
listed = [e for e in skipped if e["reason"] not in HIDDEN_REASONS]  # what Saved for later shows
unfetched = (site["released"] - len(papers) - len(skipped)) if site else 0

if "page" not in st.session_state:
    st.session_state["page"] = "Home"
if "goto" in st.session_state:  # a page change asked for by an action, applied before the page selector is drawn
    st.session_state["page"] = st.session_state.pop("goto")

# ---------- sidebar ----------

with st.sidebar:
    reviewer = st.text_input("Your name", value=st.session_state.get("reviewer", "reviewer 1"),
                             help="Saved with every decision you make.")
    st.session_state["reviewer"] = reviewer
    with st.expander("Demo controls"):
        if st.button("Release next batch", key="ctl-release",
                     disabled=not site or site["batch"] >= site["max_batch"]):
            release_batch()
        if st.button("Fetch and analyse papers", key="ctl-fetch", disabled=site is None):
            fetch_and_analyse()
        if st.button("Start over", key="ctl-reset"):
            start_over()
        st.caption("Start over wipes the database and rewinds the publisher to batch 1.")
    with st.expander("About this demo"):
        st.write("Agents collect new papers and suggest changes to a taxonomy of addictive design. "
                 "You check the evidence for each keyword, and nothing changes without your approval.")
        st.caption("All data is synthetic. This tool does not decide what is lawful.")

# ---------- header and navigation ----------

st.markdown('<div class="app-title">ThistleSearch</div>', unsafe_allow_html=True)
publisher = f"batch {site['batch']} of {site['max_batch']}" if site else "not running"
# Counts on the tabs are added with CSS. Putting them in the radio labels changes the widget's
# identity on every decision, and the browser then forgets which tab is selected.
PILL = ('.st-key-page [data-testid="stRadioGroup"] > div:nth-child({i}) p::after {{ content: "{n}"; display: inline-block; '
        'min-width: 1.2rem; padding: 0 .4rem; margin-left: .45rem; border-radius: 999px; font-size: .72rem; '
        'font-weight: 700; line-height: 1.2rem; text-align: center; color: {fg}; background: {bg}; }}')
count_css = ""
if waiting_items:
    count_css += PILL.format(i=PAGES.index("Waiting for review") + 1, n=len(waiting_items), fg="#fff", bg="#C0392B")
count_css = f"<style>{count_css}</style>" if count_css else ""
st.markdown(f'<div class="app-status">Taxonomy version {version}. Publisher {h(publisher)}. '
            f'AI mode: {h(llm.mode())}.</div>{count_css}', unsafe_allow_html=True)

page = st.radio("Page", PAGES, horizontal=True, key="page", label_visibility="collapsed")

show_flash()

# ---------- Home ----------


def next_step():
    """One panel that says what to do now, with the button for it."""
    actions = []  # (label, key, primary, kind, target); kind is "run" or "go"
    code = None
    if site is None:
        title, body = "The publisher is not running", "Start it in a second terminal, then reload this page."
        code = START_SITE
    elif unfetched < 0:
        title = "The publisher and the database are out of sync"
        body = ("The publisher has fewer papers than we already collected, which usually means it was "
                "restarted. Start over to sync them.")
        actions = [("Start over", "hero-reset", True, "run", start_over)]
    elif unfetched > 0:
        title = "Papers are waiting on the publisher"
        body = "Fetch them to screen out the unusable ones and get taxonomy suggestions."
        actions = [("Fetch and analyse papers", "hero-fetch", True, "run", fetch_and_analyse)]
    elif waiting_items:
        n = len(waiting_items)
        title = f"{n} paper{'s' if n != 1 else ''} to review"
        body = "Go through them one at a time and check the evidence behind each keyword."
        actions = [("Start reviewing", "hero-review", True, "go", "Waiting for review")]
    else:
        title = "Nothing to review right now"
        can_release = site["batch"] < site["max_batch"]
        body = ("Approved keywords widen the search. Fetch again to re-check papers that did not match before."
                if no_match else "")
        if can_release:
            actions.append(("Release next batch", "hero-release", True, "run", release_batch))
        if no_match:
            actions.append(("Re-check earlier papers", "hero-recheck", not can_release, "run", fetch_and_analyse))
        actions.append(("View taxonomy", "hero-tax", not actions, "go", "Taxonomy"))
        if not can_release:
            actions.append(("Start over", "hero-reset", False, "run", start_over))
            body = (body + " " if body else "") + ("All batches are collected and nothing is waiting for review. Start over wipes "
                                                    "the database and rewinds the publisher to batch 1, so you "
                                                    "can run the demo again.")

    with st.container(border=True):
        st.markdown(f'<div class="next-marker"></div><div class="next-title">{h(title)}</div>'
                    f'<div class="next-body">{h(body)}</div>', unsafe_allow_html=True)
        if code:
            st.code(code, language="bash")
        cols = st.columns([2] * len(actions) + [max(1, 7 - 2 * len(actions))]) if actions else []
        for col, (label, key, primary, kind, target) in zip(cols, actions):
            kwargs = dict(key=key, type="primary" if primary else "secondary")
            if kind == "go":
                col.button(label, on_click=go_to, args=(target,), **kwargs)
            elif col.button(label, **kwargs):
                target()


def category_card(col, title, count, caption, target, key, notify=False):
    with col, st.container(border=True):
        dot = '<span class="dot" title="Papers are waiting for review"></span>' if notify and count else ""
        window_marker()
        st.markdown(f'<div class="card-label">{h(title)}{dot}</div>'
                    f'<div class="card-number">{count}</div><div class="card-caption">{h(caption)}</div>',
                    unsafe_allow_html=True)
        st.button("Open", key=key, on_click=go_to, args=(target,))


if page == "Home":
    next_step()
    st.write("")
    cards = st.columns(2)
    category_card(cards[0], "Waiting for review", len(waiting_items), "In your review queue.",
                  "Waiting for review", "card-waiting", notify=True)
    category_card(cards[1], "Saved for later", len(listed) + len(saved_items),
                  "Set aside by you or left out by screening.",
                  "Saved for later", "card-saved")

    changes = db.rows("SELECT paper_id, detail FROM events WHERE agent = 'updater' AND action = 'taxonomy change' "
                      "ORDER BY id DESC LIMIT 8")
    st.write("")
    if changes:
        with st.expander(f"Recent taxonomy changes ({len(changes)})"):
            for c in changes:
                st.markdown(f"**{md_escape(paper_label(c['paper_id']))}** {md_escape(c['detail'])}")
    with st.expander("How this demo works"):
        st.markdown(
            "1. The publisher releases papers in batches, like a journal database would.\n"
            "2. The collector screens each paper (duplicates, retractions, language, date, search terms) "
            "and a model suggests a category, keywords and a supporting quote. Papers that pass go "
            "straight to Waiting for review, and the rest are saved for later with the reason.\n"
            "3. You go through the papers one at a time. For each keyword you check the quote, accept or "
            "reject it, and choose its category.\n"
            "4. Accepted keywords go into the taxonomy and widen the next search.")

# ---------- shared by the paper pages ----------


def suggestion(it):
    interp = it["interpretation"]
    if interp["category"] == "NEW":
        return f"New category: {interp['new_category_name']}"
    return names.get(interp["category"], interp["category"])


def meta_line(it):
    authors = ", ".join(it["authors"]) if isinstance(it.get("authors"), list) else (it.get("authors") or "")
    parts = []
    if authors:
        parts.append(authors)
    if it.get("published"):
        parts.append(f"published {it['published']}")
    parts.append(f"DOI {it['doi'] or 'none'}")
    return f"{md_escape(paper_label(it['paper_id']))}. " + ", ".join(parts)


cats = db.rows("SELECT id, name FROM categories ORDER BY name")
names = {c["id"]: c["name"] for c in cats}

# ---------- Waiting for review ----------


def safe_url(url):
    return url if str(url or "").startswith(("http://", "https://")) else ""


def highlighted(text, quotes):
    """The abstract as HTML, with each quote that appears in it word for word marked. The text is escaped."""
    text = " ".join((text or "").split())
    spans = []
    for q in quotes:
        q = " ".join((q or "").split())
        at = text.find(q) if q else -1
        if at >= 0:
            spans.append((at, at + len(q)))
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    out, pos = [], 0
    for a, b in merged:
        out.append(h(text[pos:a]) + "<mark>" + h(text[a:b]) + "</mark>")
        pos = b
    out.append(h(text[pos:]))
    return "".join(out)


def pick_main(placed, proposed):
    """The category used for the paper as a whole: the AI's pick if a keyword went there, else the most common."""
    if not placed or proposed in placed.values():
        return proposed
    return max(set(placed.values()), key=list(placed.values()).count)


def review_window(it):
    """Left window: everything about the AI's suggestion, with a decision for each keyword."""
    interp = it["interpretation"]
    proposed = interp["category"]
    label = suggestion(it)
    with st.container(border=True):
        window_marker()
        st.markdown(f'<div class="paper-title">{h(it["title"])}</div>', unsafe_allow_html=True)
        st.markdown(f"<span class='muted'>The AI suggests {h(label)}, confidence {interp['confidence']:.2f}. "
                    f"Rule that may be relevant: {h(interp['provision'])}.</span>", unsafe_allow_html=True)
        for w in it["warnings"]:
            (st.error if w["level"] == "error" else st.warning)(w["message"])

        options = (["NEW"] if proposed == "NEW" else []) + [c["id"] for c in cats]
        index = options.index(proposed) if proposed in options else 0

        def option_name(x):
            return label if x == "NEW" else names[x]

        with st.form(f"review-{it['id']}"):
            t_evidence, t_summary = st.tabs(["Evidence", "AI summary"])
            decisions, placed = {}, {}
            with t_evidence:
                st.caption("For each keyword, check the quote, accept or reject it, and choose its category.")
                for i, kw in enumerate(interp["keywords"]):
                    name_col, choice_col = st.columns([2, 3])
                    name_col.markdown(f"**{md_escape(kw['term'])}**")
                    decisions[kw["term"]] = choice_col.radio(
                        "Decision", ["Accept", "Reject"], index=0 if kw["quote_ok"] else 1, horizontal=True,
                        key=f"dec-{it['id']}-{i}", label_visibility="collapsed")
                    quote = h(kw["quote"]) or "(no quote)"
                    if kw["quote_ok"]:
                        shown = f"<mark>{quote}</mark>"
                        note_html = ""
                    else:
                        shown = f'<span class="miss">{quote}</span>'
                        note_html = ('<div class="qnote bad">Not found in the abstract. '
                                     'Check it before accepting.</div>')
                    st.markdown(f'<div class="quote">{shown}</div>{note_html}', unsafe_allow_html=True)
                    placed[kw["term"]] = st.selectbox("Category for this keyword", options, index=index,
                                                      key=f"cat-{it['id']}-{i}", format_func=option_name)
                    st.write("")
                if not interp["keywords"]:
                    st.write("No keywords proposed.")
                st.markdown("**Add your own keyword**")
                st.caption("Missing one? Type it here, and separate several with commas or new lines. "
                           "Each is saved with the sentence of the abstract that contains it.")
                mine = st.text_area("Keywords to add", height=68, key=f"mine-{it['id']}")
                mine_cat = st.selectbox("Category for the keywords you add", options, index=index,
                                        key=f"minecat-{it['id']}", format_func=option_name)
            with t_summary:
                st.caption("This model can make mistakes, use summary with caution")
                st.write(md_escape(interp["summary"]) or "(no summary)")

            note = st.text_input("Note (optional)", key=f"note-{it['id']}")
            new_name = new_def = ""
            if proposed == "NEW":
                st.caption("A new category is only created if you put a keyword under it.")
                new_name = st.text_input("Name for the new category", interp["new_category_name"],
                                         key=f"name-{it['id']}")
                new_def = st.text_input("Definition for the new category", interp["new_category_definition"],
                                        key=f"def-{it['id']}")
            b1, b2, b3 = st.columns([1, 1, 1.6])
            approve = b1.form_submit_button("Approve", type="primary")
            reject = b2.form_submit_button("Reject")
            save = b3.form_submit_button("Save for later")
            st.caption("Approve to add the accepted keywords to the taxonomy, reject to discard paper")
            if save:
                save_one(it["id"])
            if approve or reject:
                accepted = [t for t, d in decisions.items() if d == "Accept"]
                where = {t: placed[t] for t in accepted}
                added = updater.split_terms(mine) if approve else []
                where.update({t: mine_cat for t in added})
                try:
                    if approve and not accepted and not added:
                        raise ValueError("Accept at least one keyword, add your own, or reject the paper.")
                    review.decide(it["id"], bool(approve), accepted if approve else [],
                                  pick_main(where, proposed), reviewer, note, new_name, new_def,
                                  keyword_categories=where, added_keywords=added)
                    if approve:
                        changes = updater.apply(it["id"])
                        flash(f"Approved {md_escape(cite.label(it['paper_id']))}. Taxonomy changes: " + ("; ".join(changes) or "none"))
                    else:
                        flash(f"Rejected {md_escape(cite.label(it['paper_id']))}. The taxonomy did not change.", "info")
                except (ValueError, sqlite3.Error, OSError) as e:
                    flash(problem(e), "error")
                st.rerun()


def paper_card(it):
    """Right card: the paper itself, to read beside the evidence."""
    interp = it["interpretation"]
    quotes = [k["quote"] for k in interp["keywords"] if k["quote_ok"]]
    with st.container(border=True):
        window_marker("mk-sticky")
        t_abstract, t_page = st.tabs(["Abstract", "Publisher page"])
        with t_abstract:
            st.markdown(f'<div class="paper-title">{h(it["title"])}</div>', unsafe_allow_html=True)
            st.caption(meta_line(it))
            st.markdown(f'<div class="paper-abstract">{highlighted(it["abstract"], quotes)}</div>',
                        unsafe_allow_html=True)
        with t_page:
            url = safe_url(it["url"])
            # the publisher marks these quotes in the abstract (the demo publisher does; others ignore it)
            shown_url = url + ("&" if "?" in url else "?") + urlencode([("highlight", q) for q in quotes[:10]]) \
                if url and quotes else url
            if site is None:
                st.info("The publisher is not running, so its page cannot be shown here.")
            elif url.startswith(SITE + "/"):
                st.iframe(shown_url, height=560)
            elif url:
                st.markdown(f"[Open the paper on the publisher's site]({shown_url})")
            else:
                st.write("No link for this paper.")
            if url:
                st.caption(f"[Open in a new tab]({shown_url})")


if page == "Waiting for review":
    if not waiting_items:
        st.markdown("**Nothing waiting for review.**")
        st.markdown("<span class='muted'>Papers show up here after you fetch them on Home. "
                    "To run the demo again, use Start over on Home.</span>", unsafe_allow_html=True)
    else:
        total = len(waiting_items)
        pos = min(max(st.session_state.get("rv_pos", 0), 0), total - 1)
        st.session_state["rv_pos"] = pos
        it = waiting_items[pos]
        bar = st.columns([3, 1.6, 1.3, 3])
        bar[0].markdown(f"<span class='muted'>Paper {pos + 1} of {total} in your queue.</span>",
                        unsafe_allow_html=True)
        bar[1].button("Previous", key="rv-prev", on_click=move_in_queue, args=(-1,), disabled=pos == 0)
        bar[2].button("Next", key="rv-next", on_click=move_in_queue, args=(1,), disabled=pos == total - 1)
        left, right = st.columns([11, 9], gap="large")
        with left:
            review_window(it)
        with right:
            paper_card(it)

    done = review.decided()
    if done:
        st.write("")

        def placed_text(d):
            dec = d["decision"]
            where = dec.get("keyword_categories") or {t: dec["category"] for t in dec["keywords"]}
            mine_terms = {a["term"] for a in dec.get("added_keywords") or []}
            return ", ".join(f"{t} ({dec['new_category_name'] if c == 'NEW' else names.get(c, c)}"
                             f"{'; added by reviewer' if t in mine_terms else ''})"
                             for t, c in where.items())

        with st.expander(f"Already reviewed ({len(done)})"):
            st.dataframe([{"Paper": paper_label(d["paper_id"]), "Title": d["title"], "Decision": d["status"],
                           "Reviewer": d["reviewer"], "Keywords accepted (category)": placed_text(d),
                           "Keywords rejected": ", ".join(d["decision"]["dropped_keywords"]),
                           "Note": d["decision"]["note"], "Time": d["decided_at"]} for d in done],
                         hide_index=True)

# ---------- Taxonomy ----------


def cite_text(c):
    return f"{paper_label(c['paper_id'])}: {c['title']}" + (f" (DOI {c['doi']})" if c.get("doi") else "")


def cite_md(c):
    """Seed sources are real papers, so their DOI links work. Demo papers have made-up DOIs."""
    text = f"{md_escape(paper_label(c['paper_id']))}: {md_escape(c['title'])}"
    if c.get("doi") and not str(c["paper_id"]).startswith("syn-"):
        return f"{text} ([DOI](https://doi.org/{c['doi']}))"
    return text + (f" (DOI {md_escape(c['doi'])})" if c.get("doi") else "")


def one_line(text, limit=None):
    """Untrusted text on a single line, so a blank line in it cannot end the HTML block it sits in."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit - 1] + "…" if limit and len(text) > limit else text


def chart_cite(c):
    """One citation in the chart: paper id, title, DOI link and the quote when there is one. All untrusted."""
    pid = str(c.get("paper_id", ""))
    out = f'<span class="tx-id">{h(one_line(paper_label(pid)))}</span>{h(one_line(c.get("title")))}'
    doi = one_line(c.get("doi"))
    if doi and pid.startswith("syn-"):
        out += f' <span class="muted">(DOI {h(doi)})</span>'
    elif doi:
        out += f' <a href="https://doi.org/{h(url_quote(doi, safe="/"))}" target="_blank" rel="noopener noreferrer">DOI</a>'
    q = one_line(c.get("quote"), 300)
    if q:
        out += f'<div class="tx-quote">\u201c{h(q)}\u201d</div>'
    return f'<div class="tx-cite">{out}</div>'


def taxonomy_chart_html(rows):
    """A chart of the taxonomy: a band for each category, then its keywords, each with its citations alongside."""
    out = ['<div class="tx"><div class="tx-head"><div>Term</div><div>Cited by</div></div>']
    for c, mine in rows:
        candidate = c["status"] == "candidate"
        tag = '<span class="tx-tag">candidate</span>' if candidate else ""
        count = f'{len(mine)} keyword{"s" if len(mine) != 1 else ""}'
        sources = "".join(chart_cite(x) for x in c["citations"]) or '<span class="muted">No sources yet</span>'
        cls = "tx-row tx-cat candidate" if candidate else "tx-row tx-cat"
        out.append(f'<div class="{cls}"><div><span class="tx-cat-name">{h(one_line(c["name"]))}</span>{tag}'
                   f'<div class="muted">{count}</div></div><div>{sources}</div></div>')
        for k in mine:
            empty = "Seed taxonomy" if k["origin"] == "seed taxonomy" else "No citation"
            cites = "".join(chart_cite(x) for x in k["citations"]) or f'<span class="muted">{empty}</span>'
            chip = keyword_chips([(one_line(k["term"]), k["origin"] != "seed taxonomy")])
            out.append(f'<div class="tx-row tx-term"><div>{chip}</div><div>{cites}</div></div>')
    out.append("</div>")
    return "".join(out)


def taxonomy_csv(all_cats, all_kws):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["category_id", "category", "status", "definition", "keyword", "keyword_origin",
                "keyword_cited_by", "category_sources"])
    for c in all_cats:
        sources = "; ".join(cite_text(x) for x in c["citations"])
        mine = [k for k in all_kws if k["category_id"] == c["id"]] or [None]
        for k in mine:
            w.writerow([csv_safe(v) for v in (
                c["id"], c["name"], c["status"], c["definition"], k["term"] if k else "",
                show_origin(k["origin"]) if k else "",
                "; ".join(paper_label(x["paper_id"]) for x in k["citations"]) if k else "", sources)])
    return "\ufeff" + buf.getvalue()


def dot_label(text, width=None, limit=160):
    """Make model-written text safe inside a quoted Graphviz string, wrapped onto lines of `width`."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    lines = textwrap.wrap(text, width) if width else [text]
    return "\\n".join(l.replace("\\", "\\\\").replace('"', '\\"') for l in lines) or " "


def taxonomy_dot(rows, show_keywords=True, as_tree=False):
    """A map of the taxonomy: root, then categories, then keywords. Ids are made up here, never taken from data."""
    if as_tree:
        graph, wrap, gap = "rankdir=LR, ranksep=0.5, nodesep=0.05, splines=curved", 26, 3
    else:
        graph, wrap, gap = "layout=twopi, root=root, ranksep=1.1, overlap=false, splines=true", 18, 1
    out = ['digraph taxonomy {',
           f'  graph [{graph}, bgcolor="transparent", pad=0.2];',
           '  node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=12, color="#D9DEE7", '
           'fillcolor="#FFFFFF", fontcolor="#151B2B", margin="0.12,0.05"];',
           '  edge [arrowhead=none, color="#B8C0CE", penwidth=1.2];',
           f'  root [label="Addictive design\\nversion {int(version)}", fillcolor="#151B2B", '
           'color="#151B2B", fontcolor="#FFFFFF", fontname="Helvetica-Bold", fontsize=15, margin="0.2,0.1"];']
    for i, (c, mine) in enumerate(rows):
        candidate = c["status"] == "candidate"
        style = "rounded,dashed,filled" if candidate else "rounded,filled"
        label = f'{dot_label(c["name"], wrap)}\\n{len(mine)} keyword{"s" if len(mine) != 1 else ""}'
        tip = dot_label(c["definition"] or "No definition yet", limit=300)
        out.append(f'  c{i} [label="{label}", tooltip="{tip}", style="{style}", color="#2B44C7", penwidth=1.6, '
                   'fontname="Helvetica-Bold", fontsize=14];')
        out.append(f'  root -> c{i} [color="#2B44C7", penwidth=1.6, minlen={gap}{", style=dashed" if candidate else ""}];')
        if not show_keywords:
            continue
        for j, k in enumerate(mine):
            new = k["origin"] != "seed taxonomy"
            cited = "; ".join(paper_label(x["paper_id"]) for x in k["citations"])
            tip = dot_label(f"Cited by {cited}" if cited else "Seed taxonomy", limit=200)
            colours = ', fillcolor="#FFF1A8", color="#EBD25F"' if new else ""
            out.append(f'  k{i}_{j} [label="{dot_label(k["term"], 24)}", tooltip="{tip}"{colours}];')
            out.append(f'  c{i} -> k{i}_{j};')
    out.append("}")
    return "\n".join(out)

KEY_HTML = """
<div class="key">
  <div class="key-title">Key</div>
  <div class="key-grid">
    <div class="key-row"><span class="key-sample"><span class="key-box"></span></span>
      <span><b>Solid outline</b> is a canonical category. It is part of the starting (seed) taxonomy or a person
      has promoted it.</span></div>
    <div class="key-row"><span class="key-sample"><span class="key-box dashed"></span></span>
      <span><b>Dashed outline</b> is a candidate category. It was suggested from an approved paper or by a
      person, and is waiting for a person to promote it in the List tab, where it also has a blue "candidate" tag.</span></div>
    <div class="key-row"><span class="key-sample"><span class="kw kw-new">keyword</span></span>
      <span><b>Highlighted keyword</b> was added from a paper you approved or added by hand. It also
      widens the collector's search. Highlighted search terms follow the same rule.</span></div>
    <div class="key-row"><span class="key-sample"><span class="kw">keyword</span></span>
      <span><b>Plain keyword</b> comes from the starting (seed) taxonomy.</span></div>
    <div class="key-row"><span class="key-sample"><span class="key-line dashed"></span></span>
      <span><b>Dashed line</b> on the map links the centre to a candidate category. Solid lines link
      canonical categories.</span></div>
    <div class="key-row"><span class="key-sample"><span class="key-box root"></span></span>
      <span><b>Dark box</b> at the centre of the map is the whole taxonomy and its version number. The number
      on each category is how many keywords it has.</span></div>
  </div>
  <div class="muted" style="margin-top:.9rem">On the map, hover over a category for its definition or over a
  keyword for the papers that cited it.</div>
</div>
"""


if page == "Taxonomy":
    all_cats = db.rows("SELECT * FROM categories ORDER BY CASE status WHEN 'candidate' THEN 0 ELSE 1 END, "
                       "created_at, name")
    all_kws = db.rows("SELECT * FROM keywords ORDER BY id")
    for p in updater.validate():
        st.error(p)

    left, right = st.columns([3, 1])
    q = left.text_input("Search", placeholder="Search categories and keywords", label_visibility="collapsed",
                        key="tax_q").strip().lower()
    right.download_button("Download as CSV", taxonomy_csv(all_cats, all_kws), file_name=f"taxonomy_v{version}.csv",
                          mime="text/csv", key="tax_csv")

    rows = []
    for c in all_cats:
        mine = [k for k in all_kws if k["category_id"] == c["id"]]
        if q and q not in (c["name"] + " " + (c["definition"] or "")).lower() \
                and not any(q in k["term"].lower() for k in mine):
            continue
        rows.append((c, mine))

    tab_map, tab_chart, tab_list, tab_edit = st.tabs(["Map", "Chart", "List", "Edit"])

    with tab_map:
        if not rows:
            st.write("Nothing matches that search.")
        else:
            o1, o2, _ = st.columns([1, 1, 2])
            show_kw = o1.toggle("Show keywords", value=True, key="map_kw")
            as_tree = o2.toggle("Show as tree", value=False, key="map_tree")
            st.graphviz_chart(taxonomy_dot(rows, show_kw, as_tree))

    with tab_chart:
        if not rows:
            st.write("Nothing matches that search.")
        else:
            st.markdown(taxonomy_chart_html(rows), unsafe_allow_html=True)

    with tab_list:
        if not rows:
            st.write("Nothing matches that search.")
        for c, mine in rows:
            candidate = c["status"] == "candidate"
            tag = "  :blue[candidate]" if candidate else ""
            with st.expander(f"{md_escape(c['name'])}  :gray[{len(mine)} keywords]{tag}",
                             expanded=bool(q) or candidate):
                if candidate:
                    st.markdown('<span class="mk-candidate"></span>', unsafe_allow_html=True)
                    st.caption("Suggested from a paper. It becomes canonical when a person promotes it.")
                st.write(md_escape(c["definition"]) if c["definition"] else ":red[No definition yet]")
                st.markdown(keyword_chips((k["term"], k["origin"] != "seed taxonomy") for k in mine),
                            unsafe_allow_html=True)
                if c["provisions"]:
                    st.markdown("<span class='muted'>Rules that may be relevant (for legal review): "
                                + h(", ".join(f"{p['provision']} (from {paper_label(p['paper_id'])})" for p in c["provisions"]))
                                + "</span>", unsafe_allow_html=True)
                t_src, t_kw = st.tabs(["Sources", "Keyword citations"])
                with t_src:
                    for x in c["citations"]:
                        st.markdown("- " + cite_md(x))
                with t_kw:
                    st.dataframe([{"Keyword": k["term"], "Where it came from": show_origin(k["origin"]),
                                   "Cited by": "; ".join(paper_label(x["paper_id"]) for x in k["citations"])} for k in mine],
                                 hide_index=True)
                if candidate and st.button("Promote to canonical", key=f"promote-{c['id']}"):
                    try:
                        v = updater.promote(c["id"], reviewer)
                        flash(f"{c['name']} is now canonical. Taxonomy version {v}.")
                    except (ValueError, sqlite3.Error, OSError) as e:
                        flash(problem(e), "error")
                    st.rerun()

    with tab_edit:
        n = st.session_state.setdefault("edit_n", 0)  # new widget keys after a save, so the boxes empty again
        cat_names = {c["id"]: c["name"] for c in all_cats}
        cat_label = {c["id"]: c["name"] + (" (suggested)" if c["status"] == "candidate" else "") for c in all_cats}

        # a slot that is always there, so the sections below keep their place (and stay open) when a message comes and goes
        result_slot = st.empty()
        if "edit_flash" in st.session_state:
            msg, kind = st.session_state.pop("edit_flash")
            getattr(result_slot, kind)(msg)

        def edit_done(ok, message):
            """Show the result on the next run. A saved edit empties the boxes, a failed one keeps them."""
            st.session_state["edit_flash"] = (message, "success" if ok else "error")
            if ok:
                st.session_state["edit_n"] = n + 1
            st.rerun()

        with st.expander("Add keywords"):
            st.caption("Add one keyword or several, separated by commas. They are added to the category you pick, "
                       "and the collector starts searching for them.")
            with st.form(f"ed-add-{n}"):
                add_cat = st.selectbox("Category", list(cat_label), format_func=cat_label.get, index=None,
                                       placeholder="Choose a category", key=f"ed-add-cat-{n}")
                add_text = st.text_input("Keywords", placeholder="for example: streak counter, surprise bonus",
                                         key=f"ed-add-kw-{n}")
                add_src = st.text_input("Source or reason (optional)", max_chars=200, key=f"ed-add-src-{n}")
                add_go = st.form_submit_button("Add keywords")
            if add_go:
                try:
                    done, v = updater.add_keywords(add_text, add_cat, reviewer, add_src)
                    edit_done(True, f"Added {len(done)} keyword{'s' if len(done) != 1 else ''} to "
                                    f"{md_escape(cat_names[add_cat])}. Taxonomy version {v}.")
                except (ValueError, sqlite3.Error, OSError) as e:
                    edit_done(False, md_escape(problem(e)))

        with st.expander("Suggest a new category"):
            st.caption("A new category starts as a suggestion (dashed on the map, with a blue candidate tag). "
                       "A person still has to promote it in the List tab before it counts as canonical.")
            with st.form(f"ed-cat-{n}"):
                cat_name = st.text_input("Category name", max_chars=80, key=f"ed-cat-name-{n}")
                cat_def = st.text_area("Definition", height=100, max_chars=600, key=f"ed-cat-def-{n}",
                                       placeholder="One or two sentences on what belongs in this category")
                cat_text = st.text_area("Keywords", height=100, key=f"ed-cat-kw-{n}",
                                        placeholder="One per line, or separated by commas")
                cat_src = st.text_input("Source or reason (optional)", max_chars=200, key=f"ed-cat-src-{n}")
                cat_go = st.form_submit_button("Suggest category")
            if cat_go:
                try:
                    new_id, v = updater.suggest_category(cat_name, cat_def, cat_text, reviewer, cat_src)
                    edit_done(True, f"Suggested the category {md_escape(' '.join(cat_name.split()))}. "
                                    f"Taxonomy version {v}.")
                except (ValueError, sqlite3.Error, OSError) as e:
                    edit_done(False, md_escape(problem(e)))

        with st.expander("Remove keywords"):
            kw_label = {k["id"]: f"{k['term']}  ({cat_names.get(k['category_id'], k['category_id'])})"
                        for k in all_kws}
            picked = st.multiselect("Keywords to remove", list(kw_label), format_func=kw_label.get,
                                    placeholder="Search for a keyword", key=f"ed-rm-{n}")
            st.caption("A removed keyword also leaves the collector's search terms. Every change is logged in History.")
            if st.button("Remove selected keywords", disabled=not picked, key=f"ed-rm-go-{n}"):
                try:
                    gone, v = updater.remove_keywords(picked, reviewer)
                    edit_done(True, f"Removed {len(gone)} keyword{'s' if len(gone) != 1 else ''}. "
                                    f"Taxonomy version {v}.")
                except (ValueError, sqlite3.Error, OSError) as e:
                    edit_done(False, md_escape(problem(e)))
            for c in all_cats:
                if c["status"] == "candidate" and not any(k["category_id"] == c["id"] for k in all_kws):
                    st.write(f"{md_escape(c['name'])} is a suggested category with no keywords left.")
                    if st.button("Remove this suggested category", key=f"ed-rmcat-{c['id']}"):
                        try:
                            v = updater.remove_empty_category(c["id"], reviewer)
                            edit_done(True, f"Removed {md_escape(c['name'])}. Taxonomy version {v}.")
                        except (ValueError, sqlite3.Error, OSError) as e:
                            edit_done(False, md_escape(problem(e)))

    tl = terms.search_terms()
    added = [t for t in tl if t["origin"].startswith(("approved", "added by hand"))]
    st.write("")
    with st.expander(f"Search terms the collector uses ({len(tl)})"):
        st.write("The collector looks for these in each paper's title and abstract. They are the seed terms plus "
                 "every keyword in the taxonomy, so new keywords widen the next search and removed ones narrow it.")
        if added:
            st.markdown(keyword_chips((t["term"], True) for t in added), unsafe_allow_html=True)
            st.caption("Highlighted terms came from approved papers or were added by hand.")
        st.dataframe([{"Term": t["term"], "Where it came from": show_origin(t["origin"])} for t in tl], hide_index=True)

    st.markdown(KEY_HTML, unsafe_allow_html=True)

# ---------- Saved for later ----------

if page == "Saved for later":
    st.markdown(f"<span class='muted'>{len(saved_items) + len(listed)} saved for later: {len(saved_items)} you "
                f"set aside and {len(listed)} left out by screening, each with its reason. Send any of them "
                "to review if you want a closer look.</span>", unsafe_allow_html=True)
    if saved_items:
        st.markdown("**Set aside by you**")
        for it in saved_items:
            with st.container(border=True):
                window_marker()
                st.markdown(f'<div class="paper-title">{h(it["title"])}</div>', unsafe_allow_html=True)
                st.caption(meta_line(it))
                st.markdown(f"<span class='muted'>The AI suggests {h(suggestion(it))}.</span>",
                            unsafe_allow_html=True)
                with st.expander("Abstract"):
                    st.caption("Untrusted text from the publisher.")
                    st.text(it["abstract"])
                if st.button("Move back to review", key=f"back-{it['id']}"):
                    restore_one(it["id"])
        st.write("")
    if listed:
        st.markdown("**Left out by screening**")
    if not listed and not saved_items:
        st.write("Nothing saved for later yet.")
    for reason in sorted({e["reason"] for e in listed},
                         key=lambda r: -sum(e["reason"] == r for e in listed)):
        group = [e for e in listed if e["reason"] == reason]
        with st.expander(f"{REASONS[reason]}  :gray[{len(group)}]", expanded=True):
            for e in group:
                with st.container(border=True):
                    window_marker()
                    st.markdown(f'<div class="paper-title">{h(e["title"])}</div>', unsafe_allow_html=True)
                    st.caption(md_escape(e["detail"]))
                    if st.button("Send to review", key=f"screened-{e['paper_ref']}"):
                        send_screened(e["paper_ref"])

# ---------- Rejected papers ----------

if page == "Rejected papers":
    if not rejected_items:
        st.markdown("**No rejected papers.**")
        st.markdown("<span class='muted'>Papers you reject in Waiting for review show up here.</span>",
                    unsafe_allow_html=True)
    else:
        st.markdown(f"<span class='muted'>{len(rejected_items)} rejected. None of their keywords went into "
                    "the taxonomy.</span>", unsafe_allow_html=True)
        for it in rejected_items:
            note = (it["decision"] or {}).get("note", "")
            with st.container(border=True):
                window_marker()
                st.markdown(f'<div class="paper-title">{h(it["title"])}</div>', unsafe_allow_html=True)
                st.caption(meta_line(it))
                st.markdown(f"<span class='muted'>Rejected by {h(it['reviewer'])} on {h(it['decided_at'])}. "
                            f"The AI had suggested {h(suggestion(it))}.</span>", unsafe_allow_html=True)
                if note:
                    st.markdown(f"<span class='muted'>Note: {h(note)}</span>", unsafe_allow_html=True)
                with st.expander("Abstract"):
                    st.caption("Untrusted text from the publisher.")
                    st.text(it["abstract"])
                if st.button("Send back to review", key=f"reopen-{it['id']}"):
                    reopen_one(it["id"])

# ---------- All papers ----------

if page == "All papers":
    where_is = {}
    for r in db.rows("SELECT paper_id, status, stage FROM review_items"):
        where_is[r["paper_id"]] = (r["status"] if r["status"] != "pending"
                                   else {"saved": "saved for later"}.get(r["stage"], "waiting for review"))
    st.markdown(f"<span class='muted'>{len(papers)} collected. Only metadata and the abstract are stored, "
                "never the full text.</span>", unsafe_allow_html=True)
    f = st.text_input("Filter", placeholder="Filter by title or keyword", label_visibility="collapsed",
                      key="paper_q").strip().lower()
    if not papers:
        st.write("Nothing collected yet. Fetch papers from Home.")
    for p in papers:
        matched = p["matched_terms"] or []
        if f and f not in p["title"].lower() and not any(f in t.lower() for t in matched):
            continue
        with st.expander(f"{md_escape(p['title'])}  :gray[{md_escape(paper_label(p['id']))}, {where_is.get(p['id'], 'collected')}]"):
            authors = ", ".join(p["authors"]) if isinstance(p["authors"], list) else (p["authors"] or "")
            st.caption(f"{authors}, published {p['published']}, DOI {p['doi'] or 'none'}, "
                       f"[open on publisher]({safe_url(p['url'])})")
            if matched:
                st.markdown(keyword_chips((t, False) for t in matched), unsafe_allow_html=True)
                st.caption("Search terms found in this paper")
            st.text(p["abstract"])
    rechecked = db.rows("SELECT paper_ref FROM exclusions WHERE active = 0 AND reason = 'no_match'")
    if rechecked:
        st.caption("Saved for later at first, then collected after new keywords were approved: "
                   + ", ".join(paper_label(e["paper_ref"]) for e in rechecked))

# ---------- History ----------

if page == "History":
    # Seven internal names became three kinds: a person, the AI model, or the app doing its own steps.
    WHO = {"reviewer": "Reviewer", "interpreter": "AI model"}
    who = st.radio("Show", ["All", "Reviewer", "AI model", "App"], horizontal=True, key="hist_who")
    st.caption("Reviewer: a person's decisions and edits. AI model: the model's keyword suggestions. "
               "App: everything the app does by itself, such as collecting and screening papers, "
               "applying approved changes and resetting the demo.")
    left_out_titles = {e["paper_ref"]: e["title"] for e in db.rows("SELECT paper_ref, title FROM exclusions")}

    def history_paper(pid):
        """A citation for a collected paper, the title for one screening left out."""
        return paper_label(pid) if pid in CITES else left_out_titles.get(pid, pid or "")

    ev = [{"Time": e["time"], "Who": WHO.get(e["agent"], "App"), "Action": e["action"],
           "Paper": history_paper(e["paper_id"]), "Detail": e["detail"]}
          for e in db.rows("SELECT * FROM events ORDER BY id DESC")]
    ev = [e for e in ev if who == "All" or e["Who"] == who]
    st.markdown(f"<span class='muted'>{len(ev)} events, newest first.</span>", unsafe_allow_html=True)
    st.dataframe(ev, hide_index=True)
