def test_seed_loads_canonical_categories(fresh_db):
    cats = fresh_db.rows("SELECT * FROM categories")
    assert len(cats) == 7
    for c in cats:
        assert c["status"] == "canonical"
        assert c["definition"] and c["citations"]
    assert fresh_db.get_setting("taxonomy_version") == 1


def test_settings_round_trip(fresh_db):
    fresh_db.set_setting("cursor:fake_site", "2026-10-05")
    assert fresh_db.get_setting("cursor:fake_site") == "2026-10-05"


def test_reset_works_while_the_file_is_open(fresh_db):
    """On Windows, deleting demo.db fails if any connection is open, so reset empties the tables instead."""
    import sqlite3
    fresh_db.log("test", "marker")
    held = sqlite3.connect(fresh_db.db_path())
    held.execute("SELECT 1 FROM events").fetchall()
    try:
        fresh_db.reset_and_seed("http://testserver")
    finally:
        held.close()
    assert fresh_db.row("SELECT * FROM events WHERE agent = 'test'") is None
    assert len(fresh_db.rows("SELECT * FROM categories")) == 7


def test_reset_replaces_a_file_that_is_not_a_database(fresh_db):
    fresh_db.db_path().write_bytes(b"not a database")
    fresh_db.reset_and_seed("http://testserver")
    assert fresh_db.get_setting("taxonomy_version") == 1
