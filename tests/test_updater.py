"""Updater: only approved items, citations, candidates, canonical rule."""

import pytest

from pipeline import db, review, terms, updater


def add_item(paper_id="syn-900", category="endless_content", provision="DSA Art 25",
             keywords=(("stopping cue", "No stopping cue was shown."),),
             abstract="No stopping cue was shown.", **extra):
    db.execute("INSERT INTO papers(id, source_id, doi, title, abstract) VALUES(?,?,?,?,?)",
               (paper_id, "fake_site", f"10.0000/{paper_id}", f"{paper_id} (synthetic)", abstract))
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


def test_new_items_wait_in_the_review_queue(fresh_db):
    item = add_item()
    assert [i["id"] for i in review.waiting()] == [item] and review.saved() == []
    assert len(review.pending()) == 1


def test_items_left_in_the_old_new_step_move_to_review(fresh_db):
    item = add_item()
    db.execute("UPDATE review_items SET stage = 'new' WHERE id = ?", (item,))
    assert review.waiting() == []
    db.init_db()
    assert [i["id"] for i in review.waiting()] == [item]


def test_save_for_later_and_back(fresh_db):
    item = add_item()
    assert review.save_for_later(item, "tester") == "syn-900"
    assert review.waiting() == [] and [i["id"] for i in review.saved()] == [item]
    assert review.save_for_later(item) is None  # already saved
    assert review.back_to_review(item, "tester") == "syn-900"
    assert [i["id"] for i in review.waiting()] == [item] and review.saved() == []
    assert review.back_to_review(item) is None  # not saved any more
    assert [e["action"] for e in db.rows("SELECT action FROM events WHERE agent = 'reviewer' ORDER BY id")] == [
        "saved for later", "moved back to review"]


def test_rejected_papers_are_listed_with_their_decision(fresh_db):
    item = add_item()
    review.decide(item, False, [], "endless_content", "tester", note="off topic")
    rejected = review.rejected()
    assert [r["paper_id"] for r in rejected] == ["syn-900"]
    assert rejected[0]["decision"]["note"] == "off topic" and rejected[0]["reviewer"] == "tester"
    assert review.pending() == []


def test_a_rejected_paper_can_be_sent_back_to_review(fresh_db):
    item = add_item()
    review.decide(item, False, [], "endless_content", "tester", note="off topic")
    assert review.reopen(item, "ann") == "syn-900"
    row = db.row("SELECT * FROM review_items WHERE id = ?", (item,))
    assert row["status"] == "pending" and row["stage"] == "review" and row["decision"] is None
    assert [i["id"] for i in review.waiting()] == [item] and review.rejected() == []
    e = db.row("SELECT * FROM events WHERE action = 'sent back to review'")
    assert e["agent"] == "reviewer" and "tester" in e["detail"] and "ann" in e["detail"]
    # it can be decided again
    review.decide(item, True, ["stopping cue"], "endless_content", "ann")
    assert db.row("SELECT status FROM review_items WHERE id = ?", (item,))["status"] == "approved"


def test_only_rejected_papers_can_be_sent_back(fresh_db):
    item = add_item()
    assert review.reopen(item) is None                      # still waiting
    review.decide(item, True, ["stopping cue"], "endless_content", "tester")
    assert review.reopen(item) is None                      # approved stays approved
    assert review.reopen(999) is None


# ---------- edits by hand ----------

def events(action):
    return [e for e in db.rows("SELECT * FROM events") if e["action"] == action]


def test_split_terms_handles_commas_new_lines_and_repeats():
    assert updater.split_terms(" a b , c\n\nD,  c ,") == ["a b", "c", "D"]
    assert updater.split_terms("") == [] and updater.split_terms(None) == []


def test_add_keywords_by_hand(fresh_db):
    v = db.get_setting("taxonomy_version")
    added, new_v = updater.add_keywords("streak counter, surprise bonus", "variable_rewards", "ann", "lecture 4")
    assert added == ["streak counter", "surprise bonus"] and new_v == v + 1
    kw = db.row("SELECT * FROM keywords WHERE term = 'streak counter'")
    assert kw["category_id"] == "variable_rewards" and kw["origin"] == "added by hand"
    assert kw["citations"] == [{"paper_id": "manual", "doi": "", "title": "Added by ann: lecture 4"}]
    assert "streak counter" in [t["term"] for t in terms.search_terms()]
    assert events("added keywords") and events("version bumped")
    assert any("streak counter" in e["detail"] for e in events("search terms refreshed"))


def test_add_keywords_rejects_bad_input_and_adds_nothing(fresh_db):
    count = len(db.rows("SELECT * FROM keywords"))
    for text, cat in (("", "variable_rewards"), ("   ,  ", "variable_rewards"), ("x", "no_such_category"),
                      ("x" * 81, "variable_rewards"), (", ".join(f"t{i}" for i in range(21)), "variable_rewards")):
        with pytest.raises(ValueError):
            updater.add_keywords(text, cat, "ann")
    # one word already in the taxonomy blocks the whole batch, whatever the case
    existing = db.rows("SELECT term FROM keywords")[0]["term"]
    with pytest.raises(ValueError, match="already in the taxonomy"):
        updater.add_keywords(f"brand new, {existing.upper()}", "variable_rewards", "ann")
    assert len(db.rows("SELECT * FROM keywords")) == count


def test_suggested_category_starts_as_candidate_and_can_be_promoted(fresh_db):
    cat_id, _ = updater.suggest_category("Fake scarcity", "Countdowns and low stock claims.",
                                         "only 2 left\ncountdown timer", "ann", "week 3 reading")
    cat = db.row("SELECT * FROM categories WHERE id = ?", (cat_id,))
    assert cat["status"] == "candidate" and cat["definition"] == "Countdowns and low stock claims."
    assert cat["citations"][0]["title"] == "Added by ann: week 3 reading"
    assert [k["term"] for k in db.rows("SELECT * FROM keywords WHERE category_id = ?", (cat_id,))] == \
        ["only 2 left", "countdown timer"]
    assert events("suggested category")
    updater.promote(cat_id, "ann")
    assert db.row("SELECT status FROM categories WHERE id = ?", (cat_id,))["status"] == "canonical"
    assert updater.validate() == []


def test_suggest_category_checks_its_input(fresh_db):
    count = len(db.rows("SELECT * FROM categories"))
    for args in (("", "d", "k"), ("!!!", "d", "k"), ("New one", "", "k"), ("New one", "d", ""),
                 ("New one", "d" * 601, "k"), ("x" * 81, "d", "k")):
        with pytest.raises(ValueError):
            updater.suggest_category(*args, "ann")
    existing = db.rows("SELECT name FROM categories")[0]["name"]
    with pytest.raises(ValueError, match="already a category"):
        updater.suggest_category(existing.upper(), "d", "fresh term", "ann")
    # a keyword that already exists stops the category from being created at all
    with pytest.raises(ValueError, match="already in the taxonomy"):
        updater.suggest_category("New one", "d", db.rows("SELECT term FROM keywords")[0]["term"], "ann")
    assert len(db.rows("SELECT * FROM categories")) == count


def test_remove_keywords_updates_search_terms_and_history(fresh_db):
    v = db.get_setting("taxonomy_version")
    gone = db.rows("SELECT * FROM keywords")[:2]
    removed, new_v = updater.remove_keywords([k["id"] for k in gone], "ann")
    assert removed == [k["term"] for k in gone] and new_v == v + 1
    assert db.rows("SELECT * FROM keywords WHERE id IN (?, ?)", (gone[0]["id"], gone[1]["id"])) == []
    names = [t["term"] for t in terms.search_terms()]
    assert not any(k["term"] in names for k in gone)
    assert any(e["detail"].startswith("Removed:") for e in events("search terms refreshed"))
    assert events("removed keywords")
    with pytest.raises(ValueError):
        updater.remove_keywords([], "ann")
    with pytest.raises(ValueError):
        updater.remove_keywords([gone[0]["id"]], "ann")  # already gone


def test_only_an_empty_suggested_category_can_be_removed(fresh_db):
    cat_id, _ = updater.suggest_category("Fake scarcity", "Countdowns.", "countdown timer", "ann")
    with pytest.raises(ValueError, match="Remove its keywords first"):
        updater.remove_empty_category(cat_id, "ann")
    updater.remove_keywords([k["id"] for k in db.rows("SELECT * FROM keywords WHERE category_id = ?", (cat_id,))], "ann")
    updater.remove_empty_category(cat_id, "ann")
    assert db.row("SELECT * FROM categories WHERE id = ?", (cat_id,)) is None
    canonical = db.rows("SELECT id FROM categories WHERE status = 'canonical'")[0]["id"]
    with pytest.raises(ValueError, match="not a suggested category"):
        updater.remove_empty_category(canonical, "ann")


ABSTRACT = "Feeds never end. Variable rewards keep people scrolling. Nothing else is said."


def test_reviewer_can_add_a_keyword_with_the_sentence_that_contains_it(fresh_db):
    item = add_item(abstract=ABSTRACT, keywords=(("never end", "Feeds never end."),))
    decision = review.decide(item, True, ["never end"], "endless_content", "ann",
                             keyword_categories={"never end": "endless_content", "variable rewards": "variable_rewards"},
                             added_keywords=["variable rewards"])
    assert decision["keywords"] == ["never end", "variable rewards"]
    assert decision["dropped_keywords"] == []
    assert decision["added_keywords"] == [{"term": "variable rewards",
                                           "quote": "Variable rewards keep people scrolling."}]
    updater.apply_approved()
    kw = db.row("SELECT * FROM keywords WHERE term = 'variable rewards'")
    assert kw["category_id"] == "variable_rewards" and kw["origin"] == "added by hand from syn-900"
    assert kw["citations"][0]["paper_id"] == "syn-900"
    assert kw["citations"][0]["quote"] == "Variable rewards keep people scrolling."
    assert db.row("SELECT origin FROM keywords WHERE term = 'never end'")["origin"] == "approved from syn-900"
    assert "variable rewards" in [t["term"] for t in terms.search_terms()]
    detail = db.row("SELECT detail FROM events WHERE agent = 'reviewer'")["detail"]
    assert "added by reviewer ['variable rewards']" in detail


def test_added_keywords_alone_are_enough_and_a_missing_quote_is_empty(fresh_db):
    item = add_item(abstract=ABSTRACT, keywords=(("never end", "Feeds never end."),))
    decision = review.decide(item, True, [], "endless_content", "ann",
                             added_keywords=["Dark Pattern, infinite feed ,dark pattern"])
    assert [a["term"] for a in decision["added_keywords"]] == ["Dark Pattern", "infinite feed"]
    assert [a["quote"] for a in decision["added_keywords"]] == ["", ""]
    assert decision["dropped_keywords"] == ["never end"]
    updater.apply_approved()
    assert db.row("SELECT category_id FROM keywords WHERE term = 'infinite feed'")["category_id"] == "endless_content"


def test_added_keyword_checks(fresh_db):
    item = add_item(abstract=ABSTRACT, keywords=(("never end", "Feeds never end."),))
    with pytest.raises(ValueError, match="already one of the proposed keywords"):
        review.decide(item, True, [], "endless_content", "ann", added_keywords=["Never End"])
    with pytest.raises(ValueError, match="too long"):
        review.decide(item, True, [], "endless_content", "ann", added_keywords=["x" * 81])
    with pytest.raises(ValueError, match="at most"):
        review.decide(item, True, [], "endless_content", "ann",
                      added_keywords=[f"term {i}" for i in range(21)])
    with pytest.raises(ValueError, match="does not exist"):
        review.decide(item, True, [], "endless_content", "ann", added_keywords=["feed"],
                      keyword_categories={"feed": "no_such_category"})
    assert db.row("SELECT status FROM review_items WHERE id = ?", (item,))["status"] == "pending"


def test_rejecting_ignores_added_keywords(fresh_db):
    item = add_item(abstract=ABSTRACT, keywords=(("never end", "Feeds never end."),))
    decision = review.decide(item, False, [], "endless_content", "ann", added_keywords=["feed"])
    assert decision["keywords"] == [] and decision["added_keywords"] == []
    assert db.row("SELECT * FROM keywords WHERE term = 'feed'") is None
