"""Updater: only approved items, citations, candidates, canonical rule."""

import pytest

from pipeline import db, review, terms, updater


def add_item(paper_id="syn-900", category="endless_content", provision="DSA Art 25",
             keywords=(("stopping cue", "No stopping cue was shown."),), **extra):
    db.execute("INSERT INTO papers(id, source_id, doi, title, abstract) VALUES(?,?,?,?,?)",
               (paper_id, "fake_site", f"10.0000/{paper_id}", f"{paper_id} (synthetic)",
                "No stopping cue was shown."))
    interp = {"summary": "s", "category": category, "new_category_name": "",
              "new_category_definition": "", "provision": provision, "confidence": 0.5,
              "keywords": [{"term": t, "quote": q, "quote_ok": True, "term_found": True}
                           for t, q in keywords]}
    interp.update(extra)
    return db.execute("INSERT INTO review_items(paper_id, status, interpretation, warnings, created_at) "
                      "VALUES(?,?,?,?,?)", (paper_id, "pending", db.dumps(interp), "[]", db.now()))


def test_updater_refuses_unapproved_items(fresh_db):
    item = add_item()
    with pytest.raises(ValueError):
        updater.apply(item)
    review.decide(item, False, [], "endless_content", "tester")
    with pytest.raises(ValueError):
        updater.apply(item)
    assert updater.apply_approved() == []


def test_approved_keyword_added_with_citation_and_provision(fresh_db):
    item = add_item()
    review.decide(item, True, ["stopping cue"], "endless_content", "tester")
    updater.apply_approved()
    kw = db.row("SELECT * FROM keywords WHERE term = 'stopping cue'")
    assert kw["category_id"] == "endless_content"
    assert kw["citations"][0]["doi"] == "10.0000/syn-900"
    assert kw["citations"][0]["quote"] == "No stopping cue was shown."
    cat = db.row("SELECT * FROM categories WHERE id = 'endless_content'")
    assert {"provision": "DSA Art 25", "paper_id": "syn-900"} in cat["provisions"]
    assert db.get_setting("taxonomy_version") == 2
    assert "stopping cue" in [t["term"] for t in terms.search_terms()]


def test_unticked_keyword_is_not_added(fresh_db):
    item = add_item(keywords=(("stopping cue", "No stopping cue was shown."), ("made up", "x")))
    review.decide(item, True, ["stopping cue"], "endless_content", "tester")
    updater.apply_approved()
    assert db.row("SELECT * FROM keywords WHERE term = 'made up'") is None


def test_new_category_starts_as_candidate_and_reviewer_can_change_category(fresh_db):
    item = add_item(category="NEW", new_category_name="Ephemeral content",
                    new_category_definition="Short lived content.")
    review.decide(item, True, ["stopping cue"], "NEW", "tester")
    updater.apply_approved()
    cat = db.row("SELECT * FROM categories WHERE id = 'ephemeral_content'")
    assert cat["status"] == "candidate" and cat["citations"]

    item2 = add_item(paper_id="syn-901", category="NEW", new_category_name="Other",
                     new_category_definition="d")
    review.decide(item2, True, ["stopping cue"], "reengagement", "tester")
    updater.apply_approved()
    assert db.row("SELECT * FROM categories WHERE id = 'other'") is None
    assert db.row("SELECT * FROM keywords WHERE term = 'stopping cue' AND category_id = 'reengagement'")


def test_canonical_rule(fresh_db):
    db.execute("INSERT INTO categories VALUES(?,?,?,?,?,?,?,?)",
               ("bare", "Bare", "", "candidate", "[]", "[]", "test", db.now()))
    with pytest.raises(ValueError, match="definition and at least one citation"):
        updater.promote("bare", "tester")
    db.execute("UPDATE categories SET status = 'canonical' WHERE id = 'bare'")
    problems = updater.validate()
    assert any("bare has no definition" in p for p in problems)
    assert any("bare has no citation" in p for p in problems)


def test_decisions_are_logged(fresh_db):
    item = add_item()
    review.decide(item, False, [], "endless_content", "tester", note="off topic")
    ev = db.row("SELECT * FROM events WHERE agent = 'reviewer'")
    assert ev["action"] == "rejected" and "off topic" in ev["detail"]


def test_each_keyword_can_go_to_its_own_category(fresh_db):
    item = add_item(keywords=(("stopping cue", "No stopping cue was shown."), ("swipe to dismiss", "y")))
    review.decide(item, True, ["stopping cue", "swipe to dismiss"], "endless_content", "tester",
                  keyword_categories={"stopping cue": "endless_content", "swipe to dismiss": "reengagement"})
    updater.apply_approved()
    assert db.row("SELECT * FROM keywords WHERE term = 'stopping cue' AND category_id = 'endless_content'")
    assert db.row("SELECT * FROM keywords WHERE term = 'swipe to dismiss' AND category_id = 'reengagement'")
    assert db.row("SELECT * FROM keywords WHERE term = 'swipe to dismiss' AND category_id = 'endless_content'") is None
    for cat_id in ("endless_content", "reengagement"):
        cites = db.row("SELECT citations FROM categories WHERE id = ?", (cat_id,))["citations"]
        assert any(c["paper_id"] == "syn-900" for c in cites)


def test_one_keyword_in_a_new_category_and_one_in_an_existing_one(fresh_db):
    item = add_item(category="NEW", new_category_name="Ephemeral content",
                    new_category_definition="Short lived content.",
                    keywords=(("disappearing stories", "a"), ("stopping cue", "b")))
    review.decide(item, True, ["disappearing stories", "stopping cue"], "NEW", "tester",
                  keyword_categories={"disappearing stories": "NEW", "stopping cue": "endless_content"})
    updater.apply_approved()
    assert db.row("SELECT status FROM categories WHERE id = 'ephemeral_content'")["status"] == "candidate"
    assert db.row("SELECT * FROM keywords WHERE term = 'disappearing stories' AND category_id = 'ephemeral_content'")
    assert db.row("SELECT * FROM keywords WHERE term = 'stopping cue' AND category_id = 'endless_content'")


def test_rejected_keyword_is_dropped_and_unknown_category_refused(fresh_db):
    item = add_item(keywords=(("stopping cue", "a"), ("made up", "b")))
    with pytest.raises(ValueError, match="does not exist"):
        review.decide(item, True, ["stopping cue"], "endless_content", "tester",
                      keyword_categories={"stopping cue": "no_such_category"})
    decision = review.decide(item, True, ["stopping cue"], "endless_content", "tester")
    assert decision["dropped_keywords"] == ["made up"]


def test_new_items_go_to_review_when_sent(fresh_db):
    item = add_item()
    assert [i["id"] for i in review.new_items()] == [item] and review.waiting() == []
    assert review.send_to_review([item], "tester") == ["syn-900"]
    assert review.new_items() == [] and [i["id"] for i in review.waiting()] == [item]
    assert review.send_to_review([item]) == []  # already moved
    assert len(review.pending()) == 1


def test_save_for_later_and_back(fresh_db):
    item = add_item()
    review.send_to_review([item], "tester")
    assert review.save_for_later(item, "tester") == "syn-900"
    assert review.waiting() == [] and [i["id"] for i in review.saved()] == [item]
    assert review.save_for_later(item) is None  # already saved
    assert review.back_to_review(item, "tester") == "syn-900"
    assert [i["id"] for i in review.waiting()] == [item] and review.saved() == []
    assert review.back_to_review(item) is None  # not saved any more
    assert [e["action"] for e in db.rows("SELECT action FROM events WHERE agent = 'reviewer' ORDER BY id")] == [
        "sent to review", "saved for later", "moved back to review"]


def test_rejected_papers_are_listed_with_their_decision(fresh_db):
    item = add_item()
    review.decide(item, False, [], "endless_content", "tester", note="off topic")
    rejected = review.rejected()
    assert [r["paper_id"] for r in rejected] == ["syn-900"]
    assert rejected[0]["decision"]["note"] == "off topic" and rejected[0]["reviewer"] == "tester"
    assert review.pending() == []
