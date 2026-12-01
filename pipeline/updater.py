"""Updater agent (taxonomy builder). Plain Python, no LLM.

Runs only on review items a human approved. Adds each accepted keyword to the
category the reviewer chose for it, with citations, creates new categories as
"candidate", links provisions, bumps the version and refreshes the search terms.

A person can also edit the taxonomy by hand: add keywords, suggest a new category
(it starts as a candidate, like one suggested from a paper) and remove keywords.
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
    by_reviewer = {a["term"] for a in decision.get("added_keywords") or []}
    quotes.update({a["term"]: a["quote"] for a in decision.get("added_keywords") or []})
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
                                             f"{'added by hand' if term in by_reviewer else 'approved'} "
                                             f"from {paper['id']}", db.now()))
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


# ---------- edits by hand ----------

MAX_TERMS = 20


def split_terms(text):
    """Keywords typed in one box: separated by commas or new lines, trimmed, each one once."""
    out, seen = [], set()
    for part in re.split(r"[,\n]+", text or ""):
        term = " ".join(part.split())
        if term and term.lower() not in seen:
            seen.add(term.lower())
            out.append(term)
    return out


def _manual_cite(reviewer, source):
    """Keywords added by hand cite the person, and the source they gave if any."""
    title = f"Added by {reviewer or 'anonymous'}"
    source = " ".join((source or "").split())[:200]
    return {"paper_id": "manual", "doi": "", "title": title + (f": {source}" if source else "")}


def _new_terms(text):
    """The keywords in the text, checked. Nothing is added unless every one passes."""
    items = split_terms(text)
    if not items:
        raise ValueError("Type at least one keyword")
    if len(items) > MAX_TERMS:
        raise ValueError(f"Add at most {MAX_TERMS} keywords at a time")
    for t in items:
        if len(t) > 80:
            raise ValueError(f"'{t[:30]}...' is too long, a keyword can be at most 80 characters")
        hit = db.row("SELECT c.name FROM keywords k JOIN categories c ON c.id = k.category_id "
                     "WHERE lower(k.term) = lower(?)", (t,))
        if hit:
            raise ValueError(f"'{t}' is already in the taxonomy, under {hit['name']}")
    return items


def _insert_keywords(items, category_id, cite):
    for t in items:
        db.execute("INSERT INTO keywords(term, category_id, citations, origin, added_at) VALUES(?,?,?,?,?)",
                   (t, category_id, db.dumps([cite]), "added by hand", db.now()))


def add_keywords(text, category_id, reviewer, source=""):
    """A person adds keywords to an existing category. Returns the terms added and the new version."""
    if db.row("SELECT id FROM categories WHERE id = ?", (category_id,)) is None:
        raise ValueError("Pick a category")
    items = _new_terms(text)
    _insert_keywords(items, category_id, _manual_cite(reviewer, source))
    version = bump_version()
    db.log("reviewer", "added keywords", detail=f"{', '.join(items)} under {category_id} by {reviewer or 'anonymous'}")
    db.log("updater", "version bumped", detail=f"Taxonomy version {version}")
    terms.refresh()
    return items, version


def suggest_category(name, definition, text, reviewer, source=""):
    """A person suggests a new category with its first keywords. It starts as a candidate, so it
    still has to be promoted. Returns the category id and the new version."""
    name = " ".join((name or "").split())
    definition = " ".join((definition or "").split())
    cat_id = slug(name)
    if not name or not cat_id:
        raise ValueError("Give the category a name, using letters or numbers")
    if len(name) > 80:
        raise ValueError("A category name can be at most 80 characters")
    if not definition:
        raise ValueError("Add a short definition, a category needs one before it can be promoted")
    if len(definition) > 600:
        raise ValueError("A definition can be at most 600 characters")
    if db.row("SELECT id FROM categories WHERE id = ? OR lower(name) = lower(?)", (cat_id, name)):
        raise ValueError("There is already a category with that name")
    items = _new_terms(text)
    cite = _manual_cite(reviewer, source)
    db.execute("INSERT INTO categories VALUES(?,?,?,?,?,?,?,?)",
               (cat_id, name, definition, "candidate", db.dumps([cite]), db.dumps([]),
                f"suggested by {reviewer or 'anonymous'}", db.now()))
    _insert_keywords(items, cat_id, cite)
    version = bump_version()
    db.log("reviewer", "suggested category", detail=f"{name} ({cat_id}) with {', '.join(items)} "
                                                    f"by {reviewer or 'anonymous'}")
    db.log("updater", "version bumped", detail=f"Taxonomy version {version}")
    terms.refresh()
    return cat_id, version


def remove_keywords(ids, reviewer):
    """A person removes keywords. They also leave the search terms. Returns the terms and the new version."""
    found = [k for k in (db.row("SELECT * FROM keywords WHERE id = ?", (int(i),)) for i in ids) if k]
    if not found:
        raise ValueError("Pick at least one keyword to remove")
    for k in found:
        db.execute("DELETE FROM keywords WHERE id = ?", (k["id"],))
    version = bump_version()
    detail = ", ".join(f"{k['term']} ({k['category_id']})" for k in found)
    db.log("reviewer", "removed keywords", detail=f"{detail} by {reviewer or 'anonymous'}")
    db.log("updater", "version bumped", detail=f"Taxonomy version {version}")
    terms.refresh()
    return [k["term"] for k in found], version


def remove_empty_category(cat_id, reviewer):
    """Take back a suggested category that has no keywords left. Canonical categories stay."""
    c = db.row("SELECT * FROM categories WHERE id = ?", (cat_id,))
    if c is None or c["status"] != "candidate":
        raise ValueError(f"{cat_id} is not a suggested category")
    if db.row("SELECT id FROM keywords WHERE category_id = ?", (cat_id,)):
        raise ValueError("Remove its keywords first")
    db.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
    version = bump_version()
    db.log("reviewer", "removed suggested category", detail=f"{cat_id} by {reviewer or 'anonymous'}")
    db.log("updater", "version bumped", detail=f"Taxonomy version {version}")
    return version
