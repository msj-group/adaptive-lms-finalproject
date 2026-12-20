"""Account-scoped vocabulary. Serialize mutations on the authenticated user."""
from datetime import date, timedelta
from hashlib import sha256
import json
import re
import unicodedata
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import load_only

from app.extensions import db
from app.models import StudentWord

LIMIT = 500
DAILY = 3
EPOCH = date(1970, 1, 1)
FIELDS = {"term": 100, "meaning": 280, "example": 280}
INVISIBLE = re.compile("[\u200b\u200e\u200f\u2060\ufeff]")


class WordProblem(Exception):
    """Only closed public error codes cross the HTTP boundary."""


def _require(valid, code="invalid"):
    if not valid:
        raise WordProblem(code)


def _values(payload):
    _require(isinstance(payload, dict) and payload.keys() == FIELDS.keys())
    values = {}
    for name, limit in FIELDS.items():
        value = payload[name]
        _require(isinstance(value, str))
        value = INVISIBLE.sub("", value).strip()
        _require((value or name == "example") and len(value) <= limit)
        _require(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", value))
        _require(name != "term" or not re.search(r"[\r\n]", value))
        values[name] = value
    return values


def _key(values):
    def normal(value):
        text = unicodedata.normalize("NFC", value).lower().replace("‘", "'").replace("’", "'")
        return " ".join(text.split())
    pair = [normal(values[name]) for name in ("term", "meaning")]
    return sha256(json.dumps(pair, ensure_ascii=False).encode()).hexdigest()


def _date_number(value):
    return (value - EPOCH).days


def _due(word):
    return word.reviewed_on + timedelta(days=word.interval_days) if word.reviewed_on else date.min


def _options(word):
    previous = word.interval_days or 0
    return {"again": 1, "hard": max(2, min(14, (6 * previous + 4) // 5)),
            "easy": max(4, min(60, 2 * previous))}


def _plan(words, today):
    # Words arrive newest first. Break ties by oldest insertion, including on resume.
    done = sum(word.reviewed_on == today for word in words)
    waiting = [word for word in reversed(words) if _due(word) <= today]
    total = done + min(max(DAILY - done, 0), len(waiting))
    if total == done:
        return done, total, None
    fresh = next((word for word in waiting if not word.reviewed_on), None)
    repeat = min((word for word in waiting if word.reviewed_on), key=_due, default=None)
    return done, total, fresh if fresh and (done == 1 or not repeat) else repeat


def _card(word):
    return dict(id=word.public_id, revision=word.revision, term=word.term,
                meaning=word.meaning, example=word.example)


def _active(owner):
    return select(StudentWord).where(
        StudentWord.user_id == owner, StudentWord.word_key.is_not(None)
    ).order_by(StudentWord.id.desc())


def snapshot(owner, today, notebook, previous=None):
    day = _date_number(today)
    # Revisions only advance, even for removed cards. An unchanged visible tab
    # needs one aggregate, no private text, no hydrated models and no JSON body.
    generation = db.session.scalar(select(func.sum(StudentWord.revision)).where(
        StudentWord.user_id == owner)) or 0
    version = f"{day}:{int(notebook)}:{generation}"
    if previous == version:
        return None
    query = _active(owner)
    if not notebook:
        query = query.options(load_only(StudentWord.reviewed_on, StudentWord.interval_days))
    words = db.session.scalars(query).all()
    done, total, card = _plan(words, today)
    state = dict(version=version, day=day, done=done, total=total, count=len(words), card=None)
    if card:
        if not notebook:
            card = db.session.scalars(_active(owner).where(StudentWord.id == card.id)).one()
        state.update(card=_card(card), intervals=_options(card))
    elif words:
        state["nextDay"] = _date_number(max(today + timedelta(days=1), min(map(_due, words))))
    if notebook:
        state["cards"] = [_card(word) for word in words]
    return state


def _legacy_cards(cards, today):
    _require(isinstance(cards, list) and 0 < len(cards) <= LIMIT)
    seen = set()
    for item in reversed(cards):
        _require(isinstance(item, dict) and set(item) in ({"id", *FIELDS}, {"id", "review", *FIELDS}))
        ref = item["id"]
        _require(isinstance(ref, str) and re.fullmatch(
            r"(?:[a-f0-9]{32}|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})", ref))
        ref = str(UUID(ref))
        _require(ref not in seen)
        seen.add(ref)
        values = _values({name: item[name] for name in FIELDS})
        reviewed, interval = None, None
        if "review" in item:
            review = item["review"]
            _require(isinstance(review, dict) and set(review) == {"day", "interval"})
            day, interval = review["day"], review["interval"]
            _require(type(day) is int and 0 < day <= _date_number(today))
            _require(type(interval) is int and 1 <= interval <= 60)
            reviewed = EPOCH + timedelta(days=day)
        yield StudentWord(public_id=ref, word_key=_key(values), reviewed_on=reviewed,
                          interval_days=interval, **values)


def _import(owner, words, cards, today):
    incoming = list(_legacy_cards(cards, today))
    _require(len({word.word_key for word in incoming}) == len(incoming))
    known = set(db.session.scalars(select(StudentWord.public_id).where(
        StudentWord.user_id == owner, StudentWord.public_id.in_([word.public_id for word in incoming])
    )))
    existing = {word.word_key: word for word in words}
    for word in incoming:
        if word.public_id in known:
            continue
        word.user_id = owner
        other = existing.get(word.word_key)
        if other is not None:
            # Never replace account text. Retain a more recent review from a second browser.
            if word.reviewed_on and (not other.reviewed_on or word.reviewed_on > other.reviewed_on):
                other.reviewed_on, other.interval_days = word.reviewed_on, word.interval_days
                other.revision = (other.revision or 1) + 1
            if not other.example and word.example:
                other.example = word.example
                other.revision = (other.revision or 1) + 1
            _clear(word)
        else:
            _require(len(existing) < LIMIT, "full")
            existing[word.word_key] = word
        db.session.add(word)


def _clear(word):
    word.word_key = word.reviewed_on = word.interval_days = None
    word.term = word.meaning = word.example = ""


def mutate(owner, today, payload):
    """Caller has locked and reauthenticated this Student. Never accept a device snapshot as a write."""
    _require(isinstance(payload, dict))
    action = payload.get("action")
    fields = {"add": {"values"}, "edit": {"id", "revision", "values"},
              "remove": {"id", "revision"}, "rate": {"id", "revision", "day", "choice"},
              "import": {"cards"}}
    _require(isinstance(action, str) and action in fields and set(payload) == fields[action] | {"action"})
    words = db.session.scalars(_active(owner).with_for_update()).all()
    if action == "import":
        _import(owner, words, payload["cards"], today)
        return None
    word = None
    if action != "add":
        _require(isinstance(payload["id"], str) and type(payload["revision"]) is int)
        word = next((w for w in words if w.public_id == payload["id"]), None)
        _require(word and word.revision == payload["revision"], "changed")
    if action == "remove":
        _clear(word)
    elif action == "rate":
        _, _, card = _plan(words, today)
        _require(type(payload["day"]) is int and payload["day"] == _date_number(today)
                 and word is card, "changed")
        choice = payload["choice"]
        _require(isinstance(choice, str) and choice in _options(card))
        word.interval_days = _options(card)[choice]
        word.reviewed_on = today
    else:
        values = _values(payload["values"])
        key = _key(values)
        _require(not any(w is not word and w.word_key == key for w in words), "duplicate")
        if action == "add":
            _require(len(words) < LIMIT, "full")
            word = StudentWord(user_id=owner, public_id=str(uuid4()), word_key=key, **values)
            db.session.add(word)
            return word.public_id
        if key != word.word_key:
            if word.reviewed_on == today:
                word.interval_days = 1
            else:
                word.reviewed_on = word.interval_days = None
        word.word_key = key
        word.term, word.meaning, word.example = (values[name] for name in FIELDS)
    word.revision += 1
    return word.public_id
