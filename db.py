"""SQLite storage. Markdown is stored, never HTML."""
import secrets
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, agent TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS renders(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), number INTEGER NOT NULL,
  title TEXT NOT NULL, subtitle TEXT, section TEXT, markdown TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(session_id, number));
"""
SUMMARY = "id, session_id, number, title, created_at"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(5)}"


class DB:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(self._connect()) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
        path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _all(self, sql: str, *args) -> list[dict]:
        with closing(self._connect()) as con:
            return [dict(r) for r in con.execute(sql, args)]

    def create_session(self, name: str, agent: str | None) -> str:
        sid = _id("s")
        self._all("INSERT INTO sessions VALUES(?,?,?,?)", sid, name, agent, _now())
        return sid

    def has_session(self, sid: str) -> bool:
        return bool(self._all("SELECT 1 FROM sessions WHERE id=?", sid))

    def add_render(self, sid: str, title: str, subtitle, section, markdown: str) -> dict:
        rid = _id("r")
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")  # number is assigned inside the write lock
            number = con.execute(
                "SELECT COALESCE(MAX(number),0)+1 FROM renders WHERE session_id=?", (sid,)
            ).fetchone()[0]
            created = _now()
            con.execute(
                "INSERT INTO renders VALUES(?,?,?,?,?,?,?,?)",
                (rid, sid, number, title, subtitle, section, markdown, created),
            )
            con.execute("COMMIT")
        return {"id": rid, "session_id": sid, "number": number, "title": title, "created_at": created}

    def sessions(self) -> list[dict]:
        return self._all(
            "SELECT s.*, COUNT(r.id) AS render_count, COALESCE(MAX(r.created_at), s.created_at) AS last_activity "
            "FROM sessions s LEFT JOIN renders r ON r.session_id=s.id GROUP BY s.id ORDER BY last_activity DESC"
        )

    def session_renders(self, sid: str) -> list[dict]:
        return self._all(f"SELECT {SUMMARY} FROM renders WHERE session_id=? ORDER BY number DESC", sid)

    def all_renders(self) -> list[dict]:
        return self._all(f"SELECT {SUMMARY} FROM renders ORDER BY created_at DESC")

    def render(self, rid: str) -> dict | None:
        rows = self._all("SELECT * FROM renders WHERE id=?", rid)
        return rows[0] if rows else None
