"""Study session — spaced-repetition-lite for Rama v4 learning environments.

Flashcards can be authored manually or *generated from claims/evidence*
(OWIS ``v4_claims`` / ``v4_evidence_links`` shape): each claim becomes a card
whose front is the claim prompt and whose back carries the claim text,
epistemic status and supporting sources — model output stays reviewable,
never silently authoritative.

Scheduling is SM-2-lite: per-card ``ease`` factor, ``interval_days``,
``repetitions`` and ``due_at``; ``review(quality 0-5)`` updates state and
appends an immutable review-log row. Mastery metrics are derived, never
stored as a single lie:

- card mastery ∈ [0,1] from ease × log-scaled interval × streak;
- deck mastery = mean card mastery weighted by due pressure;
- retention estimate = share of reviews graded ≥3.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, UTC
from typing import Any
from collections.abc import Iterable, Mapping, Sequence

from ._common import (LearningService, actor_id, dumps, loads, new_id, utcnow)

QUALITY_MIN, QUALITY_MAX = 0, 5
MASTERED_INTERVAL_DAYS = 21.0
MASTERED_REPS = 4

DDL = """
CREATE TABLE IF NOT EXISTS ls_decks (
    deck_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    org_id TEXT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source_kind TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ls_decks_owner ON ls_decks(owner_id);

CREATE TABLE IF NOT EXISTS ls_cards (
    card_id TEXT PRIMARY KEY,
    deck_id TEXT NOT NULL REFERENCES ls_decks(deck_id) ON DELETE CASCADE,
    owner_id TEXT NOT NULL,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    tags_json TEXT NOT NULL DEFAULT '[]',
    source_claim_id TEXT,
    ease REAL NOT NULL DEFAULT 2.5,
    interval_days REAL NOT NULL DEFAULT 0.0,
    repetitions INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    last_reviewed_at TEXT,
    suspended INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ls_cards_deck ON ls_cards(deck_id);
CREATE INDEX IF NOT EXISTS idx_ls_cards_due ON ls_cards(owner_id, due_at);

CREATE TABLE IF NOT EXISTS ls_reviews (
    review_id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL,
    deck_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    quality INTEGER NOT NULL,
    ease_after REAL NOT NULL,
    interval_after REAL NOT NULL,
    reviewed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ls_reviews_card ON ls_reviews(card_id);
CREATE INDEX IF NOT EXISTS idx_ls_reviews_user ON ls_reviews(user_id, deck_id);
"""


class StudyError(Exception):
    """Base error for the study slice."""


class DeckNotFoundError(StudyError, LookupError):
    pass


class CardNotFoundError(StudyError, LookupError):
    pass


class StudySession(LearningService):
    """Actor-first spaced-repetition study sessions over flashcard decks."""

    DDL = DDL

    # -------------------------------------------------------------- helpers
    def _deck_for(self, conn, deck_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM ls_decks WHERE deck_id=?",
                           (deck_id,)).fetchone()
        if row is None:
            raise DeckNotFoundError(f"Deck {deck_id} was not found.")
        return dict(row)

    def _can_access_deck(self, deck: Mapping[str, Any],
                         actor: Mapping[str, Any]) -> bool:
        uid = actor_id(actor)
        if deck["owner_id"] == uid:
            return True
        org = deck.get("org_id")
        return org is not None and org == actor.get("org_id")

    def _get_card_row(self, conn, card_id: str):
        row = conn.execute("SELECT * FROM ls_cards WHERE card_id=?",
                           (card_id,)).fetchone()
        if row is None:
            raise CardNotFoundError(f"Card {card_id} was not found.")
        return row

    @staticmethod
    def _card_to_dict(row) -> dict[str, Any]:
        d = dict(row)
        d["payload"] = loads(d.pop("payload_json", "{}"), {})
        d["tags"] = loads(d.pop("tags_json", "[]"), [])
        d["suspended"] = bool(d.get("suspended"))
        return d

    @staticmethod
    def _deck_to_dict(row) -> dict[str, Any]:
        return dict(row)

    # ---------------------------------------------------------------- decks
    def create_deck(self, actor: Mapping[str, Any], title: str, *,
                    description: str = "",
                    source_kind: str = "manual") -> dict[str, Any]:
        uid = actor_id(actor)
        title = (title or "").strip()
        if not title:
            raise ValueError("Deck title is required.")
        now = utcnow()
        deck_id = new_id("deck")
        with self._lock, self.connect() as conn:
            conn.execute(
                "INSERT INTO ls_decks (deck_id, owner_id, org_id, title,"
                " description, source_kind, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (deck_id, uid, actor.get("org_id"), title[:300],
                 description[:2000], source_kind[:40], now, now))
        return self.get_deck(actor, deck_id)

    def get_deck(self, actor: Mapping[str, Any], deck_id: str) -> dict[str, Any]:
        actor_id(actor)
        with self.connect() as conn:
            deck = self._deck_for(conn, deck_id)
            if not self._can_access_deck(deck, actor):
                raise DeckNotFoundError(f"Deck {deck_id} was not found.")
            count = conn.execute(
                "SELECT COUNT(*) c FROM ls_cards WHERE deck_id=?",
                (deck_id,)).fetchone()["c"]
        deck["card_count"] = count
        return deck

    def list_decks(self, actor: Mapping[str, Any], *,
                   limit: int = 100) -> list[dict[str, Any]]:
        uid = actor_id(actor)
        org = actor.get("org_id")
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM ls_decks WHERE owner_id=? OR"
                " (org_id IS NOT NULL AND org_id=?)"
                " ORDER BY updated_at DESC LIMIT ?",
                (uid, org, max(1, min(limit, 500)))).fetchall()
            out = []
            for r in rows:
                d = self._deck_to_dict(r)
                d["card_count"] = conn.execute(
                    "SELECT COUNT(*) c FROM ls_cards WHERE deck_id=?",
                    (d["deck_id"],)).fetchone()["c"]
                out.append(d)
        return out

    # ---------------------------------------------------------------- cards
    def add_card(self, actor: Mapping[str, Any], deck_id: str, front: str,
                 back: str, *, payload: Mapping[str, Any] | None = None,
                 tags: Sequence[str] | None = None,
                 source_claim_id: str | None = None,
                 card_id: str | None = None) -> dict[str, Any]:
        uid = actor_id(actor)
        front = (front or "").strip()
        back = (back or "").strip()
        if not front or not back:
            raise ValueError("Card front and back are required.")
        if len(front) > 4000 or len(back) > 8000:
            raise ValueError("Card front/back too long.")
        now = utcnow()
        cid = card_id or new_id("card")
        with self._lock, self.connect() as conn:
            deck = self._deck_for(conn, deck_id)
            if deck["owner_id"] != uid:
                raise DeckNotFoundError(f"Deck {deck_id} was not found.")
            conn.execute(
                "INSERT INTO ls_cards (card_id, deck_id, owner_id, front,"
                " back, payload_json, tags_json, source_claim_id, due_at,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (cid, deck_id, uid, front, back, dumps(payload or {}),
                 dumps(list(tags or [])), source_claim_id, now, now, now))
            conn.execute("UPDATE ls_decks SET updated_at=? WHERE deck_id=?",
                         (now, deck_id))
        return self.get_card(actor, cid)

    def get_card(self, actor: Mapping[str, Any], card_id: str) -> dict[str, Any]:
        uid = actor_id(actor)
        with self.connect() as conn:
            row = self._get_card_row(conn, card_id)
            card = self._card_to_dict(row)
            if card["owner_id"] != uid:
                # cards inherit deck visibility (org-shared decks)
                deck = self._deck_for(conn, card["deck_id"])
                if not self._can_access_deck(deck, actor):
                    raise CardNotFoundError(f"Card {card_id} was not found.")
        return card

    def list_cards(self, actor: Mapping[str, Any], deck_id: str, *,
                   limit: int = 500) -> list[dict[str, Any]]:
        uid = actor_id(actor)
        with self.connect() as conn:
            deck = self._deck_for(conn, deck_id)
            if not self._can_access_deck(deck, actor):
                raise DeckNotFoundError(f"Deck {deck_id} was not found.")
            rows = conn.execute(
                "SELECT * FROM ls_cards WHERE deck_id=? ORDER BY created_at"
                " LIMIT ?", (deck_id, max(1, min(limit, 2000)))).fetchall()
        return [self._card_to_dict(r) for r in rows]

    # ------------------------------------------------- claim/evidence → cards
    @staticmethod
    def _claim_to_card(claim: Mapping[str, Any],
                       evidence: Mapping[str, Any] | None) -> dict[str, str]:
        """Derive a flashcard from a claim dict (+ optional evidence map).

        ``claim`` shape (OWIS ``v4_claims``): ``claim_id``, ``text`` (or
        ``statement``), ``epistemic_status``, optional ``question``/``prompt``
        and ``topic``. ``evidence`` may be a list of source dicts or the
        output of ``EvidenceService.claim_evidence_summary``.
        """
        text = str(claim.get("text") or claim.get("statement") or "").strip()
        if not text:
            raise ValueError("claim requires non-empty text/statement")
        front = str(claim.get("question") or claim.get("prompt") or text)
        sources = []
        if evidence:
            if isinstance(evidence, Mapping):
                sources = list(evidence.get("sources") or
                               evidence.get("links") or [])
            elif isinstance(evidence, Sequence) and not isinstance(
                    evidence, (str, bytes)):
                sources = list(evidence)
        back_lines = [text]
        status = claim.get("epistemic_status")
        if status:
            back_lines.append(f"Status: {status}")
        if claim.get("topic"):
            back_lines.append(f"Topic: {claim['topic']}")
        if sources:
            back_lines.append("Evidence:")
            for s in sources[:8]:
                if isinstance(s, Mapping):
                    label = s.get("title") or s.get("source_id") or \
                        s.get("url") or "source"
                    back_lines.append(f"- {label}")
                else:
                    back_lines.append(f"- {s}")
        return {"front": front[:4000], "back": "\n".join(back_lines)[:8000]}

    def generate_cards(self, actor: Mapping[str, Any], deck_id: str,
                       claims: Iterable[Mapping[str, Any]], *,
                       evidence_by_claim: Mapping[str,
                                                  Any] | None = None,
                       tags: Sequence[str] | None = None) -> list[dict]:
        """Generate flashcards from claims (+ optional evidence per claim).

        ``claims`` items need ``text``/``statement``; ``evidence_by_claim``
        maps ``claim_id`` → evidence list/summary. Invalid claims are skipped
        (recorded in the returned dict under ``skipped``).
        """
        uid = actor_id(actor)
        ev = evidence_by_claim or {}
        created, skipped = [], []
        for claim in claims or []:
            claim_id = str((claim or {}).get("claim_id") or "")
            try:
                card_text = self._claim_to_card(claim, ev.get(claim_id))
            except ValueError:
                skipped.append(claim_id or "<unidentified>")
                continue
            card = self.add_card(
                actor, deck_id, card_text["front"], card_text["back"],
                payload={"generated_from": "claim",
                         "epistemic_status":
                             claim.get("epistemic_status"),
                         "topic": claim.get("topic")},
                tags=list(tags or []),
                source_claim_id=claim_id or None)
            created.append(card)
        return {"deck_id": deck_id, "created": created,
                "created_count": len(created), "skipped": skipped}

    # --------------------------------------------------------------- reviews
    @staticmethod
    def _schedule(card: Mapping[str, Any], quality: int) -> tuple[float, float, int, str]:
        """SM-2-lite: returns (ease, interval_days, repetitions, due_at)."""
        ease = float(card.get("ease") or 2.5)
        reps = int(card.get("repetitions") or 0)
        interval = float(card.get("interval_days") or 0.0)
        q = max(QUALITY_MIN, min(QUALITY_MAX, int(quality)))
        if q < 3:
            reps = 0
            interval = 1.0
        else:
            ease = max(1.3, ease + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)))
            if reps == 0:
                interval = 1.0
            elif reps == 1:
                interval = 3.0
            else:
                interval = min(interval * ease, 365.0)
            reps += 1
        due = datetime.now(UTC) + timedelta(days=interval)
        return ease, interval, reps, due.isoformat(timespec="seconds")

    def review(self, actor: Mapping[str, Any], card_id: str, quality: int,
               *, deck_id: str | None = None) -> dict[str, Any]:
        """Grade a card 0–5 (SM-2): <3 resets progress, ≥3 schedules ahead."""
        uid = actor_id(actor)
        q = int(quality)
        if q < QUALITY_MIN or q > QUALITY_MAX:
            raise ValueError(f"quality must be {QUALITY_MIN}–{QUALITY_MAX}")
        now = utcnow()
        with self._lock, self.connect() as conn:
            row = self._get_card_row(conn, card_id)
            card = self._card_to_dict(row)
            if card["owner_id"] != uid:
                deck = self._deck_for(conn, card["deck_id"])
                if not self._can_access_deck(deck, actor):
                    raise CardNotFoundError(f"Card {card_id} was not found.")
            if deck_id and deck_id != card["deck_id"]:
                raise ValueError("card does not belong to deck_id")
            ease, interval, reps, due = self._schedule(card, q)
            conn.execute(
                "UPDATE ls_cards SET ease=?, interval_days=?,"
                " repetitions=?, due_at=?, last_reviewed_at=?,"
                " suspended=0, updated_at=? WHERE card_id=?",
                (ease, interval, reps, due, now, now, card_id))
            conn.execute(
                "INSERT INTO ls_reviews (review_id, card_id, deck_id,"
                " user_id, quality, ease_after, interval_after,"
                " reviewed_at) VALUES (?,?,?,?,?,?,?,?)",
                (new_id("rev"), card_id, card["deck_id"], uid, q, ease,
                 interval, now))
            conn.execute("UPDATE ls_decks SET updated_at=? WHERE deck_id=?",
                         (now, card["deck_id"]))
        return {"card_id": card_id, "quality": q, "ease": ease,
                "interval_days": interval, "repetitions": reps,
                "due_at": due, "mastered": self._is_mastered(interval, reps)}

    @staticmethod
    def _is_mastered(interval_days: float, reps: int) -> bool:
        return interval_days >= MASTERED_INTERVAL_DAYS and \
            reps >= MASTERED_REPS

    # ------------------------------------------------------------ due queue
    def due_cards(self, actor: Mapping[str, Any], *, deck_id: str | None = None,
                  limit: int = 50, include_suspended: bool = False) -> list[dict]:
        """Cards due for review now (unsuspended unless requested)."""
        uid = actor_id(actor)
        now = utcnow()
        sql = ("SELECT c.* FROM ls_cards c JOIN ls_decks d ON"
               " c.deck_id=d.deck_id WHERE c.owner_id=? AND c.due_at<=?"
               + ("" if include_suspended else " AND c.suspended=0")
               + (" AND c.deck_id=?" if deck_id else "")
               + " ORDER BY c.due_at LIMIT ?")
        params: list[Any] = [uid, now]
        if deck_id:
            params.append(deck_id)
        params.append(max(1, min(limit, 500)))
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._card_to_dict(r) for r in rows]

    def study_queue(self, actor: Mapping[str, Any], deck_id: str, *,
                    limit: int = 20) -> dict[str, Any]:
        """A study session: due cards for one deck + deck mastery summary."""
        queue = self.due_cards(actor, deck_id=deck_id, limit=limit)
        return {"deck_id": deck_id, "cards": queue,
                "count": len(queue),
                "mastery": self.mastery(actor, deck_id)}

    def suspend_card(self, actor: Mapping[str, Any], card_id: str,
                     suspended: bool = True) -> dict[str, Any]:
        uid = actor_id(actor)
        with self._lock, self.connect() as conn:
            row = self._get_card_row(conn, card_id)
            card = self._card_to_dict(row)
            if card["owner_id"] != uid:
                raise CardNotFoundError(f"Card {card_id} was not found.")
            conn.execute("UPDATE ls_cards SET suspended=?, updated_at=?"
                         " WHERE card_id=?", (int(suspended), utcnow(),
                                              card_id))
        card["suspended"] = suspended
        return card

    # -------------------------------------------------------------- mastery
    @staticmethod
    def _card_mastery(card: Mapping[str, Any]) -> float:
        """Card mastery ∈ [0,1]: interval progress + ease + streak."""
        interval = min(float(card.get("interval_days") or 0.0), 365.0)
        reps = int(card.get("repetitions") or 0)
        ease = float(card.get("ease") or 2.5)
        if StudySession._is_mastered(interval, reps):
            base = 0.85
        else:
            base = min(0.8, 0.15 * math.log1p(reps) +
                       min(interval, 30.0) / 60.0)
        ease_bonus = min(0.15, max(0.0, (ease - 1.3) * 0.1))
        return round(min(1.0, base + ease_bonus), 4)

    def mastery(self, actor: Mapping[str, Any], deck_id: str) -> dict[str, Any]:
        """Aggregate mastery metrics for a deck (derived, per-user)."""
        uid = actor_id(actor)
        now = utcnow()
        with self.connect() as conn:
            deck = self._deck_for(conn, deck_id)
            if not self._can_access_deck(deck, actor):
                raise DeckNotFoundError(f"Deck {deck_id} was not found.")
            cards = [self._card_to_dict(r) for r in conn.execute(
                "SELECT * FROM ls_cards WHERE deck_id=? AND suspended=0",
                (deck_id,)).fetchall()]
            reviews = conn.execute(
                "SELECT quality FROM ls_reviews WHERE deck_id=? AND"
                " user_id=?", (deck_id, uid)).fetchall()
        total = len(cards)
        if not total:
            return {"deck_id": deck_id, "total_cards": 0,
                    "mastery_score": 0.0, "due_count": 0,
                    "mastered_count": 0, "retention_rate": None}
        due = sum(1 for c in cards
                  if (c.get("due_at") or now) <= now)
        mastered = sum(1 for c in cards
                       if self._is_mastered(float(c.get("interval_days")
                                                    or 0.0),
                                            int(c.get("repetitions") or 0)))
        score = sum(self._card_mastery(c) for c in cards) / total
        retention = (sum(1 for r in reviews if r["quality"] >= 3)
                     / len(reviews)) if reviews else None
        return {
            "deck_id": deck_id,
            "total_cards": total,
            "due_count": due,
            "mastered_count": mastered,
            "mastery_score": round(score, 4),
            "retention_rate": (round(retention, 4)
                               if retention is not None else None),
            "review_count": len(reviews),
        }
