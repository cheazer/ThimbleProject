"""Extractor agent: finds new papers and screens them with fixed rules.

No LLM here. Every exclusion is stored with its reason.

Publisher text and data mining opt-outs are not applied. In this scenario we are a research
organisation with lawful access, so Article 3 of the DSM Directive (2019/790) lets us mine papers for
scientific research whatever the publisher reserved, and Article 7(1) says a contract cannot take
that right away. Premium papers are collected and screened like any other.
"""

from pipeline import db, terms

YEAR_MIN, YEAR_MAX = 2015, 2026
HIDDEN_REASONS = ("no_match", "not_english")  # not listed or offered for review
SENT_ACTION = "screened paper sent to review"

REASONS = {
    "tdm_opt_out": "TDM opt-out respected",  # only in databases made before opt-outs were dropped
    "duplicate_doi": "Duplicate DOI",
    "out_of_range": f"Published outside {YEAR_MIN} to {YEAR_MAX}",
    "retracted": "Retracted",
    "not_english": "Not in English",
    "no_match": "No match with current search terms",
}


def screen(paper, known_dois, term_list):
    """Apply the screening rules in order.

    Returns (reason, detail) for an exclusion, or (None, matched_terms) to include.
    """
    if paper["doi"] and paper["doi"] in known_dois:
        return "duplicate_doi", f"DOI {paper['doi']} already stored"
    year = int(paper["published"][:4]) if paper["published"][:4].isdigit() else 0
    if not YEAR_MIN <= year <= YEAR_MAX:
        return "out_of_range", f"Published {paper['published'] or 'unknown'}"
    if paper.get("status", "").lower() == "retracted":
        return "retracted", "Publisher marks this paper as retracted"
    if paper.get("language", "").lower() not in ("en", "eng", "english"):
        return "not_english", f"Language {paper.get('language') or 'unknown'}"
    matched = terms.match_terms(paper["title"] + " " + paper["abstract"], term_list)
    if not matched:
        return "no_match", f"Checked {len(term_list)} search terms"
    return None, matched


def _exclude(source_id, ref, reason, detail, doi=""):
    db.execute("INSERT INTO exclusions(source_id, paper_ref, url, doi, title, reason, detail, active, time) "
               "VALUES(?,?,?,?,?,?,?,1,?)",
               (source_id, ref["id"], ref["url"], doi, ref["title"], reason, detail, db.now()))
    db.log("extractor", REASONS[reason], ref["id"], detail)


def _store(source_id, paper, matched, log=True):
    db.execute("INSERT INTO papers VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (paper["id"], source_id, paper["doi"], paper["title"], db.dumps(paper["authors"]),
                paper["published"], paper["language"], paper["license"], paper["collection"],
                paper["url"], paper["abstract"], db.dumps(matched), db.now()))
    if log:
        db.log("extractor", "included", paper["id"], "Matched: " + ", ".join(matched))


def _process(adapter, source_id, ref, term_list, known_dois):
    """Fetch and screen one ref. Returns (included, reason)."""
    paper = adapter.fetch(ref)
    reason, result = screen(paper, known_dois, term_list)
    if reason:
        _exclude(source_id, ref, reason, result, paper["doi"])
        return False, reason
    _store(source_id, paper, [t["term"] for t in result])
    known_dois.add(paper["doi"])
    return True, None


def run(adapter, source_id="fake_site"):
    """One extractor pass over a source. Returns a summary dict."""
    term_list = terms.search_terms()
    known_dois = {r["doi"] for r in db.rows("SELECT doi FROM papers")}
    seen = {r["id"] for r in db.rows("SELECT id FROM papers")}
    seen |= {r["paper_ref"] for r in db.rows("SELECT paper_ref FROM exclusions")}
    summary = {"included": [], "excluded": [], "rescreened": []}

    # 1. Papers excluded only for "no match" get another chance when the terms grow. Papers an
    #    older version left out for an opt-out are collected now.
    for ex in db.rows("SELECT * FROM exclusions WHERE reason IN ('no_match', 'tdm_opt_out') AND active = 1 "
                      "AND source_id = ?", (source_id,)):
        ref = {"id": ex["paper_ref"], "url": ex["url"], "title": ex["title"]}
        paper = adapter.fetch(ref)
        reason, result = screen(paper, known_dois, term_list)
        if reason is None:
            db.execute("UPDATE exclusions SET active = 0 WHERE id = ?", (ex["id"],))
            if ex["reason"] == "no_match":
                db.log("extractor", "re-screened", ref["id"],
                       "Now matches new search terms: " + ", ".join(t["term"] for t in result))
            _store(source_id, paper, [t["term"] for t in result])
            known_dois.add(paper["doi"])
            summary["included"].append(ref["id"])
            if ex["reason"] == "no_match":
                summary["rescreened"].append(ref["id"])
        elif ex["reason"] == "tdm_opt_out":
            db.execute("UPDATE exclusions SET active = 0 WHERE id = ?", (ex["id"],))
            _exclude(source_id, ref, reason, result, paper["doi"])
            summary["excluded"].append((ref["id"], reason))

    # 2. New papers since the cursor.
    cursor = db.get_setting(f"cursor:{source_id}", "")
    refs = adapter.list_new(cursor)
    db.log("extractor", "listed", detail=f"{len(refs)} new refs since cursor '{cursor or 'start'}', "
                                         f"{len(term_list)} search terms")
    for ref in refs:
        if ref["id"] not in seen:
            included, reason = _process(adapter, source_id, ref, term_list, known_dois)
            if included:
                summary["included"].append(ref["id"])
            else:
                summary["excluded"].append((ref["id"], reason))
        cursor = max(cursor, ref["posted"])
        db.set_setting(f"cursor:{source_id}", cursor)
    return summary


def include_anyway(adapter, paper_ref, reviewer, source_id="fake_site"):
    """Collect a paper that screening left out, because a person wants it reviewed.

    Papers left out for no match or not being in English are not offered. Returns the reason the
    paper had been left out. Nothing changes if the fetch fails.
    """
    ex = db.row("SELECT * FROM exclusions WHERE paper_ref = ? AND source_id = ? AND active = 1",
                (paper_ref, source_id))
    if ex is None or ex["reason"] in HIDDEN_REASONS:
        raise ValueError(f"{paper_ref} is not a paper that can be sent to review")
    if db.row("SELECT id FROM papers WHERE id = ?", (paper_ref,)):
        raise ValueError(f"{paper_ref} is already collected")
    paper = adapter.fetch({"id": ex["paper_ref"], "url": ex["url"], "title": ex["title"]})
    matched = [t["term"] for t in terms.match_terms(paper["title"] + " " + paper["abstract"], terms.search_terms())]
    _store(source_id, paper, matched, log=False)
    db.execute("UPDATE exclusions SET active = 0 WHERE id = ?", (ex["id"],))
    db.log("reviewer", SENT_ACTION, paper_ref,
           f"Left out by screening ({REASONS[ex['reason']]}): {ex['detail']}. "
           f"Sent to review by {reviewer or 'anonymous'}")
    return ex["reason"]
