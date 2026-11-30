"""Updater agent (taxonomy builder). Plain Python, no LLM.

Runs only on review items a human approved. Adds each accepted keyword to the
category the reviewer chose for it, with citations, creates new categories as
"candidate", links provisions, bumps the version and refreshes the search terms.
"""

import re

from pipeline import db, terms


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def _add_citation(cites, cite):
    if not any(c.get("paper_id") == cite["paper_id"] for c in cites):
        cites.append(cite)
    return cites


def apply(item_id):
    """Apply one approved review item to the taxonomy. Returns a list of changes."""
    item = db.row("SELECT * FROM review_items WHERE id = ?", (item_id,))
    if item is None or item["status"] != "approved":
        raise ValueError(f"Review item {item_id} is not approved; the updater only runs on approved items")
    if item["applied"]:
        return []
    paper = db.row("SELECT * FROM papers WHERE id = ?", (item["paper_id"],))
    interp, decision = item["interpretation"], item["decision"]
    cite = {"paper_id": paper["id"], "doi": paper["doi"], "title": paper["title"],
            "review_item": item_id}
    changes = []

    # 1. categories: each accepted keyword goes to its own category, which is existing or a new candidate
    main = decision["category"]
    per_keyword = decision.get("keyword_categories") or {t: main for t in decision["keywords"]}
    raw = [per_keyword.get(t, main) for t in decision["keywords"]] or [main]

    def resolve(cat_id):
        return slug(decision["new_category_name"]) if cat_id == "NEW" else cat_id

    if "NEW" in raw:
        name = decision["new_category_name"]
        new_id = slug(name)
        if db.row("SELECT id FROM categories WHERE id = ?", (new_id,)) is None:
            db.execute("INSERT INTO categories VALUES(?,?,?,?,?,?,?,?)",
                       (new_id, name, decision["new_category_definition"], "candidate",
                        db.dumps([cite]), db.dumps([]), f"review item {item_id}", db.now()))
            changes.append(f"new candidate category '{name}' ({new_id})")
    touched = []
    for cat_id in (resolve(c) for c in raw):
        if cat_id not in touched:
            touched.append(cat_id)
    for cat_id in touched:
        cat = db.row("SELECT * FROM categories WHERE id = ?", (cat_id,))
        if cat is None:
            raise ValueError(f"Category {cat_id} does not exist")
        db.execute("UPDATE categories SET citations = ? WHERE id = ?",
                   (db.dumps(_add_citation(cat["citations"], cite)), cat_id))

    # 2. keywords the reviewer accepted, each with a citation and its quote
    quotes = {k["term"]: k["quote"] for k in interp["keywords"]}
    for term in decision["keywords"]:
        cat_id = resolve(per_keyword.get(term, main))
        kw_cite = dict(cite, quote=quotes.get(term, ""))
        existing = db.row("SELECT * FROM keywords WHERE lower(term) = lower(?) AND category_id = ?",
                          (term, cat_id))
        if existing:
            db.execute("UPDATE keywords SET citations = ? WHERE id = ?",
                       (db.dumps(_add_citation(existing["citations"], kw_cite)), existing["id"]))
            changes.append(f"citation added to keyword '{term}'")
        else:
            db.execute("INSERT INTO keywords(term, category_id, citations, origin, added_at) "
                       "VALUES(?,?,?,?,?)", (term, cat_id, db.dumps([kw_cite]),
                                             f"approved from {paper['id']}", db.now()))
            changes.append(f"keyword '{term}' added under {cat_id}")

    # 3. provision link ("may be relevant", never a finding), on the main category if it got a keyword
    prov = interp.get("provision", "none")
    if prov and prov != "none":
        cat_id = resolve(main) if resolve(main) in touched else touched[0]
        cat = db.row("SELECT * FROM categories WHERE id = ?", (cat_id,))
        provs = cat["provisions"]
        if not any(p["provision"] == prov and p["paper_id"] == paper["id"] for p in provs):
            provs.append({"provision": prov, "paper_id": paper["id"]})
            db.execute("UPDATE categories SET provisions = ? WHERE id = ?", (db.dumps(provs), cat_id))
            changes.append(f"provision link {prov} on {cat_id}")

    # 4. version, rules, search terms
    version = bump_version()
    db.execute("UPDATE review_items SET applied = 1 WHERE id = ?", (item_id,))
    for c in changes:
        db.log("updater", "taxonomy change", paper["id"], c)
    db.log("updater", "version bumped", paper["id"], f"Taxonomy version {version}")
    for problem in validate():
        db.log("updater", "rule check failed", paper["id"], problem)
    terms.refresh()
    return changes


def apply_approved():
    """Apply every approved item not yet applied. Returns the item ids."""
    ids = [r["id"] for r in db.rows("SELECT id FROM review_items WHERE status = 'approved' "
                                    "AND applied = 0 ORDER BY id")]
    for i in ids:
        apply(i)
    return ids


def bump_version():
    version = db.get_setting("taxonomy_version", 1) + 1
    db.set_setting("taxonomy_version", version)
    return version


def validate():
    """Rule: a canonical category needs a definition and at least one citation."""
    problems = []
    for c in db.rows("SELECT * FROM categories WHERE status = 'canonical'"):
        if not (c["definition"] or "").strip():
            problems.append(f"Canonical category {c['id']} has no definition")
        if not c["citations"]:
            problems.append(f"Canonical category {c['id']} has no citation")
    return problems


def promote(cat_id, reviewer):
    """A human promotes a candidate to canonical. The rule is checked first."""
    c = db.row("SELECT * FROM categories WHERE id = ?", (cat_id,))
    if c is None or c["status"] != "candidate":
        raise ValueError(f"{cat_id} is not a candidate category")
    if not (c["definition"] or "").strip() or not c["citations"]:
        raise ValueError("A canonical category needs a definition and at least one citation")
    db.execute("UPDATE categories SET status = 'canonical' WHERE id = ?", (cat_id,))
    version = bump_version()
    db.log("reviewer", "promoted category", detail=f"{cat_id} to canonical by {reviewer or 'anonymous'}")
    db.log("updater", "version bumped", detail=f"Taxonomy version {version}")
    return version
