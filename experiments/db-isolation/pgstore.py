"""A Postgres-backed firm store for the demo agent (`pierre/agent/`), for the db-isolation experiment only.

The reads come from the committed fixture (the in-memory store's own methods). The three writes, `shortlist_list`
and `final_state` go to Postgres, on tables taken from the full system's DDL (its migration file,
not in this repo: `pgv_user_shortlist` and `pgv_saved_lists`) plus the smallest `pgv_users` table the foreign keys need.

Every place where this adapter copies the in-memory store instead of using the table as it is carries a
`COPIED:` comment; RESULTS.md lists them.

The agent code is unchanged: the tools pass `DEMO_USER_ID = 1`, and `user_row` maps that id onto the session's own
row (arm B). In arms A and C `user_row` is 1.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List, Optional

from pierre.agent.backend import DEMO_USER_ID, InMemoryFirmStore, _FIRST_ADDED_AT

# From the full system's migration file (not in this repo), unchanged except that pgv_users keeps only its key.
DDL = [
    """CREATE TABLE IF NOT EXISTS pgv_users (
        id SERIAL PRIMARY KEY
    )""",
    """CREATE TABLE IF NOT EXISTS pgv_user_shortlist (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES pgv_users(id) ON DELETE CASCADE,
        firm_slug VARCHAR(255) NOT NULL,
        notes TEXT,
        added_at TIMESTAMP DEFAULT NOW(),
        UNIQUE(user_id, firm_slug)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_pgv_user_shortlist_user_id ON pgv_user_shortlist (user_id)",
    """CREATE TABLE IF NOT EXISTS pgv_saved_lists (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES pgv_users(id) ON DELETE CASCADE,
        name VARCHAR(255) NOT NULL,
        firm_slugs TEXT[] NOT NULL DEFAULT '{}',
        created_at TIMESTAMP DEFAULT NOW()
    )""",
    "CREATE INDEX IF NOT EXISTS ix_pgv_saved_lists_user_id ON pgv_saved_lists (user_id)",
]


class PostgresFirmStore(InMemoryFirmStore):
    """One instance per session: its own connection (autocommit), and the user row its tools write as."""

    def __init__(self, conn: Any, user_row: int) -> None:
        super().__init__()
        self._conn = conn
        self._user_row = user_row

    def _row(self, user_id: int) -> int:
        self._check_user(user_id)  # the tools only ever pass DEMO_USER_ID
        return self._user_row

    def shortlist_add(self, user_id: int, firm_slug: str, notes: Optional[str]) -> int:
        uid = self._row(user_id)
        with self._lock, self._conn.cursor() as cur:
            # The table's own upsert. Note: ON CONFLICT still draws a value from the SERIAL, the in-memory store does not.
            cur.execute(
                "INSERT INTO pgv_user_shortlist (user_id, firm_slug, notes) VALUES (%s, %s, %s) "
                "ON CONFLICT (user_id, firm_slug) DO UPDATE SET notes = EXCLUDED.notes RETURNING id",
                (uid, firm_slug, notes),
            )
            return int(cur.fetchone()[0])

    def shortlist_list(self, user_id: int) -> List[Dict[str, Any]]:
        uid = self._row(user_id)
        with self._lock, self._conn.cursor() as cur:
            # COPIED: newest first, as the in-memory store's reversed insertion order (ids rise with inserts here).
            cur.execute(
                "SELECT id, firm_slug, notes FROM pgv_user_shortlist WHERE user_id = %s ORDER BY id DESC", (uid,)
            )
            rows = cur.fetchall()
        out = []
        for sid, slug, notes in rows:
            firm = self._firms.get(slug) or {}  # COPIED: name, description, status from the fixture, not a join
            out.append(
                {
                    "id": sid,
                    "firm_slug": slug,
                    "firm_name": firm.get("firm_name"),
                    "description": firm.get("description"),
                    "firm_status": "active" if firm else None,
                    "notes": notes,
                    # COPIED: added_at from the row id, as the recordings saw it; the column holds NOW().
                    "added_at": _FIRST_ADDED_AT + timedelta(seconds=sid),
                }
            )
        return out

    def shortlist_remove(self, user_id: int, firm_slug: str) -> int:
        uid = self._row(user_id)
        with self._lock, self._conn.cursor() as cur:
            cur.execute("DELETE FROM pgv_user_shortlist WHERE user_id = %s AND firm_slug = %s", (uid, firm_slug))
            return cur.rowcount

    def saved_list_create(self, user_id: int, name: str, firm_slugs: List[str]) -> int:
        uid = self._row(user_id)
        with self._lock, self._conn.cursor() as cur:
            # The table as it is: a second list with the same name is a second row. The slugs are stored sorted and
            # without duplicates. COPIED: that normalisation is the in-memory store's.
            cur.execute(
                "INSERT INTO pgv_saved_lists (user_id, name, firm_slugs) VALUES (%s, %s, %s) RETURNING id",
                (uid, name, sorted(set(firm_slugs))),
            )
            return int(cur.fetchone()[0])

    def final_state(self) -> Dict[str, Any]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute("SELECT firm_slug FROM pgv_user_shortlist WHERE user_id = %s ORDER BY id", (self._user_row,))
            shortlist = [r[0] for r in cur.fetchall()]
            cur.execute(
                "SELECT name, firm_slugs FROM pgv_saved_lists WHERE user_id = %s ORDER BY id", (self._user_row,)
            )
            saved: Dict[str, List[str]] = {}
            for name, slugs in cur.fetchall():
                saved[name] = list(slugs)  # COPIED: the latest row of a name wins, as the in-memory overwrite
        state: Dict[str, Any] = {}
        if shortlist:
            state["shortlist"] = shortlist
        if saved:
            state["saved_lists"] = saved
        return state


assert DEMO_USER_ID == 1
