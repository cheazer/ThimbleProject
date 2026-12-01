"""Author-date citations shown instead of paper ids."""

from pipeline import cite


def paper(pid, authors, published):
    return {"id": pid, "authors": authors, "published": published}


def test_one_two_and_three_or_more_authors():
    got = cite.citations([
        paper("a", ["Ines Fictiva"], "2025-06-01"),
        paper("b", ["Mara Synthetica", "Olu Placeholder"], "2024-03-12"),
        paper("c", ["Elif Madeup", "Jonas Notreal", "Kofi Inventado"], "2026-01-10"),
    ])
    assert got == {"a": "Fictiva, 2025", "b": "Synthetica and Placeholder, 2024", "c": "Madeup et al., 2026"}


def test_same_authors_and_year_get_letters_in_date_order():
    got = cite.citations([
        paper("later", ["Mara Synthetica", "Olu Placeholder"], "2024-05-02"),
        paper("first", ["Mara Synthetica", "Olu Placeholder"], "2024-03-12"),
        paper("other", ["Mara Synthetica", "Olu Placeholder"], "2023-01-01"),
    ])
    assert got["first"] == "Synthetica and Placeholder, 2024a"
    assert got["later"] == "Synthetica and Placeholder, 2024b"
    assert got["other"] == "Synthetica and Placeholder, 2023"


def test_missing_year_and_missing_authors():
    got = cite.citations([paper("a", ["Ines Fictiva"], ""), paper("b", [], "2024"), paper("c", None, "2024")])
    assert got == {"a": "Fictiva, n.d."}                 # no authors: no citation, the id is shown instead


def test_authors_given_as_one_string():
    assert cite.citations([paper("a", "Ines Fictiva, Olu Placeholder", "2025-01-01")]) == {
        "a": "Fictiva and Placeholder, 2025"}


def test_label_reads_the_database_and_falls_back_to_the_id(fresh_db):
    fresh_db.execute("INSERT INTO papers(id, source_id, doi, title, authors, published) VALUES(?,?,?,?,?,?)",
                     ("syn-001", "fake_site", "10.0000/syn.001", "t", fresh_db.dumps(["Mara Synthetica", "Olu Placeholder"]),
                      "2024-03-12"))
    assert cite.label("syn-001") == "Synthetica and Placeholder, 2024"
    assert cite.label("seed-src-1") == "seed-src-1"
