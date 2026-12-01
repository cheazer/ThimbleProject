"""Human decisions on review items. Every decision is logged.

A paper that passed screening goes straight to the "review" stage, and from there a
researcher approves or rejects it. A paper can also be put in the "saved" stage to come
back to later.
"""

import re

from pipeline import db, updater

_ITEMS = ("SELECT r.*, p.title, p.doi, p.url, p.abstract, p.authors, p.published "
          "FROM review_items r JOIN papers p ON p.id = r.paper_id ")


def pending():
    """Every open item, waiting for review or saved for later."""
    return db.rows(_ITEMS + "WHERE r.status = 'pending' ORDER BY r.id")


def waiting():
    return db.rows(_ITEMS + "WHERE r.status = 'pending' AND r.stage = 'review' ORDER BY r.id")


def saved():
    return db.rows(_ITEMS + "WHERE r.status = 'pending' AND r.stage = 'saved' ORDER BY r.id")


def rejected():
    return db.rows(_ITEMS + "WHERE r.status = 'rejected' ORDER BY r.decided_at DESC, r.id DESC")


def save_for_later(item_id, reviewer=""):
    """Park an open paper. Returns its paper id, or None if it was not open."""
    item = db.row("SELECT * FROM review_items WHERE id = ?", (item_id,))
    if item is None or item["status"] != "pending" or item["stage"] == "saved":
        return None
    db.execute("UPDATE review_items SET stage = 'saved' WHERE id = ?", (item_id,))
    db.log("reviewer", "saved for later", item["paper_id"], f"by {reviewer or 'anonymous'}")
    return item["paper_id"]


def back_to_review(item_id, reviewer=""):
    """Put a saved paper back in the review queue. Returns its paper id, or None."""
    item = db.row("SELECT * FROM review_items WHERE id = ?", (item_id,))
    if item is None or item["status"] != "pending" or item["stage"] != "saved":
        return None
    db.execute("UPDATE review_items SET stage = 'review' WHERE id = ?", (item_id,))
    db.log("reviewer", "moved back to review", item["paper_id"], f"by {reviewer or 'anonymous'}")
    return item["paper_id"]


def reopen(item_id, reviewer=""):
    """Put a rejected paper back in the review queue. Returns its paper id, or None."""
    item = db.row("SELECT * FROM review_items WHERE id = ?", (item_id,))
    if item is None or item["status"] != "rejected":
        return None
    db.execute("UPDATE review_items SET status = 'pending', stage = 'review', decision = NULL, "
               "reviewer = NULL, decided_at = NULL, applied = 0 WHERE id = ?", (item_id,))
    db.log("reviewer", "sent back to review", item["paper_id"],
           f"was rejected by {item['reviewer'] or 'anonymous'}; sent back by {reviewer or 'anonymous'}")
    return item["paper_id"]


def decided():
    return db.rows("SELECT r.*, p.title FROM review_items r JOIN papers p ON p.id = r.paper_id "
                   "WHERE r.status != 'pending' ORDER BY r.decided_at DESC")


def quote_for(term, abstract):
    """The first sentence of the abstract that contains the term, or "" if none does."""
    text = " ".join((abstract or "").split())
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if term.lower() in sentence.lower():
            return sentence
    return ""


def decide(item_id, approve, keywords, category, reviewer, note="",
           new_category_name="", new_category_definition="", keyword_categories=None,
           added_keywords=None):
    """Record a reviewer's decision.

    `keywords` is the list of accepted terms. `category` is the category for all of
    them, unless `keyword_categories` ({term: category id or "NEW"}) puts a term somewhere else.
    `added_keywords` are terms the reviewer typed in themselves. They are stored with the
    sentence of the abstract that contains them, if there is one.
    """
    item = db.row("SELECT * FROM review_items WHERE id = ?", (item_id,))
    if item is None or item["status"] != "pending":
        raise ValueError(f"Review item {item_id} is not pending")
    interp = item["interpretation"]
    proposed_terms = [k["term"] for k in interp["keywords"]]
    unknown = set(keywords) - set(proposed_terms)
    if unknown:
        raise ValueError(f"Only proposed keywords can be approved, not {sorted(unknown)}")
    failed_quotes = [k["term"] for k in interp["keywords"]
                     if k["term"] in keywords and not k["quote_ok"]]
    accepted = list(keywords)
    added = updater.split_terms("\n".join(added_keywords or [])) if approve else []
    if len(added) > updater.MAX_TERMS:
        raise ValueError(f"Add at most {updater.MAX_TERMS} keywords at a time")
    for t in added:
        if len(t) > 80:
            raise ValueError(f"'{t[:30]}...' is too long, a keyword can be at most 80 characters")
        if t.lower() in (p.lower() for p in proposed_terms):
            raise ValueError(f"'{t}' is already one of the proposed keywords, accept it above")
    keywords = accepted + added
    abstract = db.row("SELECT abstract FROM papers WHERE id = ?", (item["paper_id"],))["abstract"]
    new_name = new_category_name or interp["new_category_name"]
    per_keyword = {t: (keyword_categories or {}).get(t, category) for t in keywords} if approve else {}
    if approve:
        known = {c["id"] for c in db.rows("SELECT id FROM categories")}
        for term, cat in per_keyword.items():
            if cat != "NEW" and cat not in known:
                raise ValueError(f"The category for '{term}' does not exist")
        if ("NEW" in per_keyword.values() or (category == "NEW" and not per_keyword)) and not new_name.strip():
            raise ValueError("Give the new category a name")
    decision = {
        "approved": approve,
        "keywords": keywords if approve else [],
        "dropped_keywords": [t for t in proposed_terms if t not in accepted] if approve else proposed_terms,
        "added_keywords": [{"term": t, "quote": quote_for(t, abstract)} for t in added],
        "category": category,
        "category_changed": category != interp["category"],
        "keyword_categories": per_keyword,
        "new_category_name": new_name,
        "new_category_definition": new_category_definition or interp["new_category_definition"],
        "approved_despite_failed_quote": failed_quotes if approve else [],
        "note": note,
    }
    status = "approved" if approve else "rejected"
    db.execute("UPDATE review_items SET status = ?, decision = ?, reviewer = ?, decided_at = ? "
               "WHERE id = ?", (status, db.dumps(decision), reviewer or "anonymous", db.now(), item_id))
    detail = f"by {reviewer or 'anonymous'}; category {category}"
    if approve:
        detail += f"; keywords {keywords or 'none'}"
        if len(set(per_keyword.values())) > 1:
            detail += f"; placed {per_keyword}"
        if added:
            detail += f"; added by reviewer {added}"
        if decision["dropped_keywords"]:
            detail += f"; dropped {decision['dropped_keywords']}"
        if failed_quotes:
            detail += f"; approved despite failed quote check: {failed_quotes}"
    if note:
        detail += f"; note: {note}"
    db.log("reviewer", status, item["paper_id"], detail)
    return decision
