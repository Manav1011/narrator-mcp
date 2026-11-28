"""Narrator: an agent points at code (paths, line ranges, short explanations); the server reads the real
files, makes voice audio and the web page plays it. Only paths and words come from the agent, never code."""
import asyncio
import difflib
import fnmatch
import json
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

import tts

MAX_PER_CALL = 5  # per call only, so the viewer sees progress; a narration can have any number of steps
VOICE_AHEAD = 5  # the viewer's point and the next few are voiced before everything else
MAX_PARTS = 10
MAX_FILE_BYTES = 1024 * 1024
GIT_TIMEOUT = 20
SECRET_NAMES = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", "id_ecdsa*",
    ".npmrc", ".netrc", ".pypirc", "credentials", "credentials.*", "secrets.*", "*.keystore", ".git-credentials",
]


class StepError(Exception):
    pass


class Part(BaseModel):
    """A few sentences about some lines inside the step's block."""
    model_config = ConfigDict(extra="forbid")
    say: str = Field(max_length=300, description="Spoken while these lines are highlighted; plain words only")
    lines: str = Field(description="Lines inside the step's range, e.g. 108-121")
    starts: str = Field(description="Text copied from the first of these lines")
    ends: str | None = Field(None, description="Text copied from the last of these lines; may be left out for one line")

    @field_validator("say", "starts", "ends")
    @classmethod
    def not_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


class Step(BaseModel):
    """One narration point."""  # shown to the agent; path, range and content checks are in Narrator._check
    model_config = ConfigDict(extra="forbid")
    say: str | None = Field(
        None, max_length=600,
        description="Spoken by text-to-speech: plain words only, no identifiers, paths or symbols. Required without parts",
    )
    parts: list[Part] | None = Field(
        None, min_length=1, max_length=MAX_PARTS,
        description="Code step only, instead of say: the highlight moves through these as the voice reads them",
    )
    markdown: str | None = Field(
        None, max_length=20000, description="Markdown card only: shown on screen, same syntax as render"
    )
    file: str | None = None
    lines: str | None = Field(
        None, description="The WHOLE block that say talks about, first line to last line, e.g. 64-71. Any length."
    )
    starts: str | None = None  # text on the first line of the range
    ends: str | None = Field(None, description="Text copied from the LAST line of the range: the end of the whole block")
    side: Literal["new", "old"] | None = None  # None means "new"
    chapter: str | None = Field(None, max_length=80)

    @field_validator("say", "markdown", "starts", "ends")
    @classmethod
    def not_blank(cls, value):
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @model_validator(mode="after")
    def say_or_parts(self):
        if (self.say is None) == (self.parts is None):
            raise ValueError("a point needs say, or parts for a code step, but not both")
        return self


def step_schema() -> dict:
    """The schema of one point, with Part written in place: a $ref would dangle inside the tool's schema."""
    schema = Step.model_json_schema()
    part = schema.pop("$defs")["Part"]
    next(option for option in schema["properties"]["parts"]["anyOf"] if "items" in option)["items"] = part
    return schema


def sentence(text: str) -> str:
    """Parts are voiced as one text; a full stop makes the voice pause where the highlight moves."""
    text = text.strip()
    return text if re.search(r"""[.!?]["')\]]*$""", text) else text.rstrip(",;:") + "."


def check_parts(path: str, lines: list[str], parts: list[Part], start: int, end: int, note: str) -> list[dict]:
    """Every part must lie inside the step's block, with its edge text on its own first and last line."""
    checked = []
    for number, part in enumerate(parts, 1):
        try:
            first, last = _parse_lines(part.lines)
            if first < start or last > end:
                raise StepError(f"lines {part.lines!r} are outside the step's block {start}-{end}.")
            _check_edge("starts", path, lines, part.starts, first, last, note)
            if part.ends is not None:
                _check_edge("ends", path, lines, part.ends, first, last, note)
            elif first != last:
                raise StepError(f"ends is needed because lines {part.lines!r} cover more than one line.")
        except StepError as error:
            raise StepError(f"part {number}: {error}") from None
        checked.append({"say": sentence(part.say), "start": first, "end": last})
    return checked


def allowed_roots() -> list[str]:
    raw = os.environ.get("AGENT_RENDERER_ROOTS")
    entries = raw.split(os.pathsep) if raw else [str(Path.home() / "Documents")]
    return [os.path.realpath(os.path.expanduser(e)) for e in entries if e.strip()]


def inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def split_lines(text: str) -> list[str]:
    """Lines split on \\n only (like editors and git). A final newline does not add a line."""
    if text == "":
        return []
    parts = text.split("\n")
    if parts[-1] == "":
        parts.pop()
    return [p[:-1] if p.endswith("\r") else p for p in parts]


def git(cwd: str, *args: str, input: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", cwd, *args], input=input, capture_output=True, timeout=GIT_TIMEOUT,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def toplevel(folder: str) -> str | None:
    res = git(folder, "rev-parse", "--show-toplevel")
    return os.path.realpath(res.stdout.decode().strip()) if res.returncode == 0 else None


def diff_rows(old: list[str], new: list[str]) -> list[dict]:
    rows = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            rows += [{"op": " ", "old": i + 1, "new": j + 1} for i, j in zip(range(i1, i2), range(j1, j2))]
        else:  # removed rows first, then added rows
            rows += [{"op": "-", "old": i + 1, "new": None} for i in range(i1, i2)]
            rows += [{"op": "+", "old": None, "new": j + 1} for j in range(j1, j2)]
    return rows


class Narrator:
    def __init__(self, db, publish, base_url: str, audio_dir: Path):
        self.db = db
        self.publish = publish
        self.base_url = base_url
        self.audio_dir = audio_dir
        self.lock = asyncio.Lock()  # one add_steps at a time
        self.worker: asyncio.Task | None = None
        self.queued: set[str] = set()  # step ids waiting for or in audio work
        self.waiting: dict[str, tuple] = {}  # step id -> (narration id, position, arrival order), not started yet
        self.arrivals = 0
        self.viewing: tuple = (None, 0)  # (narration id, position) the reader is on; the latest report wins
        self.retried: set[str] = set()  # failed steps already retried in this server run

    def url(self, sid: str, nid: str) -> str:
        return f"{self.base_url}/s/{sid}/n/{nid}"

    # ---- tools -------------------------------------------------------------------------------

    async def start(self, session_id: str, title: str, root: str, base: str | None, ref: str | None) -> dict:
        try:
            return self._start(session_id, title, root, base, ref)
        except (OSError, ValueError, subprocess.SubprocessError) as error:  # never let a tool call raise
            return {"ok": False, "error": f"Could not start the narration: {error}"}

    def _start(self, session_id: str, title: str, root: str, base: str | None, ref: str | None) -> dict:
        def fail(message):
            return {"ok": False, "error": message}

        if "\0" in root or "\0" in (base or "") or "\0" in (ref or ""):
            return fail("root, base and ref must not contain NUL bytes.")
        if not self.db.has_session(session_id):
            return fail(f"Unknown session_id {session_id!r}. Call start_session first.")
        if not title or not title.strip() or len(title) > 200:
            return fail(f"title must be 1 to 200 characters, got {len(title)}.")
        if not os.path.isabs(root):
            return fail(f"root must be an absolute path: {root!r}")
        real = os.path.realpath(root)
        if not os.path.isdir(real):
            return fail(f"root is not an existing folder: {root!r}")
        if not any(inside(real, allowed) for allowed in allowed_roots()):
            return fail(f"root {root!r} is outside the allowed folders (AGENT_RENDERER_ROOTS).")
        shas = {}
        if base is not None or ref is not None:
            if toplevel(real) is None:
                return fail(f"root {root!r} is not inside a git repository; base and ref need one.")
            for name, rev in (("base", base), ("ref", ref)):
                if rev is None:
                    continue
                res = git(real, "rev-parse", "--verify", "--end-of-options", f"{rev}^{{commit}}")
                if res.returncode != 0:
                    return fail(f"unknown {name} revision: {rev!r}")
                shas[name] = res.stdout.decode().strip()
        narration = self.db.create_narration(session_id, title.strip(), real, shas.get("base"), shas.get("ref"))
        self.publish({"type": "narration", "id": narration["id"], "session_id": session_id})
        return {
            "ok": True, "narration_id": narration["id"], "number": narration["number"],
            "url": self.url(session_id, narration["id"]),
        }

    async def add_steps(self, nid: str, steps: list[dict]) -> dict:
        """A narration never closes: steps can be added at any time, also long after the last call."""
        def fail(message):
            return {"ok": False, "accepted": [], "errors": [message]}

        if not steps:
            return fail("steps must have at least 1 item.")
        if len(steps) > MAX_PER_CALL:
            return fail(
                f"Nothing was saved: this call has {len(steps)} points and a call takes at most {MAX_PER_CALL}. "
                f"A narration can have any number. Send the first {MAX_PER_CALL} to {nid} now, then the rest in "
                f"later calls, in order, until all {len(steps)} are saved."
            )
        async with self.lock:
            narration = self.db.narration(nid)
            if not narration:
                return fail(f"Unknown narration_id {nid!r}.")
            rows, snapshots, failed = await asyncio.to_thread(self._check_batch, narration, steps)
            accepted = []
            if rows:
                accepted = self.db.add_narration_steps(nid, rows, snapshots)
        for position, step_id in enumerate(accepted, narration["step_count"] + 1):
            self._enqueue_step(step_id, nid, position)
        if accepted:
            self.publish({"type": "narration", "id": nid, "session_id": narration["session_id"], "steps": len(accepted)})
        total = narration["step_count"] + len(accepted)
        if failed is not None:
            lost = [
                {"index": i, "say": _preview(s)} for i, s in enumerate(steps) if i >= failed["index"]
            ]
            return {
                "ok": False, "accepted": accepted, "step_count": total, "failed": failed, "errors": [failed["error"]],
                "not_saved": lost,
                # agents have started a second narration, and have dropped the points after the failed one
                "next": f"{total} steps are saved. {len(lost)} from this call were NOT saved (see not_saved; those "
                        f"after index {failed['index']} are not checked yet). Fix index {failed['index']} and resend "
                        f"ALL {len(lost)}, in order, to {nid}. Do NOT drop any and do NOT start a new narration.",
            }
        return {"ok": True, "accepted": accepted, "step_count": total, "url": self.url(narration["session_id"], nid)}

    def get(self, nid: str) -> dict | None:
        narration = self.db.narration(nid)
        if not narration:
            return None
        self.requeue(nid)
        steps = self.db.narration_steps(nid)
        files = {f["id"]: f["path"] for f in self.db.narration_files(nid)}
        return {
            "id": nid, "session_id": narration["session_id"], "number": narration["number"], "title": narration["title"],
            "root": narration["root"], "base": narration["base"],
            "ref": narration["ref"], "url": self.url(narration["session_id"], nid),
            "steps": [
                {"id": s["id"], "say": s["say"], "file": files.get(s["file_id"]), "lines": _lines_label(s),
                 "starts": s["starts"], "side": s["side"], "chapter": s["chapter"], "audio": s["audio"],
                 "parts": _stored_parts(s) and [{"say": part["say"], "lines": _lines_label(part)} for part in _stored_parts(s)]}
                for s in steps
            ],
        }

    # ---- audio -------------------------------------------------------------------------------

    def _enqueue_step(self, step_id: str, nid: str, position: int) -> None:
        """One sequential worker: the voice model is not thread safe. A step is queued at most once at a time."""
        if step_id in self.queued:
            return
        self.queued.add(step_id)
        self.arrivals += 1
        self.waiting[step_id] = (nid, position, self.arrivals)
        if self.worker is None or self.worker.done():  # it stops when nothing is waiting
            self.worker = asyncio.create_task(self._work())

    def focus(self, nid: str, position: int) -> None:
        self.viewing = (nid, position)

    def _next_step(self) -> tuple[str, str]:
        """The viewer's point and the ones just after it first, then everything else in arrival order."""
        viewed, at = self.viewing

        def rank(step_id):
            nid, position, arrival = self.waiting[step_id]
            return (0, position) if nid == viewed and at <= position < at + VOICE_AHEAD else (1, arrival)

        step_id = min(self.waiting, key=rank)
        return step_id, self.waiting.pop(step_id)[0]

    def requeue(self, nid: str) -> None:
        """Pending steps (after a restart) and failed steps get one more try per server run."""
        for step in self.db.narration_steps(nid):
            if step["audio"] == "pending":
                self._enqueue_step(step["id"], nid, step["position"])
            elif step["audio"] == "failed" and step["id"] not in self.retried:
                self.retried.add(step["id"])
                self._enqueue_step(step["id"], nid, step["position"])

    async def _work(self) -> None:
        while self.waiting:
            step_id, nid = self._next_step()
            try:
                step = self.db.narration_step(nid, step_id)
                if step is None:
                    continue
                spoken = tts.spoken_text(step["say"])
                try:
                    duration = await asyncio.to_thread(tts.synthesize, spoken, self.audio_dir)
                    audio = "ready"
                except Exception as error:  # TTS down, ffmpeg missing, bad reply: the step is marked failed
                    duration, audio = None, "failed"
                    print(f"narration audio failed for {step_id}: {error}", file=sys.stderr, flush=True)
                self.db.set_narration_audio(nid, step_id, audio, duration)
                session_id = self.db.narration(nid)["session_id"]
                self.publish({"type": "narration", "id": nid, "session_id": session_id, "step": step_id, "audio": audio})
            except Exception:  # one bad step must never stop the worker
                traceback.print_exc()
            finally:
                self.queued.discard(step_id)

    def audio_path(self, nid: str, step_id: str) -> Path | None:
        step = self.db.narration_step(nid, step_id)
        if step is None or step["audio"] != "ready":
            return None
        path = tts.cache_path(self.audio_dir, tts.spoken_text(step["say"]))
        return path if path.is_file() else None

    # ---- web API -----------------------------------------------------------------------------

    def summaries(self) -> list[dict]:
        return self.db.narrations()

    def detail(self, nid: str, since: int = -1) -> dict | None:
        """What the player needs, without file contents. Only steps changed after revision `since` are
        included, so a live narration is not downloaded again and again."""
        narration = self.db.narration(nid)  # read before the steps: a change in between is just sent twice
        if not narration:
            return None
        self.requeue(nid)
        steps = [
            {"id": s["id"], "position": s["position"], "rev": s["rev"], "say": s["say"], "chapter": s["chapter"],
             "markdown": s["markdown"], "parts": _stored_parts(s),
             "side": s["side"], "file_id": s["file_id"], "start": s["start"], "end": s["end"], "audio": s["audio"],
             "duration": s["duration"]}
            for s in self.db.changed_narration_steps(nid, since)
        ]
        files = [
            {"id": f["id"], "path": f["path"], "display": os.path.relpath(f["path"], narration["root"])}
            for f in self.db.narration_file_list(nid)
        ]
        return {
            "id": nid, "session_id": narration["session_id"], "number": narration["number"],
            "title": narration["title"], "created_at": narration["created_at"],
            "rev": narration["rev"], "steps": steps, "files": files, "compare": narration["base"] is not None,
        }

    def file_detail(self, nid: str, file_id: int) -> dict | None:
        """One saved file as line lists and diff rows. It never changes once saved."""
        narration = self.db.narration(nid)
        f = narration and self.db.narration_file_by_id(nid, file_id)
        if not f:
            return None
        compare = narration["base"] is not None
        old = split_lines(f["old_text"]) if f["old_text"] is not None else None
        new = split_lines(f["new_text"]) if f["new_text"] is not None else None
        rows = diff_rows(old or [], new or []) if compare else [
            {"op": " ", "old": None, "new": n + 1} for n in range(len(new or []))
        ]
        return {
            "id": f["id"], "path": f["path"], "display": os.path.relpath(f["path"], narration["root"]),
            "rows": rows, "old_lines": old if compare else None, "new_lines": new,
        }

    # ---- validation --------------------------------------------------------------------------

    def _check_batch(self, narration: dict, steps: list[dict]):
        """Runs in a thread. Returns (rows to insert, new snapshots, first failure or None)."""
        root = narration["root"]
        snapshots: dict[str, tuple] = {}
        rows = []
        try:
            top = toplevel(root) if narration["base"] or narration["ref"] else None
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            return rows, snapshots, {"index": 0, "error": f"Could not read the git repository: {error}"}
        for index, raw in enumerate(steps):
            try:
                row, snapshot = self._check(narration, top, raw, snapshots)
            except (StepError, ValidationError, OSError, ValueError, subprocess.SubprocessError) as error:
                # earlier steps of this call stay saved; this one and the rest are not
                return rows, snapshots, {"index": index, "error": _message(error)}
            if snapshot is not None:
                snapshots[snapshot[0]] = snapshot[1]
            rows.append(row)
        return rows, snapshots, None

    def _check(self, narration: dict, top: str | None, raw: dict, snapshots: dict):
        nid, root = narration["id"], narration["root"]
        try:
            step = Step.model_validate(raw)
        except ValidationError as error:
            raise StepError(_model_message(error)) from None
        common = {"say": step.say, "chapter": step.chapter, "markdown": step.markdown, "parts": None}
        if step.file is None:
            if step.parts is not None:
                raise StepError("parts are only for a code step: they need a file.")
            if step.markdown is None:
                raise StepError("A markdown card (no file) needs markdown: the text shown on screen.")
            extra = [name for name in ("lines", "starts", "ends", "side") if getattr(step, name) is not None]
            if extra:
                raise StepError(f"A markdown card (no file) cannot have {', '.join(extra)}: {extra[0]}={getattr(step, extra[0])!r}.")
            return {**common, "path": None, "start": None, "end": None, "side": None}, None
        if step.markdown is not None:
            raise StepError("markdown is only for a card without a file; a code step shows its own code.")
        missing = [name for name in ("lines", "starts", "ends") if getattr(step, name) is None]
        if missing:
            raise StepError(f"A step with file {step.file!r} needs lines, starts and ends; missing: {', '.join(missing)}.")
        side = step.side or "new"
        if side == "old" and narration["base"] is None:
            raise StepError(f"side 'old' needs a base to compare with; narration {nid} has none.")
        path = _safe_path(root, step.file)
        start, end = _parse_lines(step.lines)

        snapshot = snapshots.get(path) or self.db.narration_file(nid, path)
        reused = snapshot is not None
        note = " (checked against the copy saved at first use)" if reused else ""
        if snapshot is not None and not isinstance(snapshot, dict):
            snapshot = {"old_text": snapshot[0], "new_text": snapshot[1]}
        new_snapshot = None
        if snapshot is None:
            old_text = new_text = None
            if narration["base"] is not None:
                old_text = _version_text(top, path, narration["base"], "base")
            new_text = _version_text(top, path, narration["ref"], "ref")
            if new_text is None and old_text is None and narration["base"] is not None:
                raise StepError(f"file not found: {path} (in neither version)")
            snapshot = {"old_text": old_text, "new_text": new_text}
            new_snapshot = (path, (old_text, new_text))
        text = snapshot["old_text"] if side == "old" else snapshot["new_text"]
        if text is None:
            where = narration["base"] if side == "old" else (narration["ref"] or "the working folder")
            raise StepError(f"file not found: {path} (in {where}){note}")
        lines = split_lines(text)
        _check_range(path, lines, start, end, note)
        _check_edge("starts", path, lines, step.starts, start, end, note)
        _check_edge("ends", path, lines, step.ends, start, end, note)
        row = {**common, "path": path, "start": start, "end": end, "side": side, "starts": step.starts.strip()}
        if step.parts is not None:
            parts = check_parts(path, lines, step.parts, start, end, note)
            # the joined text is what is voiced and listed, so audio and captions work like any other point
            row.update(say=" ".join(part["say"] for part in parts), parts=json.dumps(parts))
        return row, new_snapshot


def _safe_path(root: str, given: str) -> str:
    """Absolute, inside the narration root and an allowed folder, not secret or .git. Returns the resolved path."""
    if "\0" in given:
        raise StepError(f"file name must not contain a NUL byte: {given!r}")
    if not os.path.isabs(given):
        raise StepError(f"file must be an absolute path: {given!r}")
    if "\n" in given or "\r" in given:
        raise StepError(f"file name must not contain a line break: {given!r}")
    real = os.path.realpath(given)
    if not inside(real, root):
        raise StepError(f"file is outside the narration root {root}: {given!r}")
    if not any(inside(real, allowed) for allowed in allowed_roots()):
        raise StepError(f"file is outside the allowed folders (AGENT_RENDERER_ROOTS): {given!r}")
    for candidate in {given, real}:
        if ".git" in Path(candidate).parts:
            raise StepError(f"file is blocked (inside .git): {given!r}")
        name = os.path.basename(candidate).lower()
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in SECRET_NAMES):
            raise StepError(f"file is blocked (looks like a secret or credential file): {given!r}")
    return real


def _parse_lines(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d+)(?:-(\d+))?\s*", value)
    if not match:
        raise StepError(f"lines {value!r} must look like 52 or 40-78.")
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if start < 1 or end < 1:
        raise StepError(f"lines {value!r}: line numbers start at 1.")
    if start > end:
        raise StepError(f"lines {value!r}: the start is after the end.")
    return start, end


def _check_range(path: str, lines: list[str], start: int, end: int, note: str) -> None:
    if end > len(lines):
        raise StepError(f"lines {start}-{end} are past the end of {path} ({len(lines)} lines).{note}")


def _check_edge(name: str, path: str, lines: list[str], text: str, start: int, end: int, note: str) -> None:
    """starts must be on the first line of the range, ends on the last."""
    number = start if name == "starts" else end
    needle = text.strip()
    if needle in lines[number - 1]:
        return
    found = [n for n, line in enumerate(lines, 1) if needle in line][:5]  # the whole file, not just the range
    if found:
        where = f"it is on line(s) {', '.join(map(str, found))}"
    else:
        where = "it was not found anywhere in the file"
    hint = " The range must run to the end of the whole block you explain." if name == "ends" else ""
    raise StepError(f"{name} {needle!r} is not on line {number} of {path}; {where}.{hint}{note}")


def _version_text(top: str | None, path: str, sha: str | None, label: str) -> str | None:
    """Text of the file at a version (sha), or on disk when sha is None. None when the file is missing."""
    if sha is None:
        if not os.path.isfile(path):
            return None
        try:
            size = os.path.getsize(path)
            if size > MAX_FILE_BYTES:
                raise StepError(f"file is larger than 1 MB: {path} ({size} bytes)")
            data = Path(path).read_bytes()
        except OSError as error:
            raise StepError(f"cannot read {path}: {error.strerror or error}") from None
    else:
        rel = os.path.relpath(path, top)
        if rel.startswith(".."):
            raise StepError(f"file is outside the git repository: {path}")
        info = git(top, "cat-file", "--batch-check", input=f"{sha}:{rel}\n".encode()).stdout.decode().split()
        if len(info) < 3 or info[1] == "missing":
            return None
        if info[1] != "blob":
            raise StepError(f"not a regular file in {label} version: {path}")
        if int(info[2]) > MAX_FILE_BYTES:
            raise StepError(f"file is larger than 1 MB: {path} ({info[2]} bytes)")
        data = git(top, "cat-file", "blob", f"{sha}:{rel}").stdout
    if b"\0" in data:
        raise StepError(f"file is binary (contains NUL bytes): {path}")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise StepError(f"file is not UTF-8 text: {path}") from None


def _message(error: Exception) -> str:
    if isinstance(error, StepError):
        return str(error)
    if isinstance(error, ValidationError):
        return _model_message(error)
    return f"cannot check this step: {error}"


def _model_message(error: ValidationError) -> str:
    first = error.errors()[0]
    field = ".".join(str(part) for part in first["loc"]) or "step"
    value = repr(first.get("input"))
    if len(value) > 80:
        value = value[:77] + "..."
    message = first["msg"].removeprefix("Value error, ")
    return f"{field} {value}: {message}"


def _preview(step: dict) -> str:
    """The start of a rejected point's words, so the agent can tell which one it was."""
    say = step.get("say")
    if say is None and isinstance(step.get("parts"), list) and step["parts"] and isinstance(step["parts"][0], dict):
        say = step["parts"][0].get("say")
    return str(say or "")[:80]


def _stored_parts(step: dict) -> list[dict] | None:
    return json.loads(step["parts"]) if step["parts"] else None


def _lines_label(step: dict) -> str | None:
    if step["start"] is None:
        return None
    return str(step["start"]) if step["start"] == step["end"] else f"{step['start']}-{step['end']}"
