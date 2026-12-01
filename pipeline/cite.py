"""Author-date citations for the papers in the database, like "Synthetica and Placeholder, 2024".

The paper ids stay as the keys inside the database. This is only what people see.
"""

from pipeline import db


def _surname(name):
    parts = str(name).split()
    return parts[-1] if parts else ""


def _base(paper):
    """(who, year) for one paper, or None when it has no author names."""
    authors = paper.get("authors") or []
    if isinstance(authors, str):
        authors = [a.strip() for a in authors.split(",")]
    names = [n for n in (_surname(a) for a in authors) if n]
    if not names:
        return None
    year = str(paper.get("published") or "")[:4]
    year = year if year.isdigit() else "n.d."
    if len(names) == 1:
        who = names[0]
    elif len(names) == 2:
        who = f"{names[0]} and {names[1]}"
    else:
        who = f"{names[0]} et al."
    return who, year


def citations(papers):
    """Map paper id to citation. Papers with the same authors and year get a, b, c after the year."""
    groups = {}
    for p in sorted(papers, key=lambda p: (str(p.get("published") or ""), str(p["id"]))):
        base = _base(p)
        if base:
            groups.setdefault(base, []).append(p["id"])
    out = {}
    for (who, year), ids in groups.items():
        for i, paper_id in enumerate(ids):
            suffix = "abcdefghijklmnopqrstuvwxyz"[i % 26] if len(ids) > 1 else ""
            out[paper_id] = f"{who}, {year}{suffix}"
    return out


def label(paper_id):
    """The citation for one paper, or the id itself when the paper is not stored or has no authors."""
    rows = db.rows("SELECT id, authors, published FROM papers")
    return citations(rows).get(paper_id, paper_id)
