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
CREATE TABLE IF NOT EXISTS render_versions(
  render_id TEXT NOT NULL REFERENCES renders(id), version INTEGER NOT NULL, title TEXT NOT NULL,
  subtitle TEXT, section TEXT, markdown TEXT NOT NULL, updated_at TEXT,
  PRIMARY KEY(render_id, version));
"""
# columns added after the first release; older databases get them on startup
ADDED_COLUMNS = {"version": "INTEGER NOT NULL DEFAULT 1", "updated_at": "TEXT"}
SUMMARY = "id, session_id, number, title, created_at, version"
CONTENT = "title, subtitle, section, markdown, updated_at"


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
            existing = {row["name"] for row in con.execute("PRAGMA table_info(renders)")}
            for column, kind in ADDED_COLUMNS.items():
                if column not in existing:
                    con.execute(f"ALTER TABLE renders ADD COLUMN {column} {kind}")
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
                "INSERT INTO renders(id, session_id, number, title, subtitle, section, markdown, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (rid, sid, number, title, subtitle, section, markdown, created),
            )
            con.execute("COMMIT")
        return {"id": rid, "session_id": sid, "number": number, "title": title, "created_at": created, "version": 1}

    def sessions(self) -> list[dict]:
        return self._all(
            "SELECT s.*, COUNT(r.id) AS render_count, COALESCE(MAX(COALESCE(r.updated_at, r.created_at)), s.created_at) AS last_activity "
            "FROM sessions s LEFT JOIN renders r ON r.session_id=s.id GROUP BY s.id ORDER BY last_activity DESC"
        )

    def session_renders(self, sid: str) -> list[dict]:
        return self._all(f"SELECT {SUMMARY} FROM renders WHERE session_id=? ORDER BY number DESC", sid)

    def all_renders(self) -> list[dict]:
        return self._all(f"SELECT {SUMMARY} FROM renders ORDER BY created_at DESC")

    def render(self, rid: str, version: int | None = None) -> dict | None:
        """The latest content, or an earlier version of it. latest_version is always included."""
        rows = self._all("SELECT * FROM renders WHERE id=?", rid)
        if not rows:
            return None
        row = {**rows[0], "latest_version": rows[0]["version"]}
        if version is None or version == row["version"]:
            return row
        old = self._all(f"SELECT {CONTENT} FROM render_versions WHERE render_id=? AND version=?", rid, version)
        return {**row, **old[0], "version": version} if old else None

    def update_render(self, rid: str, expected_version: int, title: str, subtitle, section, markdown: str) -> dict:
        """Archives the current content and saves the new one in a single transaction."""
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            archived = con.execute(
                f"INSERT INTO render_versions(render_id, version, {CONTENT}) "
                f"SELECT id, version, {CONTENT} FROM renders WHERE id=? AND version=?",
                (rid, expected_version),
            ).rowcount
            if archived != 1:
                con.execute("ROLLBACK")
                raise RuntimeError("The render changed while it was being updated.")
            con.execute(
                "UPDATE renders SET title=?, subtitle=?, section=?, markdown=?, version=version+1, updated_at=? "
                "WHERE id=?",
                (title, subtitle, section, markdown, _now(), rid),
            )
            con.execute("COMMIT")
        return self.render(rid)
