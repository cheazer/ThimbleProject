"""Extractor against the fake site, run in-process with a TestClient.

The test may import fake_site; the pipeline code itself never does.
"""

from fastapi.testclient import TestClient

from fake_site import main as site
from pipeline import extractor
from pipeline.sources import FakeSiteAdapter


def make_adapter():
    client = TestClient(site.app)
    client.post("/admin/reset")
    return FakeSiteAdapter("http://testserver", http=client), client


def test_batch_one_screening(fresh_db):
    adapter, _ = make_adapter()
    summary = extractor.run(adapter)
    assert sorted(summary["included"]) == ["syn-001", "syn-002", "syn-008", "syn-009"]
    reasons = {pid: r for pid, r in summary["excluded"]}
    assert reasons == {
        "syn-003": "no_match", "syn-004": "duplicate_doi", "syn-005": "out_of_range",
        "syn-007": "not_english",
    }
    assert fresh_db.get_setting("cursor:fake_site") == "2026-10-09"


def test_premium_paper_is_collected_whatever_the_publisher_reserved(fresh_db):
    """We are a research organisation with lawful access (Article 3 DSM), so opt-outs do not apply."""
    adapter, _ = make_adapter()
    assert adapter.tdm_check({"id": "syn-009", "url": "http://testserver/premium/paper/syn-009"})[0] is False
    extractor.run(adapter)
    paper = fresh_db.row("SELECT * FROM papers WHERE id = 'syn-009'")
    assert paper["abstract"] and paper["matched_terms"]
    # nothing is set aside or flagged for it
    assert fresh_db.row("SELECT * FROM exclusions WHERE paper_ref = 'syn-009'") is None
    assert fresh_db.row("SELECT * FROM events WHERE action LIKE '%opt-out%'") is None


def test_premium_page_is_fetched_without_error():
    adapter, _ = make_adapter()
    ref = {"id": "syn-009", "title": "x", "url": "http://testserver/premium/paper/syn-009"}
    assert adapter.fetch(ref)["abstract"].startswith("This synthetic premium paper")


def test_second_premium_paper_arrives_with_batch_two(fresh_db):
    adapter, client = make_adapter()
    extractor.run(adapter)
    client.post("/admin/advance")
    summary = extractor.run(adapter)
    assert "syn-010" in summary["included"]
    assert fresh_db.row("SELECT * FROM exclusions WHERE paper_ref = 'syn-010'") is None


def test_collected_premium_paper_is_interpreted_like_any_other(fresh_db):
    from pipeline import orchestrator
    adapter, _ = make_adapter()
    extractor.run(adapter)
    assert orchestrator.interpret_new() == ["syn-001", "syn-002", "syn-008", "syn-009"]
    item = fresh_db.row("SELECT * FROM review_items WHERE paper_id = 'syn-009'")
    assert item["status"] == "pending" and item["stage"] == "review"
    assert [k["term"] for k in item["interpretation"]["keywords"]] == ["variable reward", "reward schedules"]
    assert all(k["quote_ok"] for k in item["interpretation"]["keywords"])
    assert item["warnings"] == []


def _old_opt_out_row(db, adapter):
    """What a database made before opt-outs were dropped holds for syn-009."""
    extractor.run(adapter)
    db.execute("DELETE FROM papers WHERE id = 'syn-009'")
    db.execute("INSERT INTO exclusions(source_id, paper_ref, url, doi, title, reason, detail, active, time) "
               "VALUES('fake_site', 'syn-009', 'http://testserver/premium/paper/syn-009', '', 'x', "
               "'tdm_opt_out', 'robots.txt Disallow', 1, ?)", (db.now(),))


def test_a_paper_an_older_version_left_out_for_an_opt_out_is_collected_next_run(fresh_db):
    adapter, _ = make_adapter()
    _old_opt_out_row(fresh_db, adapter)
    summary = extractor.run(adapter)
    assert "syn-009" in summary["included"]
    assert fresh_db.row("SELECT * FROM papers WHERE id = 'syn-009'")
    assert fresh_db.row("SELECT * FROM exclusions WHERE paper_ref = 'syn-009' AND active = 1") is None


def test_an_old_opt_out_row_still_goes_through_the_other_screening_rules(fresh_db, monkeypatch):
    adapter, _ = make_adapter()
    _old_opt_out_row(fresh_db, adapter)
    real_fetch = adapter.fetch
    monkeypatch.setattr(adapter, "fetch", lambda ref: {**real_fetch(ref), "language": "fr"})
    summary = extractor.run(adapter)
    assert ("syn-009", "not_english") in summary["excluded"]
    left = fresh_db.rows("SELECT reason FROM exclusions WHERE paper_ref = 'syn-009' AND active = 1")
    assert [r["reason"] for r in left] == ["not_english"]


def test_cursor_means_second_run_finds_nothing(fresh_db):
    adapter, _ = make_adapter()
    extractor.run(adapter)
    summary = extractor.run(adapter)
    assert summary["included"] == [] and summary["excluded"] == []


def test_only_abstract_is_stored(fresh_db):
    adapter, _ = make_adapter()
    extractor.run(adapter)
    p = fresh_db.row("SELECT * FROM papers WHERE id = 'syn-001'")
    assert p["abstract"].startswith("This synthetic study")
    assert "Full text" not in p["abstract"]


# ---------- sending a screened-out paper to review ----------

def test_a_screened_paper_can_be_collected_for_review(fresh_db):
    adapter, _ = make_adapter()
    extractor.run(adapter)
    assert fresh_db.row("SELECT * FROM papers WHERE id = 'syn-004'") is None
    assert extractor.include_anyway(adapter, "syn-004", "ann") == "duplicate_doi"
    assert fresh_db.row("SELECT * FROM papers WHERE id = 'syn-004'")["abstract"]
    assert fresh_db.row("SELECT active FROM exclusions WHERE paper_ref = 'syn-004'")["active"] == 0
    e = fresh_db.row("SELECT * FROM events WHERE action = ?", (extractor.SENT_ACTION,))
    assert e["agent"] == "reviewer" and "duplicate doi" in e["detail"].lower() and "ann" in e["detail"]


def test_no_match_and_not_english_papers_are_not_offered(fresh_db):
    import pytest
    adapter, _ = make_adapter()
    extractor.run(adapter)
    for ref in ("syn-003", "syn-007", "syn-001", "syn-404"):   # no match, German, already collected, unknown
        with pytest.raises(ValueError):
            extractor.include_anyway(adapter, ref, "ann")
    assert fresh_db.row("SELECT * FROM papers WHERE id = 'syn-003'") is None


def test_a_paper_cannot_be_sent_to_review_twice(fresh_db):
    import pytest
    adapter, _ = make_adapter()
    extractor.run(adapter)
    extractor.include_anyway(adapter, "syn-005", "ann")
    with pytest.raises(ValueError):
        extractor.include_anyway(adapter, "syn-005", "ann")


def test_a_failed_fetch_leaves_the_screened_paper_where_it_was(fresh_db, monkeypatch):
    import pytest
    adapter, _ = make_adapter()
    extractor.run(adapter)

    def broken(ref):
        raise RuntimeError("publisher down")
    monkeypatch.setattr(adapter, "fetch", broken)
    with pytest.raises(RuntimeError):
        extractor.include_anyway(adapter, "syn-005", "ann")
    assert fresh_db.row("SELECT active FROM exclusions WHERE paper_ref = 'syn-005'")["active"] == 1
    assert fresh_db.row("SELECT * FROM events WHERE action = ?", (extractor.SENT_ACTION,)) is None


def test_sent_papers_are_analysed_and_wait_in_review_with_a_warning(fresh_db):
    from pipeline import orchestrator
    adapter, client = make_adapter()
    extractor.run(adapter)
    orchestrator.interpret_new()
    for ref, reason in (("syn-004", "duplicate DOI"), ("syn-005", "published outside")):
        assert orchestrator.send_screened_to_review(ref, "ann", http=client) in ("duplicate_doi", "out_of_range")
        item = fresh_db.row("SELECT * FROM review_items WHERE paper_id = ?", (ref,))
        assert item["status"] == "pending" and item["stage"] == "review"
        first, rest = item["warnings"][0], item["warnings"][1:]
        assert first["level"] == "warning" and "Screening had left this paper out" in first["message"]
        assert reason.lower() in first["message"].lower() and "ann" in first["message"]
        assert [w for w in rest if w["level"] == "error"] == []       # the scripted answer passes the checks
        assert item["interpretation"]["keywords"] and all(k["quote_ok"] for k in item["interpretation"]["keywords"])
