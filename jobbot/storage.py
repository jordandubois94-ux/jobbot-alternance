"""Mémoire des offres déjà traitées (SQLite) : évite les doublons entre exécutions.

Statuts possibles d'une offre :
    rejected   écartée par le filtrage (la raison est conservée)
    kept       retenue, lettre pas encore écrite
    ready      lettre prête : à toi d'envoyer la candidature
    sent       candidature envoyée (marquée par `python -m jobbot envoyee NN`)
    failed     erreur pendant l'écriture de la lettre
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .models import JobOffer

STATUSES = ("rejected", "kept", "ready", "sent", "failed")

# Statuts de l'ancienne version (dépôt automatique) -> nouveaux statuts.
_OLD_STATUSES = {"generated": "ready", "skipped": "ready", "applied": "sent"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (
    key         TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    source      TEXT,
    url         TEXT,
    title       TEXT,
    company     TEXT,
    status      TEXT NOT NULL,
    reason      TEXT DEFAULT '',
    folder      TEXT DEFAULT '',
    payload     TEXT NOT NULL,
    first_seen  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_offers_status ON offers(status);
CREATE INDEX IF NOT EXISTS idx_offers_fingerprint ON offers(fingerprint);
-- Pistes (alternance / stage) qui ont déjà examiné chaque URL : une offre rejetée comme
-- « stage (pas une alternance) » doit quand même être examinée par la piste stage.
CREATE TABLE IF NOT EXISTS seen (
    key  TEXT NOT NULL,
    kind TEXT NOT NULL,
    PRIMARY KEY (key, kind)
);
"""


@dataclass
class StoredOffer:
    offer: JobOffer
    status: str
    reason: str
    folder: str
    first_seen: str
    updated_at: str


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class OfferStore:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        # Base créée avant les pistes : tout ce qui existe a été examiné comme alternance.
        self._db.execute("INSERT OR IGNORE INTO seen (key, kind) SELECT key, 'alternance' FROM offers")
        for old, new in _OLD_STATUSES.items():
            self._db.execute("UPDATE offers SET status = ? WHERE status = ?", (new, old))
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    # --- Lecture ---------------------------------------------------------
    def is_known(self, key: str, kind: str | None = None) -> bool:
        """Offre déjà traitée ? Avec `kind` : déjà examinée par CETTE piste, ou retenue par une autre
        (une offre retenue / envoyée n'est jamais réévaluée, pour ne pas écraser son statut)."""
        if kind is None:
            row = self._db.execute("SELECT 1 FROM offers WHERE key = ?", (key,)).fetchone()
            return row is not None
        row = self._db.execute(
            "SELECT 1 FROM seen WHERE key = ? AND kind = ? "
            "UNION SELECT 1 FROM offers WHERE key = ? AND status != 'rejected'",
            (key, kind, key),
        ).fetchone()
        return row is not None

    def is_duplicate(self, offer: JobOffer) -> bool:
        """Même entreprise + même titre déjà retenus sous une autre URL ?"""
        row = self._db.execute(
            "SELECT 1 FROM offers WHERE fingerprint = ? AND key != ? AND status != 'rejected'",
            (offer.fingerprint, offer.key),
        ).fetchone()
        return row is not None

    def get(self, key: str) -> StoredOffer | None:
        row = self._db.execute("SELECT * FROM offers WHERE key = ?", (key,)).fetchone()
        return self._to_stored(row) if row else None

    def list(self, *statuses: str) -> list[StoredOffer]:
        if statuses:
            marks = ",".join("?" for _ in statuses)
            rows = self._db.execute(
                f"SELECT * FROM offers WHERE status IN ({marks}) ORDER BY first_seen, key", statuses
            ).fetchall()
        else:
            rows = self._db.execute("SELECT * FROM offers ORDER BY first_seen, key").fetchall()
        return [self._to_stored(r) for r in rows]

    def counts(self) -> dict[str, int]:
        rows = self._db.execute("SELECT status, COUNT(*) AS n FROM offers GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    # --- Écriture --------------------------------------------------------
    def save(self, offer: JobOffer, status: str, reason: str = "", folder: str = "") -> None:
        if status not in STATUSES:
            raise ValueError(f"Statut inconnu : {status}")
        now = _now()
        self._db.execute(
            """
            INSERT INTO offers (key, fingerprint, source, url, title, company, status, reason,
                                folder, payload, first_seen, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                status = excluded.status, reason = excluded.reason,
                folder = CASE WHEN excluded.folder != '' THEN excluded.folder ELSE offers.folder END,
                payload = excluded.payload, updated_at = excluded.updated_at
            """,
            (offer.key, offer.fingerprint, offer.source, offer.url, offer.title, offer.company,
             status, reason, folder, json.dumps(offer.to_dict(), ensure_ascii=False), now, now),
        )
        self._db.execute("INSERT OR IGNORE INTO seen (key, kind) VALUES (?, ?)", (offer.key, offer.kind))
        self._db.commit()

    def update(self, key: str, *, status: str | None = None, reason: str | None = None,
               folder: str | None = None) -> None:
        if status is not None and status not in STATUSES:
            raise ValueError(f"Statut inconnu : {status}")
        sets, args = ["updated_at = ?"], [_now()]
        for column, value in (("status", status), ("reason", reason), ("folder", folder)):
            if value is not None:
                sets.append(f"{column} = ?")
                args.append(value)
        args.append(key)
        self._db.execute(f"UPDATE offers SET {', '.join(sets)} WHERE key = ?", args)
        self._db.commit()

    # --- Interne ---------------------------------------------------------
    @staticmethod
    def _to_stored(row: sqlite3.Row) -> StoredOffer:
        return StoredOffer(
            offer=JobOffer.from_dict(json.loads(row["payload"])),
            status=row["status"], reason=row["reason"], folder=row["folder"],
            first_seen=row["first_seen"], updated_at=row["updated_at"],
        )
