import os
import shelve
import time
from email.utils import parseaddr

import gi

gi.require_version("GLib", "2.0")

from gi.repository import GLib

import notmuch2 as notmuch

from notifymuch import config

__all__ = ["Messages"]


CACHE_DIR = os.path.join(GLib.get_user_cache_dir(), "notifymuch")
LAST_SEEN_FILE = os.path.join(CACHE_DIR, "last_seen")


def _get_header(message, name):
    """Return a header value, using an empty string when it is missing.

    The legacy ``notmuch`` bindings returned ``""`` for absent headers,
    whereas ``notmuch2`` raises :class:`LookupError`.
    """
    try:
        return message.header(name)
    except LookupError:
        return ""


def exclude_recently_seen(messages):
    os.makedirs(CACHE_DIR, exist_ok=True)
    recency_interval = int(config.get("recency_interval_hours")) * 60 * 60
    with shelve.open(LAST_SEEN_FILE) as last_seen:
        now = time.time()
        for k in list(last_seen.keys()):
            if now - last_seen[k] > recency_interval:
                del last_seen[k]
        for message in messages:
            m_id = message.messageid
            if m_id not in last_seen:
                last_seen[m_id] = now
                yield message


def filter_tags(ts):
    hidden_tags = frozenset(config.get("hidden_tags").split(" "))
    for t in ts:
        if t not in hidden_tags:
            yield t


def ellipsize(text, length=80):
    if len(text) > length:
        return text[: length - 1] + "…"
    else:
        return text


def pretty_date(time=None):
    """
    Get a datetime object or a int() Epoch timestamp and return a
    pretty string like 'an hour ago', 'yesterday', '3 months ago',
    'just now', etc
    """
    from datetime import datetime

    now = datetime.now()
    if type(time) is int:
        diff = now - datetime.fromtimestamp(time)
    elif isinstance(time, datetime):
        diff = now - time
    elif not time:
        diff = now - now
    second_diff = diff.seconds
    day_diff = diff.days

    if day_diff < 0:
        return ""

    def ago(number, unit):
        if number == 1:
            return "a {unit} ago".format(unit=unit)
        else:
            return "{number} {unit}s ago".format(number=round(number), unit=unit)

    if day_diff == 0:
        if second_diff < 10:
            return "just now"
        if second_diff < 60:
            return ago(second_diff, "second")
        if second_diff < 120:
            return "a minute ago"
        if second_diff < 3600:
            return ago(second_diff / 60, "minute")
        if second_diff < 7200:
            return "an hour ago"
        if second_diff < 86400:
            return ago(second_diff / 60 / 60, "hour")
    if day_diff == 1:
        return "yesterday"
    if day_diff < 7:
        return ago(day_diff, "day")
    if day_diff < 31:
        return ago(day_diff / 7, "week")
    if day_diff < 365:
        return ago(day_diff / 30, "month")
    return ago(day_diff / 365, "year")


def pretty_sender(fromline):
    name, addr = parseaddr(fromline)
    return name or addr


def tags_prefix(tags):
    tags = list(tags)
    if tags:
        return "[{tags}] ".format(tags=" ".join(tags))
    else:
        return ""


def summary(messages):
    return "\n".join(
        "{tags}{subject} ({sender}, {date})".format(
            subject=ellipsize(_get_header(message, "subject")),
            sender=pretty_sender(_get_header(message, "from")),
            date=pretty_date(message.date),
            tags=tags_prefix(filter_tags(message.tags)),
        )
        for message in messages
    )


class Messages:
    def __init__(self):
        self.db = notmuch.Database()
        self.query_str = config.get("query")

    def count(self):
        return self.db.count_messages(self.query_str)

    def messages(self):
        return self.db.messages(self.query_str, sort=self.db.SORT.OLDEST_FIRST)

    def summary(self):
        return summary(self.messages())

    def unseen_messages(self):
        return exclude_recently_seen(self.messages())

    def unseen_summary(self):
        return summary(self.unseen_messages())

    def close(self):
        """Close the underlying database, tolerating an already closed one."""
        db = getattr(self, "db", None)
        if db is None:
            return
        try:
            db.close()
        except Exception:
            # The handle may already be closed or have been invalidated.
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False
