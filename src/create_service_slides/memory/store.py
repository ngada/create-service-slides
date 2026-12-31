"""Persistent long-term church memory store backed by SQLite (with PII scrubbing).

Stores anonymized, cross-week operational knowledge across Sunday services:
- Church formatting preferences (Bible version NRSVA, target font size 40 pt)
- Historical hymn rotation (tracks recently sung hymns by service date)
- Semantic recall over past service notes and seasonal themes

All written fields pass through ``PIIRedactor`` before persistence so personal
member names (birthdays, readers, prayer requests), emails, phone numbers, and
bank details are never written to long-term memory.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from create_service_slides.observability.pii_redactor import PIIRedactor, get_pii_redactor

_WORD_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> Counter[str]:
    return Counter(_WORD_RE.findall(text.lower()))


def _cosine_similarity(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    dot = sum(a[k] * b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class PersistentChurchMemoryStore:
    """SQLite-backed long-term memory store with PII scrubbing and semantic recall."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        redactor: PIIRedactor | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._redactor = redactor or get_pii_redactor()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS church_preferences (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS service_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    service_date TEXT NOT NULL,
                    sermon_title TEXT NOT NULL,
                    has_communion INTEGER NOT NULL,
                    hymns_json TEXT NOT NULL,
                    scriptures_json TEXT NOT NULL,
                    summary_text TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def set_preference(self, key: str, value: Any) -> None:
        """Persist a church preference after redacting any accidental PII."""
        safe_val = self._redactor.redact_value(value, key_name=key)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO church_preferences (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(safe_val, ensure_ascii=False), now),
            )

    def get_preference(self, key: str, default: Any = None) -> Any:
        """Retrieve a stored church preference."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM church_preferences WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        return json.loads(row["value_json"])

    def record_service_summary(
        self,
        *,
        service_date: str,
        sermon_title: str,
        has_communion: bool,
        hymns: list[str],
        scriptures: list[str],
        summary_text: str,
    ) -> int:
        """Persist an anonymized weekly service record for future recall."""
        safe_sermon = self._redactor.redact_text(sermon_title).redacted_text
        safe_summary = self._redactor.redact_text(summary_text).redacted_text
        safe_hymns = self._redactor.redact_value(hymns)
        safe_scriptures = self._redactor.redact_value(scriptures)
        now = datetime.now(timezone.utc).isoformat()

        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO service_history (
                    service_date, sermon_title, has_communion,
                    hymns_json, scriptures_json, summary_text, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    service_date,
                    safe_sermon,
                    1 if has_communion else 0,
                    json.dumps(safe_hymns, ensure_ascii=False),
                    json.dumps(safe_scriptures, ensure_ascii=False),
                    safe_summary,
                    now,
                ),
            )
            return int(cur.lastrowid or 0)

    def get_recent_hymns(self, *, limit_services: int = 4) -> list[dict[str, Any]]:
        """Return hymns sung in recent services to support rotation awareness."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT service_date, hymns_json
                FROM service_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit_services,),
            ).fetchall()
        return [
            {
                "service_date": row["service_date"],
                "hymns": json.loads(row["hymns_json"]),
            }
            for row in rows
        ]

    def search_memories(self, query: str, *, top_k: int = 3) -> list[dict[str, Any]]:
        """Retrieve past service memories ranked by cosine similarity to ``query``."""
        query_vec = _tokenize(query)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, service_date, sermon_title, has_communion,
                       hymns_json, scriptures_json, summary_text
                FROM service_history
                ORDER BY id DESC
                LIMIT 100
                """
            ).fetchall()

        scored: list[tuple[float, dict[str, Any]]] = []
        for row in rows:
            doc_text = " ".join(
                [
                    row["service_date"],
                    row["sermon_title"],
                    row["hymns_json"],
                    row["scriptures_json"],
                    row["summary_text"],
                ]
            )
            score = _cosine_similarity(query_vec, _tokenize(doc_text))
            if score > 0.0:
                scored.append(
                    (
                        round(score, 4),
                        {
                            "id": row["id"],
                            "service_date": row["service_date"],
                            "sermon_title": row["sermon_title"],
                            "has_communion": bool(row["has_communion"]),
                            "hymns": json.loads(row["hymns_json"]),
                            "scriptures": json.loads(row["scriptures_json"]),
                            "summary_text": row["summary_text"],
                            "score": round(score, 4),
                        },
                    )
                )
        scored.sort(key=lambda item: item[0], reverse=True)
        return [item[1] for item in scored[:top_k]]
