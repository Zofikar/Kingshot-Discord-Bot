import pytest

from extension.vote_storage import VoteStore


def test_import_approval_is_atomic_and_remembers_representatives(tmp_path):
    store = VoteStore(str(tmp_path / "votes.sqlite"))
    vote_id = store.submit(1, "Question", 7, 100, 42)
    store.open_next(1, [{"aid": 7, "abbr": "NAP"}])
    preferences = ({"101": "7", "102": "7"}, {"7": "102"})

    with pytest.raises(ValueError, match="not eligible"):
        store.cast_import(vote_id, [(7, "YES", 102), (8, "NO", 103)], 42,
                          preferences=preferences, kingdom=42)
    with store._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ballots").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ballot_audit").fetchone()[0] == 0
    assert store.import_preferences(1, 42) == ({}, {})

    store.cast_import(vote_id, [(7, "NO", 102)], 42, preferences=preferences, kingdom=42)
    assert store.import_preferences(1, 42) == preferences
    assert store.import_preferences(1, 43) == ({}, {})
    with store._connect() as conn:
        assert tuple(conn.execute("SELECT answer, fid, manual FROM ballot_audit").fetchone()) == ("NO", 102, 1)