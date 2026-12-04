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
CREATE TABLE IF NOT EXISTS narrations(
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), title TEXT NOT NULL,
  root TEXT NOT NULL, base TEXT, ref TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT,
  number INTEGER, rev INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS narration_files(
  id INTEGER PRIMARY KEY AUTOINCREMENT, narration_id TEXT NOT NULL REFERENCES narrations(id),
  path TEXT NOT NULL, old_text TEXT, new_text TEXT, UNIQUE(narration_id, path));
CREATE TABLE IF NOT EXISTS narration_steps(
  id TEXT PRIMARY KEY, narration_id TEXT NOT NULL REFERENCES narrations(id), position INTEGER NOT NULL,
  say TEXT NOT NULL, markdown TEXT, parts TEXT, file_id INTEGER REFERENCES narration_files(id), start INTEGER, end INTEGER,
  starts TEXT, side TEXT, chapter TEXT, audio TEXT NOT NULL DEFAULT 'pending', duration REAL,
  rev INTEGER NOT NULL DEFAULT 0, exclude_from_video INTEGER NOT NULL DEFAULT 0, ends TEXT,
  UNIQUE(narration_id, position));
CREATE TABLE IF NOT EXISTS render_moves(
  render_id TEXT PRIMARY KEY, narration_id TEXT NOT NULL REFERENCES narrations(id));
"""
# columns added after the first release; older databases get them on startup
ADDED_COLUMNS = {"version": "INTEGER NOT NULL DEFAULT 1", "updated_at": "TEXT"}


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
            if "number" not in {row["name"] for row in con.execute("PRAGMA table_info(narrations)")}:
                con.execute("ALTER TABLE narrations ADD COLUMN number INTEGER")
            for column in ("markdown", "parts"):
                if column not in {row["name"] for row in con.execute("PRAGMA table_info(narration_steps)")}:
                    con.execute(f"ALTER TABLE narration_steps ADD COLUMN {column} TEXT")
            if "exclude_from_video" not in {row["name"] for row in con.execute("PRAGMA table_info(narration_steps)")}:
                con.execute("ALTER TABLE narration_steps ADD COLUMN exclude_from_video INTEGER NOT NULL DEFAULT 0")
            if "ends" not in {row["name"] for row in con.execute("PRAGMA table_info(narration_steps)")}:
                con.execute("ALTER TABLE narration_steps ADD COLUMN ends TEXT")
            for table in ("narrations", "narration_steps"):  # rev: lets the page fetch only what changed
                if "rev" not in {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN rev INTEGER NOT NULL DEFAULT 0")
            # narrations made before they shared the session's numbering go after what is already there
            con.execute("BEGIN IMMEDIATE")
            for row in con.execute(
                "SELECT id, session_id FROM narrations WHERE number IS NULL ORDER BY created_at"
            ).fetchall():
                con.execute("UPDATE narrations SET number=? WHERE id=?",
                            (self._next_number(con, row["session_id"]), row["id"]))
            con.execute("COMMIT")
            self._move_renders(con)
        path.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        return con

    @staticmethod
    def _next_number(con, sid: str) -> int:
        """Renders and narrations share one number sequence per session. Call inside a write transaction."""
        return con.execute(
            "SELECT COALESCE(MAX(number),0)+1 FROM (SELECT number FROM renders WHERE session_id=? "
            "UNION ALL SELECT number FROM narrations WHERE session_id=?)", (sid, sid)
        ).fetchone()[0]

    def _move_renders(self, con) -> None:
        """Each old render becomes a narration of one markdown card: its latest content, the same number and
        session. A render already moved is skipped, so this is safe on every start. The renders rows are kept."""
        for r in con.execute(
            "SELECT * FROM renders WHERE id NOT IN (SELECT render_id FROM render_moves) ORDER BY created_at"
        ).fetchall():
            nid, title = _id("n"), r["title"]
            markdown = f"*{r['subtitle']}*\n\n{r['markdown']}" if r["subtitle"] else r["markdown"]
            say = (title if title.endswith((".", "!", "?")) else title + ".")[:600]
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT INTO narrations(id, session_id, title, root, base, ref, status, created_at, updated_at, number, rev) "
                "VALUES(?,?,?,'',NULL,NULL,'open',?,?,?,0)",
                (nid, r["session_id"], title, r["created_at"], r["updated_at"] or r["created_at"], r["number"]),
            )
            con.execute(
                "INSERT INTO narration_steps(id, narration_id, position, say, markdown, audio, rev, exclude_from_video) "
                "VALUES(?,?,1,?,?,'pending',0,0)",
                (_id("st"), nid, say, markdown),
            )
            con.execute("INSERT INTO render_moves(render_id, narration_id) VALUES(?,?)", (r["id"], nid))
            con.execute("COMMIT")

    def _all(self, sql: str, *args) -> list[dict]:
        with closing(self._connect()) as con:
            return [dict(r) for r in con.execute(sql, args)]

    def create_session(self, name: str, agent: str | None) -> str:
        sid = _id("s")
        self._all("INSERT INTO sessions VALUES(?,?,?,?)", sid, name, agent, _now())
        return sid

    def has_session(self, sid: str) -> bool:
        return bool(self._all("SELECT 1 FROM sessions WHERE id=?", sid))

    def sessions(self) -> list[dict]:
        return self._all(
            "SELECT s.*, "
            "(SELECT COUNT(*) FROM narrations n WHERE n.session_id=s.id) AS narration_count, "
            "MAX(s.created_at, COALESCE((SELECT MAX(n.updated_at) FROM narrations n WHERE n.session_id=s.id), '')) "
            "AS last_activity FROM sessions s ORDER BY last_activity DESC"
        )

    # Narrations never close. Step positions and revisions are assigned inside BEGIN IMMEDIATE; callers also
    # serialise them with the Narrator lock.
    NARRATION_COUNT = "(SELECT COUNT(*) FROM narration_steps s WHERE s.narration_id=n.id) AS step_count"

    def create_narration(self, sid: str, title: str, root: str, base: str | None, ref: str | None) -> dict:
        nid, now = _id("n"), _now()
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "INSERT INTO narrations(id, session_id, title, root, base, ref, status, created_at, updated_at, number) "
                "VALUES(?,?,?,?,?,?,'open',?,?,?)",
                (nid, sid, title, root, base, ref, now, now, self._next_number(con, sid)),
            )
            con.execute("COMMIT")
        return self.narration(nid)

    def narration(self, nid: str) -> dict | None:
        rows = self._all(f"SELECT n.*, {self.NARRATION_COUNT} FROM narrations n WHERE n.id=?", nid)
        return rows[0] if rows else None

    def narrations(self) -> list[dict]:
        return self._all(
            f"SELECT n.id, n.session_id, n.number, n.title, n.created_at, {self.NARRATION_COUNT} "
            "FROM narrations n ORDER BY n.created_at DESC"
        )

    def search_rows(self) -> tuple[list[dict], list[dict]]:
        """Every render, and every point's searchable text, for find."""
        return (
            self._all("SELECT id, session_id, title, root, created_at, updated_at FROM narrations"),
            self._all(
                "SELECT s.id, s.narration_id, s.chapter, s.markdown, s.say, s.parts, f.path FROM narration_steps s "
                "LEFT JOIN narration_files f ON f.id=s.file_id ORDER BY s.narration_id, s.position"),
        )

    def moved_render(self, rid: str) -> dict | None:
        """Where an old render now lives: its narration and that narration's session."""
        rows = self._all(
            "SELECT m.narration_id, n.session_id FROM render_moves m JOIN narrations n ON n.id=m.narration_id "
            "WHERE m.render_id=?", rid)
        return rows[0] if rows else None

    def narration_files(self, nid: str) -> list[dict]:
        return self._all("SELECT * FROM narration_files WHERE narration_id=? ORDER BY id", nid)

    def narration_file_list(self, nid: str) -> list[dict]:
        """Without the file contents."""
        return self._all("SELECT id, path FROM narration_files WHERE narration_id=? ORDER BY id", nid)

    def narration_file_by_id(self, nid: str, file_id: int) -> dict | None:
        rows = self._all("SELECT * FROM narration_files WHERE narration_id=? AND id=?", nid, file_id)
        return rows[0] if rows else None

    def changed_narration_steps(self, nid: str, since: int) -> list[dict]:
        """Steps added or changed after revision `since`; -1 gives all of them."""
        return self._all("SELECT * FROM narration_steps WHERE narration_id=? AND rev>? ORDER BY position", nid, since)

    @staticmethod
    def _bump(con, nid: str) -> int:
        """Every change gets the narration's next revision. Call inside a write transaction."""
        con.execute("UPDATE narrations SET rev=rev+1, updated_at=? WHERE id=?", (_now(), nid))
        return con.execute("SELECT rev FROM narrations WHERE id=?", (nid,)).fetchone()[0]

    def narration_file(self, nid: str, path: str) -> dict | None:
        rows = self._all("SELECT * FROM narration_files WHERE narration_id=? AND path=?", nid, path)
        return rows[0] if rows else None

    def narration_steps(self, nid: str) -> list[dict]:
        return self._all("SELECT * FROM narration_steps WHERE narration_id=? ORDER BY position", nid)

    def narration_step(self, nid: str, step_id: str) -> dict | None:
        rows = self._all("SELECT * FROM narration_steps WHERE narration_id=? AND id=?", nid, step_id)
        return rows[0] if rows else None

    def add_narration_steps(self, nid: str, steps: list[dict], snapshots: dict[str, tuple]) -> list[str]:
        """Saves new file snapshots and the accepted steps in one transaction. Returns the step ids."""
        ids = []
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            file_ids = {}
            for path, (old_text, new_text) in snapshots.items():
                file_ids[path] = con.execute(
                    "INSERT INTO narration_files(narration_id, path, old_text, new_text) VALUES(?,?,?,?)",
                    (nid, path, old_text, new_text),
                ).lastrowid
            position = con.execute(
                "SELECT COALESCE(MAX(position), 0) FROM narration_steps WHERE narration_id=?", (nid,)
            ).fetchone()[0]
            rev = self._bump(con, nid)
            for step in steps:
                position += 1
                sid = _id("st")
                ids.append(sid)
                file_id = None if step["path"] is None else file_ids.get(step["path"]) or self._file_id(con, nid, step["path"])
                con.execute(
                    "INSERT INTO narration_steps(id, narration_id, position, say, markdown, parts, file_id, start, end, starts, side, chapter, audio, rev, exclude_from_video, ends) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?,?)",
                    (sid, nid, position, step["say"], step.get("markdown"), step.get("parts"), file_id, step["start"], step["end"],
                     step.get("starts"), step["side"], step["chapter"], rev, int(step.get("exclude_from_video", False)), step.get("ends")),
                )
            con.execute("COMMIT")
        return ids

    def update_narration_step(self, nid: str, step_id: str, row: dict, snapshots: dict[str, tuple], reset_voice: bool) -> None:
        """Replaces one point's content in place (same id and position). Saves new file snapshots in the same transaction."""
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            file_ids = {}
            for path, (old_text, new_text) in snapshots.items():
                file_ids[path] = con.execute(
                    "INSERT INTO narration_files(narration_id, path, old_text, new_text) VALUES(?,?,?,?)",
                    (nid, path, old_text, new_text),
                ).lastrowid
            file_id = None if row["path"] is None else file_ids.get(row["path"]) or self._file_id(con, nid, row["path"])
            rev = self._bump(con, nid)
            con.execute(
                "UPDATE narration_steps SET say=?, markdown=?, parts=?, file_id=?, start=?, end=?, starts=?, ends=?, side=?, "
                "chapter=?, exclude_from_video=?, rev=?, audio=CASE WHEN ? THEN 'pending' ELSE audio END, "
                "duration=CASE WHEN ? THEN NULL ELSE duration END WHERE id=? AND narration_id=?",
                (row["say"], row.get("markdown"), row.get("parts"), file_id, row["start"], row["end"], row.get("starts"),
                 row.get("ends"), row["side"], row["chapter"], int(row.get("exclude_from_video", False)), rev,
                 int(reset_voice), int(reset_voice), step_id, nid),
            )
            con.execute("COMMIT")

    def set_step_exclude(self, nid: str, step_id: str, exclude: bool) -> None:
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE narration_steps SET exclude_from_video=?, rev=? WHERE id=? AND narration_id=?",
                        (int(exclude), self._bump(con, nid), step_id, nid))
            con.execute("COMMIT")

    def _file_id(self, con, nid: str, path: str) -> int:
        return con.execute("SELECT id FROM narration_files WHERE narration_id=? AND path=?", (nid, path)).fetchone()[0]

    def remove_narration_steps(self, nid: str, step_ids: set[str]) -> None:
        """Deletes steps in one transaction. The rest keep positions 1..n and every chapter keeps its heading."""
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            rows = con.execute(
                "SELECT id, position, chapter FROM narration_steps WHERE narration_id=? ORDER BY position", (nid,)
            ).fetchall()
            rev = self._bump(con, nid)
            con.executemany("DELETE FROM narration_steps WHERE id=?", [(i,) for i in step_ids])
            heading, position = None, 0
            for row in rows:
                if row["id"] in step_ids:
                    heading = row["chapter"] or heading  # a removed chapter start passes its name on
                    continue
                position += 1
                chapter, heading = row["chapter"] or heading, None
                if position != row["position"] or chapter != row["chapter"]:
                    # in ascending order each step moves into a free place; rev makes open pages fetch it again
                    con.execute("UPDATE narration_steps SET position=?, chapter=?, rev=? WHERE id=?",
                                (position, chapter, rev, row["id"]))
            # a file no step points at any more is read afresh if it is added again
            con.execute(
                "DELETE FROM narration_files WHERE narration_id=? AND id NOT IN "
                "(SELECT file_id FROM narration_steps WHERE narration_id=? AND file_id IS NOT NULL)", (nid, nid))
            con.execute("COMMIT")

    def set_narration_audio(self, nid: str, step_id: str, audio: str, duration: float | None) -> None:
        with closing(self._connect()) as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("UPDATE narration_steps SET audio=?, duration=?, rev=? WHERE id=?",
                        (audio, duration, self._bump(con, nid), step_id))
            con.execute("COMMIT")
