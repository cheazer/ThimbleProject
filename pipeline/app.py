"""Streamlit dashboard. Run from the repo root: streamlit run pipeline/app.py

One page at a time: Overview, Review, Taxonomy, Papers, History. Details sit
inside expanders so each page starts short.
"""

import csv
import html
import io
import os
import re
import sys
import textwrap
from pathlib import Path

import requests
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import db, llm, orchestrator, review, terms, updater  # noqa: E402
from pipeline.extractor import REASONS  # noqa: E402

st.set_page_config(page_title="Addictive design taxonomy", layout="wide")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,500;12..96,700&family=Source+Serif+4:ital,opsz,wght@0,8..60,400;1,8..60,400&display=swap');
:root { --ink:#151B2B; --muted:#5E6A7D; --rule:#D9DEE7; --blue:#2B44C7; --mark:#FFE066; --red:#C0392B; }
h1, h2, h3, .display, [data-testid="stMetricValue"] {
  font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif; letter-spacing: -0.015em; }
.block-container, [data-testid="stMainBlockContainer"] { max-width: 980px; padding-top: 4.6rem; padding-bottom: 5rem; }
.app-title { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 2.1rem; line-height: 1.1; letter-spacing: -0.02em; margin: 0; }
.app-status { color: var(--muted); font-size: .92rem; margin: .4rem 0 1.2rem; }

/* page navigation: a radio styled as underlined tabs */
[data-testid="stRadio"] [role="radiogroup"] { gap: 1.6rem; border-bottom: 1px solid var(--rule); margin-bottom: 1.4rem; }
[data-testid="stRadio"] [role="radiogroup"] label { padding: .2rem 0 .6rem; margin: 0 0 -1px; border-bottom: 2px solid transparent; }
[data-testid="stRadio"] [data-testid="stRadioOption"] > div > div:first-child,
[data-testid="stRadio"] label[data-baseweb="radio"] > div:first-child { display: none; }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) { border-bottom-color: var(--blue); }
[data-testid="stRadio"] [role="radiogroup"] label:has(input:checked) p { font-weight: 700; }

/* next step panel (bordered container; the first selector is for newer Streamlit, the second for older) */
[data-testid="stVerticalBlock"]:has(> [data-testid="stElementContainer"] .next-marker),
[data-testid="stVerticalBlockBorderWrapper"]:has(.next-marker) {
  border: 0; border-left: 4px solid var(--blue); border-radius: 0; background: #fff; padding: .5rem .8rem .6rem 1.2rem; }
.next-title { font-family: "Bricolage Grotesque", "Avenir Next", "Segoe UI", system-ui, sans-serif;
  font-weight: 700; font-size: 1.55rem; line-height: 1.2; letter-spacing: -0.015em; margin-bottom: .3rem; }
.next-body { color: var(--muted); max-width: 60ch; margin-bottom: .6rem; }

/* expanders: flat list rows by default, boxed for review items, dashed for candidates */
[data-testid="stExpander"], [data-testid="stExpander"] details { border-radius: 0; }
[data-testid="stExpander"] { border: 0; border-bottom: 1px solid var(--rule); background: transparent; }
[data-testid="stExpander"] details { border: 0; background: transparent; }
[data-testid="stExpander"] summary { padding: .85rem .2rem; }
[data-testid="stExpander"]:has(.mk-review) { border: 1px solid var(--rule); border-radius: 10px; background: #fff; margin-bottom: .8rem; }
[data-testid="stExpander"]:has(.mk-review) summary { padding: .95rem 1.1rem; }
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
.qnote { margin: 0 0 1rem 1.75rem; font-size: .82rem; color: var(--muted); }
.qnote.bad { color: var(--red); }

/* keywords: plain for the seed taxonomy, highlighted when they came from an approved paper */
.kw { display: inline-block; margin: 0 .35rem .45rem 0; padding: .1rem .55rem; border: 1px solid var(--rule);
  border-radius: 6px; font-size: .88rem; background: #fff; }
.kw-new { background: #FFF1A8; border-color: #EBD25F; }
.muted { color: var(--muted); font-size: .9rem; }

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
</style>
"""


def db_ready():
    """True when demo.db exists and has been seeded. An empty file does not count."""
    if not db.db_path().exists():
        return False
    return db.row("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sources'") is not None


if not db_ready():
    db.reset_and_seed(os.environ.get("FAKE_SITE_URL", "http://localhost:8001"))
SITE = orchestrator.site_url()
START_SITE = "uvicorn fake_site.main:app --port 8001"
PAGES = ["Overview", "Review", "Taxonomy", "Papers", "History"]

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
        text = (f"Collected {len(s['included'])}, skipped {len(s['excluded'])}, "
                f"analysed {len(s['interpreted'])} for you to review.")
        if s["rescreened"]:
            text += f" {len(s['rescreened'])} skipped earlier now match the new keywords."
        flash(text)
    except requests.RequestException as e:
        flash(f"Could not reach a service ({e.__class__.__name__}). Check that the publisher is running "
              "and, if you use a local model, that Ollama is running.", "error")
    st.rerun()


def start_over():
    db.reset_and_seed(SITE)
    if site_post("/admin/reset"):
        flash("Started over. The database is reseeded and the publisher is back at batch 1.")
    st.session_state["goto"] = "Overview"
    st.rerun()


# ---------- data shared by the pages ----------

site = site_get("/admin/status")
papers = db.rows("SELECT * FROM papers ORDER BY added_at")
skipped = db.rows("SELECT * FROM exclusions WHERE active = 1 ORDER BY id")
pending = review.pending()
statuses = [r["status"] for r in db.rows("SELECT status FROM review_items")]
version = db.get_setting("taxonomy_version", 1)
no_match = [e for e in skipped if e["reason"] == "no_match"]
waiting = (site["released"] - len(papers) - len(skipped)) if site else 0

if "page" not in st.session_state:
    st.session_state["page"] = "Overview"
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
                 "You check the evidence and approve or reject, and nothing changes without your approval.")
        st.caption("All data is synthetic. This tool does not decide what is lawful.")

# ---------- header and navigation ----------

st.markdown('<div class="app-title">Addictive design taxonomy</div>', unsafe_allow_html=True)
publisher = f"batch {site['batch']} of {site['max_batch']}" if site else "not running"
st.markdown(f'<div class="app-status">Taxonomy version {version}. Publisher {h(publisher)}. '
            f'AI mode: {h(llm.mode())}.</div>', unsafe_allow_html=True)


def nav_label(p):
    return f"Review ({len(pending)})" if p == "Review" and pending else p


page = st.radio("Page", PAGES, horizontal=True, key="page", format_func=nav_label, label_visibility="collapsed")

if "flash" in st.session_state:
    msg, kind = st.session_state.pop("flash")
    getattr(st, kind)(msg)

# ---------- Overview ----------


def next_step():
    """One panel that says what to do now, with the button for it."""
    actions = []  # (label, key, primary, kind, target); kind is "run" or "go"
    code = None
    if site is None:
        title, body = "The publisher is not running", "Start it in a second terminal, then reload this page."
        code = START_SITE
    elif waiting < 0:
        title = "The publisher and the database are out of sync"
        body = ("The publisher has fewer papers than we already collected, which usually means it was "
                "restarted. Start over to sync them.")
        actions = [("Start over", "hero-reset", True, "run", start_over)]
    elif waiting > 0:
        title = "New papers are waiting on the publisher"
        body = "Fetch them to screen out the unusable ones and get taxonomy suggestions."
        actions = [("Fetch and analyse papers", "hero-fetch", True, "run", fetch_and_analyse)]
    elif pending:
        n = len(pending)
        title = f"{n} paper{'s' if n != 1 else ''} to review"
        body = "Check the evidence behind each suggestion, then approve or reject."
        actions = [("Start reviewing", "hero-review", True, "go", "Review")]
    else:
        title = "Nothing to review right now"
        can_release = site["batch"] < site["max_batch"]
        body = ("Approved keywords widen the search. Fetch again to re-check the "
                f"{len(no_match)} paper{'s' if len(no_match) != 1 else ''} skipped for no match."
                if no_match else "")
        if can_release:
            actions.append(("Release next batch", "hero-release", True, "run", release_batch))
        if no_match:
            actions.append(("Re-check skipped papers", "hero-recheck", not can_release, "run", fetch_and_analyse))
        actions.append(("View taxonomy", "hero-tax", not actions, "go", "Taxonomy"))
        if not can_release:
            actions.append(("Start over", "hero-reset", False, "run", start_over))
            body = (body + " " if body else "") + ("All batches are collected and reviewed. Start over wipes "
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


if page == "Overview":
    next_step()
    st.write("")
    m = st.columns(4)
    m[0].metric("Collected", len(papers))
    m[1].metric("Skipped", len(skipped))
    m[2].metric("Waiting for review", len(pending))
    m[3].metric("Approved", statuses.count("approved"))

    changes = db.rows("SELECT paper_id, detail FROM events WHERE agent = 'updater' AND action = 'taxonomy change' "
                      "ORDER BY id DESC LIMIT 8")
    st.write("")
    if changes:
        with st.expander(f"Recent taxonomy changes ({len(changes)})"):
            for c in changes:
                st.markdown(f"**{md_escape(c['paper_id'])}** {md_escape(c['detail'])}")
    with st.expander("How this demo works"):
        st.markdown(
            "1. The publisher releases papers in batches, like a journal database would.\n"
            "2. The collector screens each paper (duplicates, retractions, language, publisher opt-outs) "
            "and a model suggests a category, keywords and a supporting quote.\n"
            "3. You check each quote against the abstract and approve or reject.\n"
            "4. Approved keywords go into the taxonomy and widen the next search.")

# ---------- Review ----------

cats = db.rows("SELECT id, name FROM categories ORDER BY name")
names = {c["id"]: c["name"] for c in cats}


def review_item(it, expanded):
    interp = it["interpretation"]
    proposed = interp["category"]
    label = (f"New category: {interp['new_category_name']}" if proposed == "NEW" else names.get(proposed, proposed))
    title = f"{md_escape(it['title'])}  :gray[suggests {md_escape(label)}, confidence {interp['confidence']:.2f}]"
    with st.expander(title, expanded=expanded):
        st.markdown('<span class="mk-review"></span>', unsafe_allow_html=True)
        st.caption(f"{it['paper_id']}, DOI {it['doi'] or 'none'}, [open on publisher]({it['url']})")
        st.markdown(f"<span class='muted'>Rule that may be relevant: {h(interp['provision'])}</span>",
                    unsafe_allow_html=True)
        for w in it["warnings"]:
            (st.error if w["level"] == "error" else st.warning)(w["message"])

        with st.form(f"review-{it['id']}"):
            t_evidence, t_summary, t_abstract = st.tabs(["Evidence", "AI summary", "Abstract"])
            ticks = {}
            with t_evidence:
                st.caption("Quotes the AI says support each keyword. Tick the keywords to add.")
                for i, kw in enumerate(interp["keywords"]):
                    ticks[kw["term"]] = st.checkbox(f"**{md_escape(kw['term'])}**", value=kw["quote_ok"],
                                                    key=f"kw-{it['id']}-{i}")
                    quote = h(kw["quote"]) or "(no quote)"
                    if kw["quote_ok"]:
                        shown = f"<mark>{quote}</mark>"
                        note_html = '<div class="qnote">Found word for word in the abstract</div>'
                    else:
                        shown = f'<span class="miss">{quote}</span>'
                        note_html = ('<div class="qnote bad">Not found in the abstract. '
                                     'Check it before approving.</div>')
                    st.markdown(f'<div class="quote">{shown}</div>{note_html}', unsafe_allow_html=True)
                if not interp["keywords"]:
                    st.write("No keywords proposed.")
            with t_summary:
                st.caption("Written by a model, so check it against the abstract.")
                st.write(md_escape(interp["summary"]) or "(no summary)")
            with t_abstract:
                st.caption("Untrusted text from the publisher.")
                st.text(it["abstract"])

            options = (["NEW"] if proposed == "NEW" else []) + [c["id"] for c in cats]
            index = options.index(proposed) if proposed in options else 0
            left, right = st.columns(2)
            category = left.selectbox("Put it under", options, index=index, key=f"cat-{it['id']}",
                                      format_func=lambda x: label if x == "NEW" else names[x])
            note = right.text_input("Note (optional)", key=f"note-{it['id']}")
            new_name = new_def = ""
            if proposed == "NEW":
                new_name = left.text_input("Name for the new category", interp["new_category_name"],
                                           key=f"name-{it['id']}")
                new_def = right.text_input("Definition for the new category", interp["new_category_definition"],
                                           key=f"def-{it['id']}")
            b1, b2, _ = st.columns([1, 1, 4])
            approve = b1.form_submit_button("Approve", type="primary")
            reject = b2.form_submit_button("Reject")
            if approve or reject:
                chosen = [t for t, on in ticks.items() if on]
                try:
                    review.decide(it["id"], bool(approve), chosen, category, reviewer, note, new_name, new_def)
                    if approve:
                        changes = updater.apply(it["id"])
                        flash(f"Approved {it['paper_id']}. Taxonomy changes: " + ("; ".join(changes) or "none"))
                    else:
                        flash(f"Rejected {it['paper_id']}. The taxonomy did not change.", "info")
                except ValueError as e:
                    flash(str(e), "error")
                st.rerun()


if page == "Review":
    if not pending:
        st.markdown("**Nothing to review.** New papers appear here after you fetch them on the Overview page. "
                    "To run the demo again, use Start over there.")
    else:
        st.markdown(f"<span class='muted'>{len(pending)} waiting. Open a paper to see the evidence.</span>",
                    unsafe_allow_html=True)
        for i, it in enumerate(pending):
            review_item(it, expanded=i == 0)

    done = review.decided()
    if done:
        st.write("")
        with st.expander(f"Already reviewed ({len(done)})"):
            st.dataframe([{"Paper": d["paper_id"], "Title": d["title"], "Decision": d["status"],
                           "Reviewer": d["reviewer"], "Keywords added": ", ".join(d["decision"]["keywords"]),
                           "Keywords dropped": ", ".join(d["decision"]["dropped_keywords"]),
                           "Category": d["decision"]["category"], "Note": d["decision"]["note"],
                           "Time": d["decided_at"]} for d in done], hide_index=True)

# ---------- Taxonomy ----------


def cite_text(c):
    return f"{c['paper_id']}: {c['title']}" + (f" (DOI {c['doi']})" if c.get("doi") else "")


def cite_md(c):
    """Seed sources are real papers, so their DOI links work. Demo papers have made-up DOIs."""
    text = f"{md_escape(c['paper_id'])}: {md_escape(c['title'])}"
    if c.get("doi") and not str(c["paper_id"]).startswith("syn-"):
        return f"{text} ([DOI](https://doi.org/{c['doi']}))"
    return text + (f" (DOI {md_escape(c['doi'])})" if c.get("doi") else "")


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
                k["origin"] if k else "", "; ".join(x["paper_id"] for x in k["citations"]) if k else "", sources)])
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
            cited = "; ".join(x["paper_id"] for x in k["citations"])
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
      <span><b>Dashed outline</b> is a candidate category. It was suggested from an approved paper and is
      waiting for a person to promote it in the List tab, where it also has a blue "candidate" tag.</span></div>
    <div class="key-row"><span class="key-sample"><span class="kw kw-new">keyword</span></span>
      <span><b>Highlighted keyword</b> was added from a paper you approved. It also widens the collector's
      search. Highlighted search terms follow the same rule.</span></div>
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

    tab_map, tab_list = st.tabs(["Map", "List"])

    with tab_map:
        if not rows:
            st.write("Nothing matches that search.")
        else:
            o1, o2, _ = st.columns([1, 1, 2])
            show_kw = o1.toggle("Show keywords", value=True, key="map_kw")
            as_tree = o2.toggle("Show as tree", value=False, key="map_tree")
            st.graphviz_chart(taxonomy_dot(rows, show_kw, as_tree))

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
                                + h(", ".join(f"{p['provision']} (from {p['paper_id']})" for p in c["provisions"]))
                                + "</span>", unsafe_allow_html=True)
                t_src, t_kw = st.tabs(["Sources", "Keyword citations"])
                with t_src:
                    for x in c["citations"]:
                        st.markdown("- " + cite_md(x))
                with t_kw:
                    st.dataframe([{"Keyword": k["term"], "Where it came from": k["origin"],
                                   "Cited by": "; ".join(x["paper_id"] for x in k["citations"])} for k in mine],
                                 hide_index=True)
                if candidate and st.button("Promote to canonical", key=f"promote-{c['id']}"):
                    try:
                        v = updater.promote(c["id"], reviewer)
                        flash(f"{c['name']} is now canonical. Taxonomy version {v}.")
                    except ValueError as e:
                        flash(str(e), "error")
                    st.rerun()

    tl = terms.search_terms()
    added = [t for t in tl if t["origin"].startswith("approved")]
    st.write("")
    with st.expander(f"Search terms the collector uses ({len(tl)})"):
        st.write("The collector looks for these in each paper's title and abstract. They are the seed terms plus "
                 "every keyword in the taxonomy, so approved keywords widen the next search.")
        if added:
            st.markdown(keyword_chips((t["term"], True) for t in added), unsafe_allow_html=True)
            st.caption("Highlighted terms were added by approved keywords.")
        st.dataframe([{"Term": t["term"], "Where it came from": t["origin"]} for t in tl], hide_index=True)

    st.markdown(KEY_HTML, unsafe_allow_html=True)

# ---------- Papers ----------

if page == "Papers":
    tab_in, tab_out = st.tabs(["Collected", "Skipped"])
    with tab_in:
        st.markdown(f"<span class='muted'>{len(papers)} collected. Only metadata and the abstract are stored, "
                    "never the full text.</span>", unsafe_allow_html=True)
        f = st.text_input("Filter", placeholder="Filter by title or keyword", label_visibility="collapsed",
                          key="paper_q").strip().lower()
        if not papers:
            st.write("Nothing collected yet. Fetch papers from the Overview page.")
        for p in papers:
            matched = p["matched_terms"] or []
            if f and f not in p["title"].lower() and not any(f in t.lower() for t in matched):
                continue
            with st.expander(f"{md_escape(p['title'])}  :gray[{p['id']}]"):
                authors = ", ".join(p["authors"]) if isinstance(p["authors"], list) else (p["authors"] or "")
                st.caption(f"{authors}, published {p['published']}, DOI {p['doi'] or 'none'}, "
                           f"[open on publisher]({p['url']})")
                if matched:
                    st.markdown(keyword_chips((t, False) for t in matched), unsafe_allow_html=True)
                    st.caption("Search terms found in this paper")
                st.text(p["abstract"])
        rechecked = db.rows("SELECT paper_ref FROM exclusions WHERE active = 0")
        if rechecked:
            st.caption("Skipped at first, then collected after new keywords were approved: "
                       + ", ".join(e["paper_ref"] for e in rechecked))
    with tab_out:
        optout = [e["paper_ref"] for e in skipped if e["reason"] == "tdm_opt_out"]
        if optout:
            st.warning("The publisher has opted out of text and data mining for " + ", ".join(optout)
                       + ". We respected that and stored nothing from those papers.")
        if not skipped:
            st.write("Nothing skipped yet.")
        for reason in sorted({e["reason"] for e in skipped},
                             key=lambda r: -sum(e["reason"] == r for e in skipped)):
            group = [e for e in skipped if e["reason"] == reason]
            with st.expander(f"{REASONS[reason]}  :gray[{len(group)}]"):
                st.dataframe([{"Paper": e["paper_ref"], "Title": e["title"], "Detail": e["detail"]}
                              for e in group], hide_index=True)

# ---------- History ----------

if page == "History":
    who = st.selectbox("Show", ["everyone", "extractor", "interpreter", "reviewer", "updater",
                                "orchestrator", "system"])
    ev = db.rows("SELECT time AS Time, agent AS Who, action AS Action, paper_id AS Paper, detail AS Detail "
                 "FROM events ORDER BY id DESC")
    ev = [e for e in ev if who == "everyone" or e["Who"] == who]
    st.markdown(f"<span class='muted'>{len(ev)} events, newest first.</span>", unsafe_allow_html=True)
    st.dataframe(ev, hide_index=True)
