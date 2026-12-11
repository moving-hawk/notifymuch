"""Unit tests for :mod:`notifymuch.messages` on the notmuch2 bindings."""

import time
from datetime import datetime
from unittest import mock

import pytest

from notifymuch import messages


class FakeMessage:
    """Minimal stand-in for :class:`notmuch2.Message`."""

    def __init__(self, headers=None, tags=(), date=None, messageid="id"):
        self.headers = dict(headers or {})
        self.tags = list(tags)
        self.date = date if date is not None else int(time.time())
        self.messageid = messageid
        self.header_calls = []

    def header(self, name):
        self.header_calls.append(name)
        value = self.headers.get(name)
        if value is None:
            raise LookupError(name)
        return value


class FakeShelf:
    """Dict-backed shelf whose ``keys()`` is a live view, like a real shelf."""

    def __init__(self, initial=None):
        self.data = dict(initial or {})

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def keys(self):
        return self.data.keys()

    def __contains__(self, key):
        return key in self.data

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        self.data[key] = value

    def __delitem__(self, key):
        del self.data[key]


@pytest.fixture
def config_values(monkeypatch):
    values = {
        "query": "is:unread",
        "recency_interval_hours": "1",
        "hidden_tags": "inbox unread",
    }
    monkeypatch.setattr(messages.config, "get", values.__getitem__)
    return values


def test_get_header_returns_present_value():
    message = FakeMessage({"subject": "Hello"})
    assert messages._get_header(message, "subject") == "Hello"
    assert message.header_calls == ["subject"]


def test_get_header_falls_back_to_empty_string_on_lookup_error():
    message = FakeMessage()
    assert messages._get_header(message, "subject") == ""
    assert messages._get_header(message, "from") == ""


def test_summary_falls_back_to_empty_string_for_missing_headers(config_values):
    message = FakeMessage(
        headers={"from": "Alice <alice@example.com>"},
        tags=["unread"],
        date=datetime.now(),
    )
    assert messages.summary([message]) == " (Alice, just now)"
    assert message.header_calls == ["subject", "from"]


def test_messages_context_manager_closes_database(config_values):
    db = mock.MagicMock()
    with mock.patch.object(messages.notmuch, "Database", return_value=db) as factory:
        with messages.Messages() as obj:
            assert obj.db is db
            factory.assert_called_once_with()
            db.close.assert_not_called()
        db.close.assert_called_once_with()


def test_messages_context_manager_closes_database_on_exception(config_values):
    db = mock.MagicMock()
    with mock.patch.object(messages.notmuch, "Database", return_value=db):
        with pytest.raises(RuntimeError, match="boom"):
            with messages.Messages():
                raise RuntimeError("boom")
    db.close.assert_called_once_with()


def test_messages_close_tolerates_uninitialized_and_already_closed():
    obj = messages.Messages.__new__(messages.Messages)
    obj.close()  # No ``db`` attribute at all.

    db = mock.MagicMock()
    db.close.side_effect = RuntimeError("already closed")
    obj.db = db
    obj.close()  # Must not propagate the error.
    db.close.assert_called_once_with()


def test_exclude_recently_seen_prunes_expired_entries(config_values, monkeypatch, tmp_path):
    now = 1_700_000_000
    monkeypatch.setattr(messages, "CACHE_DIR", str(tmp_path))
    cache_file = str(tmp_path / "last_seen")
    monkeypatch.setattr(messages, "LAST_SEEN_FILE", cache_file)
    monkeypatch.setattr(messages.time, "time", lambda: now)

    # ``recent`` is inside the one-hour interval; ``expired`` is not.
    shelf = FakeShelf({"expired": now - 7200, "recent": now - 60})
    with mock.patch.object(messages.shelve, "open", return_value=shelf) as opener:
        new = FakeMessage(messageid="new")
        recent = FakeMessage(messageid="recent")
        yielded = list(messages.exclude_recently_seen([new, recent]))

    opener.assert_called_once_with(cache_file)
    assert yielded == [new]
    # The expired key is pruned; the still-recent one is kept; the new one is cached.
    assert shelf.data == {"recent": now - 60, "new": now}


def test_summary_formats_headers_tags_and_date(config_values):
    first = FakeMessage(
        headers={"subject": "Hello", "from": "Alice <alice@example.com>"},
        tags=["inbox", "unread", "work"],
        date=datetime.now(),
    )
    second = FakeMessage(
        headers={"subject": "Bye", "from": "Bob <bob@example.com>"},
        tags=["private"],
        date=datetime.now(),
    )
    assert messages.summary([first, second]) == (
        "[work] Hello (Alice, just now)\n[private] Bye (Bob, just now)"
    )


def test_ellipsize_truncates_long_text():
    assert messages.ellipsize("x" * 100) == "x" * 79 + "…"
    assert messages.ellipsize("short") == "short"
