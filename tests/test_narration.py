"""End-to-end checks for the Narrator. Run: .venv/bin/python tests/test_narration.py

Uses its own port, a temporary database, temporary git repositories and a fake voice server.
Set SHOTS=<dir> to save screenshots of the player (dark and light).
"""
import asyncio
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import re
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from fastmcp import Client

ROOT = Path(__file__).resolve().parent.parent
PORT = 8798
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = os.environ.get("SHOTS")


def ok(message: str):
    print("PASS", message, flush=True)


def wav_bytes(seconds: float = 2.0, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * int(seconds * rate))
    return buf.getvalue()


class FakeVoice:
    """Stands in for pocket-tts: records the spoken text and returns a valid WAV."""

    def __init__(self):
        self.texts: list[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode("utf-8", "replace")
                marker = 'name="text"\r\n\r\n'
                if marker in body:
                    fake.texts.append(body.split(marker, 1)[1].split("\r\n--", 1)[0])
                data = wav_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/tts"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(db: str, roots: str, tts_url: str) -> subprocess.Popen:
    env = {**os.environ, "AGENT_RENDERER_PORT": str(PORT), "AGENT_RENDERER_DB": db,
           "AGENT_RENDERER_ROOTS": roots, "TTS_URL": tts_url}
    proc = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(150):
        if proc.poll() is not None:
            raise RuntimeError("server exited during startup")
        try:
            urllib.request.urlopen(BASE + "/api/sessions", timeout=1)
            return proc
        except OSError:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError("server did not start")


def stop_server(proc: subprocess.Popen):
    proc.terminate()
    proc.wait(15)


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=5) as res:
        return json.load(res)


def query(db_path, statement: str, *args):
    """Runs SQL on the database file directly, as the old code did, and returns the rows."""
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(statement, args).fetchall()
        con.commit()
        return rows
    finally:
        con.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def location(path: str) -> tuple[int, str | None]:
    """The status and the Location header of an answer, without following a redirect."""
    try:
        with urllib.request.build_opener(NoRedirect).open(BASE + path, timeout=5) as res:
            return res.status, res.headers.get("Location")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location")


def get_status(path: str) -> int:
    try:
        with urllib.request.urlopen(BASE + path, timeout=5) as res:
            return res.status
    except urllib.error.HTTPError as e:
        return e.code


def git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return res.stdout.strip()


async def call(client, tool, **args):
    return (await client.call_tool(tool, args)).data


async def make_doc(client, sid, title, markdown):
    """A document is a render with one markdown card."""
    started = await call(client, "start_render", session_id=sid, title=title)
    added = await call(client, "add_steps", narration_id=started["narration_id"], steps=[{"say": "Here is the document.", "markdown": markdown}])
    return {**started, "ok": added["ok"], "steps": added.get("accepted", [])}


async def press_play(page):
    """The player's Play, switching to the Play view first if the reader chose Read."""
    view = page.get_by_role("button", name="Play view")
    await view.wait_for()
    if await view.get_attribute("aria-pressed") != "true":
        await view.click()
    await page.get_by_role("button", name="Play", exact=True).click()


async def wait_until(predicate, timeout=60):
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        value = predicate()
        if value:
            return value
        await asyncio.sleep(0.2)
    raise AssertionError("timed out waiting")


def make_fixture(work: Path) -> dict:
    """A git repo with four commits and some uncommitted changes, plus a folder outside the allowed roots."""
    allowed = work / "allowed"
    repo = allowed / "repo"
    (repo / "app").mkdir(parents=True)
    (work / "outside").mkdir()
    (work / "outside" / "secret.py").write_text("SECRET = 1\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    for key, value in (("user.email", "t@example.com"), ("user.name", "Test"), ("commit.gpgsign", "false")):
        git(repo, "config", key, value)
    (repo / "app" / "main.py").write_text("def main():\n    print('hello')\n    return 0\n")
    (repo / "app" / "util.py").write_text("def helper():\n    return 'help'\n")
    (repo / ".env").write_text("TOKEN=abc\n")
    (repo / "app" / "data.bin").write_bytes(b"abc\0def\n")
    (repo / "app" / "link.py").symlink_to(work / "outside" / "secret.py")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "first")
    c1 = git(repo, "rev-parse", "HEAD")
    (repo / "app" / "main.py").write_text("def main():\n    print('hello')\n    return 0\n\ndef extra():\n    return 1\n")
    git(repo, "commit", "-qam", "second")
    c2 = git(repo, "rev-parse", "HEAD")
    git(repo, "rm", "-q", "app/util.py")
    git(repo, "commit", "-qm", "third")
    c3 = git(repo, "rev-parse", "HEAD")
    (repo / "app" / "new.py").write_text("def fresh():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "fourth")
    c4 = git(repo, "rev-parse", "HEAD")
    plain = allowed / "plain"
    plain.mkdir()
    (plain / "p.py").write_text("print('p')\n")
    return {"work": work, "allowed": allowed, "repo": repo, "plain": plain, "c1": c1, "c2": c2, "c3": c3, "c4": c4}


async def validation(client, sid, fx):
    repo, root = fx["repo"], str(fx["repo"])
    nid = (await call(client, "start_render", session_id=sid, title="Checks", root=root))["narration_id"]
    main = str(repo / "app" / "main.py")

    def bad(steps, needle):
        return call(client, "add_steps", narration_id=nid, steps=steps)

    cases = [
        ([{"say": "x", "file": "app/main.py", "lines": "1", "starts": "def", "ends": "def"}], "must be an absolute path"),
        ([{"say": "x", "file": str(fx["work"] / "outside" / "secret.py"), "lines": "1", "starts": "SECRET", "ends": "SECRET"}], "outside the narration root"),
        ([{"say": "x", "file": str(repo / "app" / "link.py"), "lines": "1", "starts": "SECRET", "ends": "SECRET"}], "outside the narration root"),
        ([{"say": "x", "file": str(repo / ".env"), "lines": "1", "starts": "TOKEN", "ends": "TOKEN"}], "looks like a secret"),
        ([{"say": "x", "file": str(repo / "app" / "data.bin"), "lines": "1", "starts": "abc", "ends": "abc"}], "binary"),
        ([{"say": "x", "file": main, "lines": "3-2", "starts": "return", "ends": "return"}], "start is after the end"),
        ([{"say": "x", "file": main, "lines": "1-99", "starts": "def", "ends": "def"}], "past the end"),
        ([{"say": "x", "file": main, "lines": "2", "starts": "def main", "ends": "def main"}], "is not on line 2"),
        ([{"say": "x", "file": main, "lines": "1", "starts": "   ", "ends": "   "}], "must not be blank"),
        ([{"say": "x", "file": main, "lines": "1", "starts": "def", "ends": "def", "side": "old"}], "needs a base"),
        ([{"say": "x", "file": str(repo / "app" / "missing.py"), "lines": "1", "starts": "x", "ends": "x"}], "file not found"),
        ([{"say": "x", "file": main}], "needs lines, starts and ends"),
        ([{"say": "x", "file": main, "lines": "1", "starts": "def"}], "missing: ends"),
        ([{"say": "x", "file": main, "lines": "1-2", "starts": "def main", "ends": "return 0"}], "is not on line 2"),
        ([{"say": "x", "file": main, "lines": "1", "starts": "def", "ends": "  "}], "must not be blank"),
        ([{"say": "text only", "markdown": "text only", "ends": "x"}], "cannot have ends"),
        ([{"say": "text only", "markdown": "text only", "lines": "1"}], "cannot have lines"),
        ([{"say": "   ", "markdown": "   ", "chapter": "c"}], "must not be blank"),
        ([{"say": "x" * 601, "markdown": "x"}], "say"),
        ([{"say": "text only"}], "needs markdown"),
        ([{"say": "x", "markdown": "m", "file": main, "lines": "1", "starts": "def", "ends": "def"}], "only for a card without a file"),
        ([{"say": "x", "bogus": 1}], "bogus"),
        ([{"say": "x", "file": main, "lines": "1-300", "starts": "def", "ends": "def"}], "past the end"),
        ([{"say": "x", "file": main, "lines": "0", "starts": "def", "ends": "def"}], "start at 1"),
        ([{"say": "x", "file": main, "lines": "one", "starts": "def", "ends": "def"}], "must look like"),
    ]
    def parted(parts, lines="1-3", ends="return 0", **extra):
        return [{"file": main, "lines": lines, "starts": "def main", "ends": ends, "parts": parts, **extra}]

    good = {"say": "The start.", "lines": "1", "starts": "def main"}
    cases += [
        (parted([good], say="x"), "not both"),
        ([{"file": main, "lines": "1", "starts": "def", "ends": "def"}], "needs say, or parts"),
        ([{"markdown": "m", "parts": [good]}], "parts are only for a code step"),
        (parted([{"say": "x", "lines": "3", "starts": "return 0"}], lines="1-2", ends="print"), "part 1: lines '3' are outside the step's block 1-2"),
        (parted([{"say": "x", "lines": "1-3", "starts": "print", "ends": "return 0"}]), "part 1: starts"),
        (parted([good, {"say": "x", "lines": "2", "starts": "return 0"}]), "part 2: starts"),
        (parted([{"say": "x", "lines": "1-2", "starts": "def main", "ends": "return 0"}]), "part 1: ends"),
        (parted([{"say": "x", "lines": "1-2", "starts": "def main"}]), "part 1: ends is needed"),
        (parted([{"say": "x", "lines": "2-1", "starts": "x", "ends": "x"}]), "part 1: lines '2-1': the start is after the end"),
        (parted([{"say": "x", "lines": "0-1", "starts": "def", "ends": "def"}]), "start at 1"),
        (parted([]), "parts"),
        (parted([good] * 11), "parts"),
        (parted([{**good, "say": "x" * 301}]), "parts.0.say"),
        (parted([{**good, "say": "  "}]), "must not be blank"),
        (parted([{**good, "bogus": 1}]), "bogus"),
        (parted([{"say": "x", "starts": "def main"}]), "parts.0.lines"),
    ]
    for steps, needle in cases:
        result = await bad(steps, needle)
        assert result["ok"] is False and result["accepted"] == [], result
        assert any(needle in e for e in result["errors"]), (needle, result)
        assert result["failed"]["index"] == 0, result
    ok(f"{len(cases)} validation errors each name the problem and the offending value")

    # stop at the first bad step: the good ones before it are kept, the rest are ignored
    result = await bad([{"say": "Good start.", "markdown": "Good start."}, {"say": "x", "file": main, "lines": "9-99", "starts": "def", "ends": "def"},
                        {"say": "Never saved.", "markdown": "Never saved."}], "")
    assert result["ok"] is False and len(result["accepted"]) == 1 and result["failed"]["index"] == 1, result
    state = await call(client, "get_render", narration_id=nid)
    assert [s["say"] for s in state["steps"]] == ["Good start."], state
    ok("the first bad step stops the call: earlier steps kept, the rest ignored")

    # starts is looked for in the selected lines and the hit lines are reported
    result = await bad([{"say": "x", "file": main, "lines": "1-6", "starts": "return", "ends": "return"}], "")
    assert "line(s) 3, 6" in result["errors"][0], result
    ok("starts that is on another line names the lines where it is found")

    # accepted: parts are joined (with full stops) into the voiced text; they may skip lines and go back
    parts_nid = (await call(client, "start_render", session_id=sid, title="Parts", root=root))["narration_id"]
    result = await call(client, "add_steps", narration_id=parts_nid, steps=parted([
        {"say": "Then it returns", "lines": "3", "starts": "return 0"},
        {"say": "Back to the top.", "lines": "1-2", "starts": "def main", "ends": "print"},
    ]))
    assert result["ok"], result
    [step] = (await call(client, "get_render", narration_id=parts_nid))["steps"]
    assert step["say"] == "Then it returns. Back to the top." and step["lines"] == "1-3", step
    assert step["parts"] == [{"say": "Then it returns.", "lines": "3"}, {"say": "Back to the top.", "lines": "1-2"}], step
    web = get(f"/api/narrations/{parts_nid}")["steps"][0]["parts"]
    assert {k: web[1][k] for k in ("say", "start", "end")} == {"say": "Back to the top.", "start": 1, "end": 2}, web
    [tool] = [t for t in await client.list_tools() if t.name == "add_steps"]
    schema = json.dumps(tool.inputSchema)
    assert '"parts"' in schema and "$ref" not in schema, schema
    ok("a code point with parts is saved, read back, and described in the tool schema without references")

    unknown = await call(client, "add_steps", narration_id="n_missing", steps=[{"say": "x", "markdown": "x"}])
    assert unknown["ok"] is False and "Unknown narration_id" in unknown["errors"][0], unknown
    count = await call(client, "add_steps", narration_id=nid, steps=[])
    assert count["ok"] is False and "at least 1" in count["errors"][0], count
    bad_root = await call(client, "start_render", session_id=sid, title="x", root=str(fx["work"] / "outside"))
    assert bad_root["ok"] is False and "outside the allowed folders" in bad_root["error"], bad_root
    bad_session = await call(client, "start_render", session_id="s_nope", title="x", root=root)
    assert bad_session["ok"] is False, bad_session
    ok("unknown narration, step count, root outside the allowed folders and unknown session are refused")
    return nid


async def removing(client, sid, fx):
    repo = fx["repo"]
    main, util = str(repo / "app" / "main.py"), str(repo / "app" / "new.py")
    nid = (await call(client, "start_render", session_id=sid, title="Removing", root=str(repo)))["narration_id"]
    card = lambda text, **extra: {"say": text, "markdown": text, **extra}
    code = lambda text, path, starts: {"say": text, "file": path, "lines": "1", "starts": starts, "ends": starts}
    ids = (await call(client, "add_steps", narration_id=nid, steps=[
        card("One", chapter="Start"), card("Two", chapter="Middle"), code("Three", util, "def"),
        code("Four", main, "def"), card("Five", chapter="End")]))["accepted"]
    before = get(f"/api/narrations/{nid}")
    assert before["ids"] == ids and len(before["files"]) == 2, before

    for wrong in ([], ["st_nope"], [ids[0], "st_nope"]):
        result = await call(client, "remove_steps", narration_id=nid, step_ids=wrong)
        assert result["ok"] is False and result["removed"] == [], result
    assert (await call(client, "remove_steps", narration_id="n_missing", step_ids=ids[:1]))["ok"] is False
    assert get(f"/api/narrations/{nid}")["ids"] == ids
    ok("remove_steps is all or nothing: no ids, unknown ids and an unknown narration remove nothing")

    # the chapter start and the only point of one file go
    result = await call(client, "remove_steps", narration_id=nid, step_ids=[ids[1], ids[2], ids[1]])
    assert result["ok"] and result["removed"] == ids[1:3] and result["step_count"] == 3, result
    state = (await call(client, "get_render", narration_id=nid))["steps"]
    assert [(s["say"], s["chapter"]) for s in state] == [("One", "Start"), ("Four", "Middle"), ("Five", "End")], state
    changes = get(f"/api/narrations/{nid}?since={before['rev']}")
    assert changes["ids"] == [ids[0], ids[3], ids[4]] and changes["rev"] > before["rev"], changes
    assert {ids[3], ids[4]} <= {s["id"] for s in changes["steps"]}, changes  # renumbered, so sent again
    detail = get(f"/api/narrations/{nid}")
    assert [s["position"] for s in detail["steps"]] == [1, 2, 3] and len(detail["files"]) == 1, detail
    ok("removed points leave positions 1..n, the chapter heading moves on, and an unused file copy is dropped")

    # adding afterwards goes to the end, and the dropped file is read again as it is now
    original = (repo / "app" / "new.py").read_text()
    (repo / "app" / "new.py").write_text("def rewritten():\n    pass\n")
    try:
        added = await call(client, "add_steps", narration_id=nid, steps=[code("Six", util, "def rewritten")])
    finally:
        (repo / "app" / "new.py").write_text(original)
    assert added["ok"] and added["step_count"] == 4, added
    detail = get(f"/api/narrations/{nid}")
    assert [s["position"] for s in detail["steps"]] == [1, 2, 3, 4], detail
    everything = [s["id"] for s in detail["steps"]]
    result = await call(client, "remove_steps", narration_id=nid, step_ids=everything)
    empty = get(f"/api/narrations/{nid}")
    assert result["ok"] and empty["steps"] == [] and empty["ids"] == [] and empty["files"] == [], empty
    assert (await call(client, "add_steps", narration_id=nid, steps=[card("Again")]))["step_count"] == 1
    [tool] = [t for t in await client.list_tools() if t.name == "remove_steps"]
    assert len(tool.description) <= 2048
    for listed in await client.list_tools():
        assert len(listed.description) <= 2048, (listed.name, len(listed.description))
    ok("points added after a removal go to the end; every point can be removed; tool descriptions fit in 2048")


async def feature_and_snapshot(client, sid, fx):
    repo = fx["repo"]
    main = str(repo / "app" / "main.py")
    started = await call(client, "start_render", session_id=sid, title="Feature walk", root=str(repo))
    assert started["ok"] and started["url"] == f"{BASE}/s/{sid}/n/{started['narration_id']}", started
    nid = started["narration_id"]
    result = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "Intro: the app starts here.", "markdown": "Intro: the app starts here.", "chapter": "Start"},
        {"say": "Open db.py first.", "file": main, "lines": "1-2", "starts": "def main", "ends": "print('hello')", "chapter": "Main"},
        {"say": "Then the return value.", "file": main, "lines": "3", "starts": "return 0", "ends": "return 0"},
    ])
    assert result["ok"] and len(result["accepted"]) == 3, result
    ok("feature narration: text step, file step and chapters are accepted")

    # the snapshot keeps the copy saved at first use, even after the file changes
    (repo / "app" / "main.py").write_text("def changed():\n    pass\n")
    result = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "Still the old copy.", "file": main, "lines": "1", "starts": "def main", "ends": "def main"},
    ])
    assert result["ok"], result
    result = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "Line eight is not in the copy.", "file": main, "lines": "8", "starts": "pass", "ends": "pass"},
    ])
    assert result["ok"] is False and "checked against the copy saved at first use" in result["errors"][0], result
    ok("a snapshot survives editing the file, and a failed check says it used the saved copy")
    return nid


async def finish_rules(client, nid, fx):
    empty = (await call(client, "start_render", session_id=fx["sid"], title="Empty", root=str(fx["repo"])))["narration_id"]
    nothing = await call(client, "add_steps", narration_id=empty, steps=[])
    assert nothing["ok"] is False and "at least 1" in nothing["errors"][0], nothing
    assert "finish_narration" not in [t.name for t in await client.list_tools()]
    first = await call(client, "add_steps", narration_id=empty, steps=[{"say": "Added later.", "markdown": "Added later."}])
    assert first["ok"] and first["step_count"] == 1 and first["url"].endswith(f"/n/{empty}"), first
    again = await call(client, "add_steps", narration_id=empty, steps=[{"say": "And later again.", "markdown": "And later again."}])
    assert again["ok"] and again["step_count"] == 2, again
    assert "status" not in await call(client, "get_render", narration_id=empty)
    assert "status" not in get(f"/api/narrations/{empty}")
    con = sqlite3.connect(fx["db"])  # a narration closed by the earlier version is open too
    con.execute("UPDATE narrations SET status='finished' WHERE id=?", (empty,))
    con.commit()
    con.close()
    assert (await call(client, "add_steps", narration_id=empty, steps=[{"say": "Reopened.", "markdown": "Reopened."}]))["step_count"] == 3
    ok("a narration never closes: points can be added to it at any time")


async def versions(client, sid, fx):
    repo = fx["repo"]
    # commit: base = parent, ref = the commit
    commit = await call(client, "start_render", session_id=sid, title="Commit two", root=str(repo),
                        base=fx["c2"] + "^", ref=fx["c2"])
    nid = commit["narration_id"]
    main = str(repo / "app" / "main.py")
    result = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "The new helper.", "file": main, "lines": "5-6", "starts": "def extra", "ends": "return 1", "chapter": "Commit"},
        {"say": "The old return.", "file": main, "lines": "3", "starts": "return 0", "ends": "return 0", "side": "old"},
    ])
    assert result["ok"], result
    ok("commit flow: base=<sha>^ and ref=<sha> show the file at both versions")

    # removed file: shown only on the old side
    removed = await call(client, "start_render", session_id=sid, title="Removed", root=str(repo),
                         base=fx["c2"], ref=fx["c3"])
    util = str(repo / "app" / "util.py")
    result = await call(client, "add_steps", narration_id=removed["narration_id"], steps=[
        {"say": "The helper was removed.", "file": util, "lines": "1", "starts": "def helper", "ends": "def helper", "side": "old"},
    ])
    assert result["ok"], result
    result = await call(client, "add_steps", narration_id=removed["narration_id"], steps=[
        {"say": "Nothing new.", "file": util, "lines": "1", "starts": "def helper", "ends": "def helper"},
    ])
    assert result["ok"] is False and "file not found" in result["errors"][0], result
    ok("removed file: old side works, new side says file not found")

    # added file: shown only on the new side
    added = await call(client, "start_render", session_id=sid, title="Added", root=str(repo),
                       base=fx["c3"], ref=fx["c4"])
    new = str(repo / "app" / "new.py")
    result = await call(client, "add_steps", narration_id=added["narration_id"], steps=[
        {"say": "A new file.", "file": new, "lines": "1", "starts": "def fresh", "ends": "def fresh"},
    ])
    assert result["ok"], result
    result = await call(client, "add_steps", narration_id=added["narration_id"], steps=[
        {"say": "Before it existed.", "file": new, "lines": "1", "starts": "def fresh", "ends": "def fresh", "side": "old"},
    ])
    assert result["ok"] is False and "file not found" in result["errors"][0], result
    ok("added file: new side works, old side says file not found")

    # uncommitted changes: base=HEAD, new side is the working folder
    (repo / "app" / "main.py").write_text("def main():\n    print('hi')\n    return 0\n")
    changes = await call(client, "start_render", session_id=sid, title="Changes", root=str(repo), base="HEAD")
    cid = changes["narration_id"]
    result = await call(client, "add_steps", narration_id=cid, steps=[
        {"say": "Before the edit.", "file": main, "lines": "2", "starts": "print('hello')", "ends": "print('hello')", "side": "old"},
        {"say": "After the edit.", "file": main, "lines": "2", "starts": "print('hi')", "ends": "print('hi')"},
    ])
    assert result["ok"], result
    ok("uncommitted changes: base=HEAD compares the working folder with the last commit")
    return cid


async def bad_revisions(client, sid, fx):
    bad = await call(client, "start_render", session_id=sid, title="x", root=str(fx["repo"]), base="no-such-rev")
    assert bad["ok"] is False and "unknown base revision" in bad["error"], bad
    plain = await call(client, "start_render", session_id=sid, title="x", root=str(fx["plain"]), base="HEAD")
    assert plain["ok"] is False and "not inside a git repository" in plain["error"], plain
    ok("bad revision and a folder that is not a git repository are refused")


async def audio_and_links(client, nid, cid):
    def ready():
        steps = get(f"/api/narrations/{nid}")["steps"]
        return steps if all(s["audio"] == "ready" for s in steps) else None

    steps = await wait_until(ready)
    assert len(steps) == 4 and all(s["duration"] and s["duration"] > 0 for s in steps), steps
    first = steps[0]["id"]
    with urllib.request.urlopen(BASE + f"/api/narrations/{nid}/steps/{first}/audio", timeout=5) as res:
        assert res.headers["Content-Type"] == "audio/wav" and res.read(4) == b"RIFF"
    assert get_status(f"/api/narrations/{nid}/steps/st_nope/audio") == 404
    detail = get(f"/api/narrations/{nid}")
    assert detail["compare"] is False and "rows" not in detail["files"][0], "contents are fetched separately"
    main_file = get(f"/api/narrations/{nid}/files/{detail['files'][0]['id']}")
    assert main_file["old_lines"] is None
    assert get_status(f"/api/narrations/{nid}/files/999999") == 404
    assert get_status(f"/api/narrations/{cid}/files/{detail['files'][0]['id']}") == 404  # another narration's file
    assert detail["files"][0]["display"] == "app/main.py", detail["files"][0]
    rows = main_file["rows"]
    assert all(r["op"] == " " for r in rows) and rows[0]["new"] == 1
    ok("audio: every step made a voice, the audio route serves WAV, a missing step is 404")

    changes = get(f"/api/narrations/{cid}")
    assert changes["compare"] is True
    ops = {r["op"] for f in changes["files"] for r in get(f"/api/narrations/{cid}/files/{f['id']}")["rows"]}
    assert {"+", "-", " "} <= ops, ops
    ok("diff rows: added, removed and unchanged rows for a comparison narration")

    summaries = get("/api/narrations")
    assert {s["id"] for s in summaries} >= {nid, cid} and summaries[0]["created_at"] >= summaries[-1]["created_at"]
    sessions = get("/api/sessions")
    session = [s for s in sessions if s["id"] == fx_sid[0]][0]
    assert session["narration_count"] >= 2 and "render_count" not in session, session
    ok("summaries list narrations newest first; sessions count narrations")


async def spoken_and_state(nid, fake):
    assert any("Open db dot py first." == t for t in fake.texts), fake.texts[:5]
    ok("the voice reads 'db.py' as 'db dot py' and the caption stays as written")


async def tts_down(client, sid, fx):
    repo = fx["repo"]
    main = str(repo / "app" / "main.py")
    started = await call(client, "start_render", session_id=sid, title="Offline voice", root=str(repo))
    nid = started["narration_id"]
    result = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "Voice is offline.", "file": main, "lines": "1", "starts": "def", "ends": "def"},
    ])
    assert result["ok"], result

    def failed():
        steps = get(f"/api/narrations/{nid}")["steps"]
        return steps if steps and all(s["audio"] == "failed" for s in steps) else None

    await wait_until(failed)
    step_id = get(f"/api/narrations/{nid}")["steps"][0]["id"]
    assert get_status(f"/api/narrations/{nid}/steps/{step_id}/audio") == 404
    state = await call(client, "get_render", narration_id=nid)
    assert state["steps"][0]["audio"] == "failed", state
    ok("TTS down: tools still succeed, steps are marked failed, and the audio route is 404")
    return nid



async def robustness(client, sid, fx):
    repo = fx["repo"]
    main = str(repo / "app" / "main.py")
    nul = (await call(client, "start_render", session_id=sid, title="NUL", root=str(repo)))["narration_id"]
    result = await call(client, "add_steps", narration_id=nul, steps=[
        {"say": "Kept before the bad one.", "markdown": "Kept before the bad one."},
        {"say": "x", "file": main + "\0.py", "lines": "1", "starts": "def", "ends": "def"},
        {"say": "Never saved.", "markdown": "Never saved."},
    ])
    assert result["ok"] is False and len(result["accepted"]) == 1 and result["failed"]["index"] == 1, result
    assert "NUL" in result["errors"][0], result
    state = await call(client, "get_render", narration_id=nul)
    assert [s["say"] for s in state["steps"]] == ["Kept before the bad one."], state
    ok("a NUL byte in file is a failed step: earlier steps are kept, nothing raises")

    bad_root = await call(client, "start_render", session_id=sid, title="x", root=str(repo) + "\0")
    assert bad_root["ok"] is False and "NUL" in bad_root["error"], bad_root
    ok("a root with a NUL byte is refused without raising")

    if os.geteuid() == 0:
        ok("unreadable file check skipped (running as root can read any file)")
    else:
        locked = repo / "app" / "locked.py"
        locked.write_text("def locked():\n    return 3\n")
        locked.chmod(0)
        try:
            result = await call(client, "add_steps", narration_id=nul, steps=[
                {"say": "Locked file.", "file": str(locked), "lines": "1", "starts": "def locked", "ends": "def locked"},
            ])
        finally:
            locked.chmod(0o644)
        assert result["ok"] is False and result["failed"]["index"] == 0 and "cannot read" in result["errors"][0], result
        ok("an unreadable file is a failed step with a reason, not a crash")

    far = await call(client, "add_steps", narration_id=nul, steps=[
        {"say": "Wrong range.", "file": main, "lines": "1-2", "starts": "return 1", "ends": "return 1"},
    ])
    assert far["ok"] is False and "is on line(s) 6" in far["errors"][0], far
    gone = await call(client, "add_steps", narration_id=nul, steps=[
        {"say": "Nowhere.", "file": main, "lines": "1", "starts": "nonexistent words", "ends": "nonexistent words"},
    ])
    assert gone["ok"] is False and "not found anywhere in the file" in gone["errors"][0], gone
    ok("starts is searched in the whole file and the lines where it is are reported")


async def many_steps(client, sid, fx):
    nid = (await call(client, "start_render", session_id=sid, title="Long one", root=str(fx["repo"])))["narration_id"]
    many = [{"say": f"Long point {n}.", "markdown": f"Long point {n}."} for n in range(21)]
    too_many = await call(client, "add_steps", narration_id=nid, steps=many)
    assert too_many["ok"] is False and too_many["accepted"] == [], too_many
    assert "at most 20" in too_many["errors"][0] and nid in too_many["errors"][0], too_many
    assert get(f"/api/narrations/{nid}")["steps"] == []
    ok("more than 20 points in one call saves nothing and says to send them in batches")
    big = [{"say": f"Big {n}.", "markdown": "x" * 700_000} for n in range(3)]  # 2.1 MB of text, 3 points
    too_big = await call(client, "add_steps", narration_id=nid, steps=big)
    assert too_big["ok"] is False and too_big["accepted"] == [], too_big
    assert "2 MB" in too_big["errors"][0] and "more calls" in too_big["errors"][0], too_big
    assert get(f"/api/narrations/{nid}")["steps"] == []
    ok("a call over 2 MB of text saves nothing and says to split it")
    for n in range(0, 250, 5):
        more = await call(client, "add_steps", narration_id=nid, steps=[{"say": f"Long point {k}.", "markdown": f"Long point {k}."} for k in range(n, n + 5)])
        assert more["ok"] and more["step_count"] == n + 5, more
    half = await call(client, "add_steps", narration_id=nid, steps=[{"say": "Good.", "markdown": "Good."}, {"say": " ", "markdown": " "}, {"say": "Later.", "markdown": "Later."}])
    assert half["ok"] is False and half["step_count"] == 251 and half["failed"]["index"] == 1, half
    assert nid in half["next"] and "do NOT start a new narration" in half["next"], half
    assert half["not_saved"] == [{"index": 1, "say": " "}, {"index": 2, "say": "Later."}], half
    assert "2 from this call were NOT saved" in half["next"] and "ALL 2" in half["next"], half
    said = [s["say"] for s in get(f"/api/narrations/{nid}")["steps"]]
    assert said == [f"Long point {n}." for n in range(250)] + ["Good."], said[:5]
    await wait_until(lambda: all(s["audio"] == "ready" for s in get(f"/api/narrations/{nid}")["steps"]), timeout=240)
    before = get(f"/api/narrations/{nid}")
    assert get(f"/api/narrations/{nid}?since={before['rev']}")["steps"] == []
    mark = get(f"/api/narrations/{nid}")["rev"]
    await call(client, "add_steps", narration_id=nid, steps=[{"say": "One more.", "markdown": "One more."}])
    changed = get(f"/api/narrations/{nid}?since={mark}")
    assert [s["say"] for s in changed["steps"]] == ["One more."] and changed["rev"] > mark, changed
    assert len(get(f"/api/narrations/{nid}?since=junk")["steps"]) == 252
    ok("asking for changes returns only the points added or changed since")
    long_file = fx["repo"] / "app" / "long.py"
    long_file.write_text("".join(f"line {n}\n" for n in range(1, 1001)))
    whole = await call(client, "add_steps", narration_id=nid,
                       steps=[{"say": "All of it.", "file": str(long_file), "lines": "1-1000", "starts": "line 1", "ends": "line 1000"}])
    assert whole["ok"], whole
    ok("a range can be any length")
    ok("no step limit: 251 points over several calls, kept in order; a failure says to continue the same narration")


def voice_order():
    """The viewer's point and the next few come first; the rest stay in arrival order."""
    sys.path.insert(0, str(ROOT))
    from narration import Narrator

    narrator = Narrator(None, None, "", None, None)
    narrator.waiting = {f"s{n}": ("a", n, n) for n in range(1, 13)}
    narrator.waiting["other"] = ("b", 8, 13)
    narrator.focus("a", 8)
    order = []
    while narrator.waiting:
        order.append(narrator._next_step()[0])
        if len(order) == 2:
            narrator.focus("a", 3)  # the reader jumps back while voices are being made
    assert order == ["s8", "s9", "s3", "s4", "s5", "s6", "s7", "s1", "s2", "s10", "s11", "s12", "other"], order
    ok("the voice for the point on screen and the next few is made before the rest")


def caption_timing():
    """The word timing runs in the browser; node can run the same file."""
    script = """
    import {splitWords, wordSpans, wordAt, partStarts, partOf} from './web/src/lib/captions.ts'
    const firsts = partStarts(['One two.', 'Three four five, six.', 'Seven.'])
    const words = splitWords('One two. Three four five, six. Seven.')
    const pauses = [[0, 0.25], [1.5, 1.9], [4.0, 4.3], [5.0, 5.4], [6.6, 7]]
    const spans = wordSpans(words, 7, pauses)
    console.log(JSON.stringify({sentences: words.map(w => w.sentence), spans,
      at: [0, 0.3, 1.7, 1.95].map(t => wordAt(spans, t)), plain: wordSpans(words, 7, []),
      silent: wordSpans(words, 2, [[0, 2]]), firsts, parts: [-1, 0, 1, 2, 5, 6].map(w => partOf(firsts, w))}))
    """
    out = json.loads(subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", script], cwd=ROOT,
                                    check=True, capture_output=True, text=True).stdout)
    spans = out["spans"]
    assert out["sentences"] == [0, 0, 1, 1, 1, 1, 2], out
    starts = [round(s["start"], 2) for s in spans]
    # each sentence and the comma clause begin where their pause ends
    assert starts[0] == 0.25 and starts[2] == 1.9 and starts[5] == 4.3 and starts[6] == 5.4, starts
    assert round(spans[1]["end"], 2) == 1.5 and round(spans[-1]["end"], 2) == 6.6, spans
    for key in ("spans", "plain", "silent"):
        assert len(out[key]) == 7 and all(a["start"] <= a["end"] <= b["start"] + 1e-6 for a, b in zip(out[key], out[key][1:])), key
    assert out["at"] == [-1, 0, 1, 2], out["at"]  # nothing yet, first word, held through a pause, next sentence
    assert out["firsts"] == [0, 2, 6] and out["parts"] == [0, 0, 0, 1, 1, 2], out
    ok("caption timing: pauses pin the punctuation, words stay in order, and a silent clip still works")


def network_access():
    """Any device on the local network gets in; the public internet and other websites' browsers do not."""
    sys.path.insert(0, str(ROOT))
    import server

    for address in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "172.20.0.3", "100.97.175.46"):
        assert server.local_network(address), address
    for address in ("8.8.8.8", "100.200.0.1", "not-an-address"):
        assert not server.local_network(address), address
    port, name = server.PORT, socket.gethostname()
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"192.168.7.206:{port}", f"{name}.local:{port}"):
        assert server.own_host(host), host
    for host in (f"evil.example:{port}", f"127.0.0.1.evil.example:{port}", "192.168.7.206:1", "192.168.7.206", "", None):
        assert not server.own_host(host), host
    ok("network access: local devices and own addresses pass; public clients and foreign domain names do not")


def video_timing():
    """The MP4's timeline: each run of subtitles about the same lines is read once, top to bottom."""
    sys.path.insert(0, str(ROOT))
    import video

    def play(shots, tops, clip, page=2.0):
        events, total = video.timeline(shots, tops, clip, page)
        shown = video.frames(events, total)
        assert sum(count for _, _, count in shown) == total and all(count > 0 for _, _, count in shown), shown
        return shown, total / video.FPS

    # three sentences about one tall block: it scrolls down once and never jumps back to the top
    sentences = [{"at": at, "part": None} for at in (0, 4.0, 8.0)]
    shown, seconds = play(sentences, [[0, 300, 600]] * 3, 12.0)
    scrolls = [top for _, top, _ in shown]
    assert scrolls == sorted(scrolls) and scrolls[0] == 0 and scrolls[-1] == 600, scrolls
    assert sorted({shot for shot, _, _ in shown}) == [0, 1, 2] and abs(seconds - 12.4) < 0.1, (shown, seconds)
    # parts: each has its own place, and the change between them is a scroll of a few single frames
    parts = [{"at": 0, "part": 0}, {"at": 3.0, "part": 1}]
    shown, _ = play(parts, [[0], [500]], 6.0)
    assert [c for _, _, c in shown].count(1) >= video.SCROLL_FRAMES and shown[-1][:2] == (1, 500), shown
    # a long card with a short voice is slowed down so every screen can be read; a short one is not
    _, long = play([{"at": 0, "part": None}], [[0, 400, 800, 1200]], 3.0, video.CARD_PAGE_SECONDS)
    _, short = play([{"at": 0, "part": None}], [[0]], 3.0, video.CARD_PAGE_SECONDS)
    assert long >= 4 * video.CARD_PAGE_SECONDS and abs(short - 3.4) < 0.1, (long, short)
    ok("video timing: tall blocks scroll once, parts move the view, and long cards get time to be read")


async def video_export(client, nid):
    """The whole export through the web routes: a real MP4 with picture and sound of equal length."""
    url = f"{BASE}/api/narrations/{nid}/video"

    def send(address, method="GET"):
        try:
            with urllib.request.urlopen(urllib.request.Request(address, method=method), timeout=60) as reply:
                return reply.status, reply.headers, reply.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    assert (await asyncio.to_thread(send, url + "/file"))[0] == 404
    assert (await asyncio.to_thread(send, f"{BASE}/api/narrations/n_missing/video", "POST"))[0] == 404
    status, _, body = await asyncio.to_thread(send, url + "?theme=light", "POST")
    assert status == 202, (status, body)
    for _ in range(600):
        state = json.loads((await asyncio.to_thread(send, url))[2])
        if state["state"] not in ("waiting", "running"):
            break
        await asyncio.sleep(0.5)
    assert state["state"] == "done" and state["progress"] == 1.0, state
    status, headers, data = await asyncio.to_thread(send, url + "/file")
    assert status == 200 and headers["content-type"] == "video/mp4" and ".mp4" in headers["content-disposition"], headers
    with tempfile.NamedTemporaryFile(suffix=".mp4") as file:
        file.write(data)
        file.flush()
        probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", file.name],
                                          check=True, capture_output=True, text=True).stdout)["streams"]
    picture, sound = sorted(probe, key=lambda s: s["codec_type"], reverse=True)
    assert (picture["codec_name"], picture["width"], picture["height"]) == ("h264", 1920, 1080), picture
    voiced = sum(step["duration"] for step in get(f"/api/narrations/{nid}")["steps"])
    assert sound["codec_name"] == "aac" and float(picture["duration"]) >= voiced, (sound, voiced)
    assert abs(float(picture["duration"]) - float(sound["duration"])) < 0.2, (picture["duration"], sound["duration"])
    ok("video export: the web routes make a 1080p MP4 whose picture and sound are the same length")


async def ui_setup(client, sid, fx):
    """Files and narrations the browser checks need: a walk through a long file, and one still being made."""
    repo = fx["repo"]
    (repo / "app" / "main.py").write_text("def main():\n    print('hello')\n    return 0\n")
    (repo / "app" / "big.py").write_text("".join(f"line {n}\n" if n != 150 else "TARGET = True\n" for n in range(1, 201)))
    main = str(repo / "app" / "main.py")
    big = str(repo / "app" / "big.py")
    walk = (await call(client, "start_render", session_id=sid, title="UI walk", root=str(repo)))["narration_id"]
    result = await call(client, "add_steps", narration_id=walk, steps=[
        {"say": "Intro for the walk.", "markdown": "Intro for the walk.", "chapter": "Start"},
        {"say": "The main function.", "file": main, "lines": "1-2", "starts": "def main", "ends": "print('hello')", "chapter": "Main"},
        {"say": "It returns zero.", "file": main, "lines": "3", "starts": "return 0", "ends": "return 0"},
        {"say": "Far down the file.", "file": big, "lines": "150", "starts": "TARGET", "ends": "TARGET", "chapter": "Deep"},
    ])
    assert result["ok"], result
    live = (await call(client, "start_render", session_id=sid, title="Still being made", root=str(repo)))["narration_id"]
    await call(client, "add_steps", narration_id=live, steps=[{"say": "The first point.", "markdown": "The first point."}])
    return walk, live


async def ui_checks(sid, walk, changes, live, client, walk_root):
    from playwright.async_api import async_playwright, expect

    errors: list[str] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        count = page.locator(".narr-count")
        requests: list[tuple[str, str]] = []
        page.on("request", lambda r: requests.append((r.method, r.url)))

        # the dashboard lists narrations under their session
        await page.goto(BASE + f"/s/{sid}")
        await page.get_by_role("button", name="Show renders in Narration tests").click()
        await page.locator('button[title="UI walk"]').click()
        await expect(page).to_have_url(f"{BASE}/s/{sid}/n/{walk}")
        ok("the sidebar lists narrations under the session and opens the player")

        await expect(count).to_have_text("1 of 4")
        await expect(page.locator(".narr-doc")).to_contain_text("Intro for the walk.")
        await expect(page.get_by_text("4 points ·")).to_be_visible()
        await expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
        await page.wait_for_timeout(2500)  # longer than a clip: it must not start or advance by itself
        await expect(count).to_have_text("1 of 4")
        assert await page.evaluate("document.querySelector('audio').paused")
        ok("opening shows the first point, paused, with the point count and length")

        await press_play(page)
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        await expect(count).to_have_text("1 of 4")
        await page.keyboard.press("Space")
        await expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
        await page.keyboard.press("Space")
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        ok("Play starts the walk and Space pauses and resumes it")

        # one bar for the current point, seekable like a video (the fake clip is 2 seconds)
        bar = page.get_by_role("slider", name="Position in this point")
        await expect(bar).to_have_count(1)
        await expect(bar).to_be_enabled()
        now = "document.querySelector('audio').currentTime"
        box = await bar.bounding_box()
        await page.mouse.click(box["x"] + box["width"] * 0.6, box["y"] + box["height"] / 2)
        at = await page.evaluate(now)
        assert 0.9 < at < 1.7, at
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        await page.keyboard.press("Space")  # the bar has focus: Space still pauses
        await expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
        await page.mouse.click(box["x"] + box["width"] * 0.25, box["y"] + box["height"] / 2)
        await page.wait_for_timeout(500)
        at = await page.evaluate(now)
        assert 0.3 < at < 0.7, at
        assert await page.evaluate("document.querySelector('audio').paused")
        await expect(count).to_have_text("1 of 4")
        await page.keyboard.press("Space")
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        assert await page.evaluate(now) >= 0.3, "Play resumes from the clicked place"
        ok("the progress bar seeks within the current point and keeps playing or paused as it was")

        await expect(page.get_by_text("You are at the end")).to_be_visible(timeout=30000)
        await expect(page.locator(".narr-files")).to_contain_text("app/big.py")
        ok("auto-advance reaches the end card, which lists the files covered")

        await page.locator(".narr-end").get_by_role("button", name="Replay").click()
        await expect(count).to_have_text("1 of 4")
        await page.get_by_role("button", name="The main function.").click()
        await expect(count).to_have_text("2 of 4")
        await expect(page.locator(".narr-line.is-lit")).to_have_count(2)
        await expect(page.locator(".narr-line.is-lit").first).to_contain_text("def main")
        await page.get_by_role("button", name="Previous", exact=True).click()
        await expect(count).to_have_text("1 of 4")
        await page.get_by_role("button", name="Next", exact=True).click()
        await expect(count).to_have_text("2 of 4")
        ok("point buttons, Previous, Next and Replay work")

        await page.get_by_role("button", name="It returns zero.").click()
        await expect(page.locator(".narr-line.is-lit")).to_have_count(1)
        await expect(page.locator(".narr-line.is-lit")).to_contain_text("return 0")
        await expect(page.locator(".narr-line.is-dim").first).to_be_visible()
        ok("the current range is highlighted on the right line and other lines are dimmed")

        await page.get_by_role("button", name="Far down the file.").click()
        lit = page.locator(".narr-line.is-lit")
        await expect(lit).to_contain_text("TARGET")
        code_box = await page.locator(".narr-code").bounding_box()
        lit_box = await lit.bounding_box()
        assert lit_box and code_box and lit_box["y"] - code_box["y"] < code_box["height"] * 0.5, (lit_box, code_box)
        await expect(page.get_by_role("button", name="Back to current point")).to_have_count(0)
        ok("a far line scrolls into view without showing the back button")

        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        await page.locator(".narr-code").hover()
        await page.mouse.wheel(0, 400)
        back = page.get_by_role("button", name="Back to current point")
        await expect(back).to_be_visible()
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        assert not await page.evaluate("document.querySelector('audio').paused"), "scrolling must not stop the sound"
        scrolled = await page.locator(".narr-code").evaluate("e => e.scrollTop")
        await page.get_by_role("button", name="Pause").click()
        await expect(back).to_be_visible()  # pausing does not pull the reader back
        assert await page.locator(".narr-code").evaluate("e => e.scrollTop") == scrolled
        ok("scrolling keeps the sound playing, and pausing leaves the code where the reader put it")
        await back.click()
        await expect(back).to_have_count(0)
        await press_play(page)
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        ok("Back to current point re-attaches the code")

        await page.goto(BASE + f"/s/{sid}/n/{changes}")
        await press_play(page)
        await expect(page.locator(".narr-line.is-del").first).to_be_visible()
        await expect(page.locator(".narr-line.is-add").first).to_be_visible()
        colour = await page.locator(".narr-line.is-del").first.evaluate("e => getComputedStyle(e).backgroundColor")
        assert colour not in ("rgba(0, 0, 0, 0)", "transparent"), colour
        ok("comparison view colours removed and added lines")

        await page.goto(BASE + f"/s/{sid}/n/{walk}")
        await press_play(page)
        await expect(page.get_by_text("You are at the end")).to_be_visible(timeout=30000)
        await page.goto(BASE + f"/s/{sid}/n/{walk}")
        await press_play(page)
        await expect(count).to_have_text("1 of 4")
        await page.get_by_role("button", name="It returns zero.").click()
        await page.reload()
        await expect(page.get_by_role("button", name="Resume from point 3")).to_be_visible()
        ok("a saved position is offered when the narration is opened again")

        # a new render must not take the reader away from the narration
        await make_doc(client, sid, "Side render", markdown="# Side\n\nSome text.")
        await page.wait_for_timeout(1500)
        assert f"/n/{walk}" in page.url, page.url
        await expect(page.get_by_role("button", name="New render")).to_be_visible()
        ok("a render published while a narration is playing does not move the reader; a notice offers it")

        # one session, one timeline, inside the normal dashboard
        await page.goto(BASE + f"/s/{sid}/n/{walk}")
        await expect(page.get_by_role("button", name="Show or hide sessions")).to_be_visible()
        panel = page.get_by_role("complementary", name="Points and history")
        await expect(panel.get_by_role("navigation", name="Points")).to_be_visible()
        await panel.get_by_role("button", name="The main function.").click()  # picking a point shows it
        await expect(count).to_have_text("2 of 4")
        await panel.get_by_role("button", name="history").click()
        await expect(panel.get_by_text("Side render")).to_be_visible()
        await expect(panel.get_by_text("UI walk")).to_be_visible()
        await panel.get_by_role("button", name="points").click()
        await expect(panel.get_by_role("navigation", name="Points")).to_be_visible()
        await page.keyboard.press("]")
        await expect(page).not_to_have_url(f"{BASE}/s/{sid}/n/{walk}")
        await page.keyboard.press("[")
        await expect(page).to_have_url(f"{BASE}/s/{sid}/n/{walk}")
        ok("the player sits in the dashboard, with Points and History tabs and previous/next across both kinds")

        # following the session: new items of either kind open by themselves, until Play is pressed
        follow = (await call(client, "start_session", name="Follow check", agent="Test"))["session_id"]
        first = await make_doc(client, follow, "A doc", markdown="Text.")
        await page.goto(BASE + f"/s/{follow}")
        await expect(page.get_by_text("Text.", exact=True)).to_be_visible()  # a document opens in the player, as its card
        story = await call(client, "start_render", session_id=follow, title="A story", root=walk_root)
        await expect(page).to_have_url(f"{BASE}/s/{follow}/n/{story['narration_id']}")
        await call(client, "add_steps", narration_id=story["narration_id"], steps=[{"say": "Only point.", "markdown": "Only point."}])
        second = await make_doc(client, follow, "Later doc", markdown="More.")
        await expect(page).to_have_url(f"{BASE}/s/{follow}/n/{second['narration_id']}")
        assert [first["number"], story["number"], second["number"]] == [1, 2, 3], (first, story, second)
        await page.get_by_role("button", name="Previous render").click()
        await expect(page.get_by_role("button", name="Play view")).to_have_attribute("aria-pressed", "true")  # Play is the default
        await press_play(page)
        await make_doc(client, follow, "Third doc", markdown="Even more.")
        await expect(page.get_by_role("button", name="New render")).to_be_visible()
        assert f"/n/{story['narration_id']}" in page.url, page.url
        ok("documents and narrations share numbers; following opens new ones until a narration is playing")

        # captions: at the bottom, with the spoken word lit
        await page.goto(BASE + f"/s/{sid}/n/{walk}")
        await page.get_by_role("button", name="The main function.").click()
        caption = page.locator(".narr-foot .narr-caption")
        await expect(caption).to_have_text("The main function.")
        await expect(caption.locator(".narr-word.is-now")).to_have_count(0)
        await press_play(page)
        seen = set()
        for _ in range(14):
            now = caption.locator(".narr-word.is-now")
            if await now.count():
                seen.add(await now.first.inner_text())
            await page.wait_for_timeout(100)
        assert len(seen) >= 2, seen
        ok("the bottom caption lights the word being spoken and it moves with the audio")

        await page.get_by_role("button", name="Far down the file.").click()
        await page.get_by_role("button", name="Pause").click()
        bar = page.get_by_role("slider", name="Position in this point")
        await expect(bar).to_be_enabled()
        await bar.focus()
        await page.keyboard.press("End")
        await page.keyboard.press("ArrowLeft")
        await expect(caption.locator(".narr-word.is-now")).to_have_text("file.")
        await page.keyboard.press("Home")
        await expect(caption.locator(".narr-word.is-now")).to_have_count(0)
        ok("seeking moves the lit word, also while paused")
        await page.get_by_role("button", name="Hide captions").click()
        await expect(caption).to_have_count(0)
        await page.get_by_role("button", name="Show captions").click()
        await expect(caption).to_have_count(1)
        ok("CC hides and shows the caption")

        # light updates: each file once per visit, then only changes
        requests.clear()
        await page.goto(BASE + f"/s/{sid}/n/{walk}")
        for label in ("The main function.", "Far down the file.", "It returns zero.", "Far down the file."):
            await page.get_by_role("button", name=label).click()
        await expect(page.locator(".narr-line.is-lit")).to_contain_text("TARGET")
        await make_doc(client, sid, "Another side render", markdown="Text.")
        await page.wait_for_timeout(1500)
        files = [u for _, u in requests if f"/api/narrations/{walk}/files/" in u]
        assert len(files) == len(set(files)) == 2, files
        updates = [u for _, u in requests if f"/api/narrations/{walk}?since=" in u]
        assert updates[0].endswith("since=-1") and len(updates) > 1 and not updates[-1].endswith("since=-1"), updates
        assert any(m == "POST" and f"/api/narrations/{walk}/focus?position=4" in u for m, u in requests), requests
        ok("each file is downloaded once, updates ask only for changes, and the point on screen is reported")

        # points added at the end: soon after, they play on; much later, they wait for a click
        await page.goto(BASE + f"/s/{sid}/n/{live}")
        await press_play(page)
        end_card = page.locator(".narr-end")
        await expect(end_card).to_contain_text("Points added later appear here.", timeout=20000)
        await expect(page.get_by_text("still being created")).to_have_count(0)
        await call(client, "add_steps", narration_id=live, steps=[{"say": "The second point.", "markdown": "The second point."}])
        await expect(count).to_have_text("2 of 2", timeout=30000)
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        ok("points added soon after the end play on by themselves")

        await expect(end_card).to_be_visible(timeout=20000)
        await page.evaluate("(() => { const now = Date.now; Date.now = () => now() + 180000 })()")  # three minutes pass
        await call(client, "add_steps", narration_id=live, steps=[{"say": "Much later.", "markdown": "Much later."}, {"say": "And more.", "markdown": "And more."}])
        resume = end_card.get_by_role("button", name="Continue with 2 new points")
        await expect(resume).to_be_visible(timeout=20000)
        await page.wait_for_timeout(2500)
        assert await page.evaluate("document.querySelector('audio').paused"), "late points must not start sound"
        await expect(count).to_have_text("2 of 4")
        await resume.click()
        await expect(count).to_have_text("3 of 4")
        await expect(page.get_by_role("button", name="Pause")).to_be_visible()
        ok("points added later wait for Continue, then play from the first new one")

        assert not errors, errors  # checked before the deliberate 404 below
        ok("no console or page errors on the player pages")

        await page.goto(BASE + f"/s/{sid}/n/n_missing")
        await expect(page.get_by_text("Narration not found")).to_be_visible()
        ok("an unknown narration shows a not-found message")

        if SHOTS:
            await page.goto(BASE + f"/s/{sid}/n/{walk}")
            await press_play(page)
            await page.get_by_role("button", name="Far down the file.").click()
            await expect(page.locator(".narr-line.is-lit")).to_contain_text("TARGET")
            await page.get_by_role("button", name="Pause").click()
            await page.wait_for_timeout(600)
            await page.screenshot(path=f"{SHOTS}/narration-dark.png")
            await page.get_by_role("button", name="The main function.").click()
            await press_play(page)
            await expect(page.locator(".narr-caption .narr-word.is-now")).to_be_visible()
            await page.get_by_role("button", name="Pause").click()
            await page.screenshot(path=f"{SHOTS}/caption-dark.png")
            await page.get_by_role("button", name="Far down the file.").click()
            await page.get_by_role("button", name="Light mode").click()
            await page.wait_for_timeout(300)
            await page.screenshot(path=f"{SHOTS}/narration-light.png")
            await page.goto(BASE + f"/s/{sid}/n/{changes}")
            await press_play(page)
            await expect(page.locator(".narr-line.is-del").first).to_be_visible()
            await page.wait_for_timeout(300)
            await page.screenshot(path=f"{SHOTS}/narration-diff-light.png")
            ok(f"screenshots saved in {SHOTS}")

        await browser.close()


async def ui_voice_down(sid, nid):
    from playwright.async_api import async_playwright, expect

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        await page.goto(BASE + f"/s/{sid}/n/{nid}")
        await expect(page.get_by_text("Voice unavailable — read and press Next")).to_be_visible(timeout=30000)
        await page.wait_for_timeout(800)
        await expect(page.get_by_role("button", name="Pause")).to_have_count(0)
        await browser.close()
    ok("voice unavailable: the page says so, does not advance, and offers Next")


def old_database_upgrade(work: str):
    """An older database: each render becomes a one-card narration, and narrations get numbers after the renders."""
    sys.path.insert(0, str(ROOT))
    from db import DB

    path = Path(work) / "old.db"
    db = DB(path)
    sid = db.create_session("old", None)
    # a render with two versions and a subtitle: only the latest version is moved
    query(path, "INSERT INTO renders(id, session_id, number, title, subtitle, section, markdown, created_at, version, updated_at) "
                "VALUES('r_old', ?, 1, 'Old render', 'A subtitle', NULL, 'Second body.', '2026-01-02T10:00:00+00:00', 2, '2026-01-03T10:00:00+00:00')", sid)
    query(path, "INSERT INTO render_versions(render_id, version, title, subtitle, section, markdown, updated_at) "
                "VALUES('r_old', 1, 'Old render', 'A subtitle', NULL, 'First body.', '2026-01-02T10:00:00+00:00')")
    a = db.create_narration(sid, "first", "/tmp", None, None)["id"]
    b = db.create_narration(sid, "second", "/tmp", None, None)["id"]
    query(path, "ALTER TABLE narrations DROP COLUMN number")
    query(path, "ALTER TABLE narrations DROP COLUMN rev")
    query(path, "ALTER TABLE narration_steps DROP COLUMN rev")
    db = DB(path)
    assert [db.narration(a)["number"], db.narration(b)["number"]] == [2, 3]
    assert db.narration(a)["rev"] == 0
    moved = db.moved_render("r_old")
    assert moved and moved["session_id"] == sid, moved
    narration = db.narration(moved["narration_id"])
    steps = db.narration_steps(narration["id"])
    assert narration["number"] == 1 and narration["title"] == "Old render" and narration["root"] == ""
    assert narration["created_at"] == "2026-01-02T10:00:00+00:00", narration
    assert len(steps) == 1 and steps[0]["position"] == 1 and steps[0]["audio"] == "pending", steps
    assert steps[0]["markdown"] == "*A subtitle*\n\nSecond body.", steps[0]["markdown"]
    assert steps[0]["say"] == "Old render.", steps[0]["say"]
    assert db.create_narration(sid, "third", "/tmp", None, None)["number"] == 4
    assert query(path, "SELECT COUNT(*) FROM renders")[0][0] == 1 and query(path, "SELECT COUNT(*) FROM render_versions")[0][0] == 1
    counts = "SELECT (SELECT COUNT(*) FROM narrations), (SELECT COUNT(*) FROM narration_steps), (SELECT COUNT(*) FROM render_moves)"
    before = query(path, counts)
    DB(path)
    DB(path)  # starting again changes nothing
    assert query(path, counts) == before, (before, query(path, counts))
    assert DB(path).narration(a)["number"] == 2
    ok("an older database is upgraded: a render becomes a narration with its latest version, and nothing is made twice")


def seed_legacy_render(db_path: str):
    """A render saved before renders became narrations; the server moves it when it starts."""
    sys.path.insert(0, str(ROOT))
    from db import DB

    sid = DB(Path(db_path)).create_session("Legacy renders", None)
    query(db_path, "INSERT INTO renders(id, session_id, number, title, subtitle, section, markdown, created_at, version, updated_at) "
                   "VALUES('r_legacy', ?, 1, 'Legacy render', NULL, NULL, 'Old body.', '2026-01-02T10:00:00+00:00', 1, NULL)", sid)


def old_links(db_path: str):
    """Links to a render from before renders became narrations go to the narration that replaced it."""
    sid, nid = query(db_path, "SELECT r.session_id, m.narration_id FROM render_moves m JOIN renders r ON r.id=m.render_id "
                              "WHERE m.render_id='r_legacy'")[0]
    assert location(f"/s/{sid}/r/r_legacy") == (302, f"/s/{sid}/n/{nid}"), location(f"/s/{sid}/r/r_legacy")
    assert location("/view/r_legacy") == (302, f"/view/{nid}"), location("/view/r_legacy")
    assert location("/api/shared/r_legacy")[0] == 302 and get("/api/shared/r_legacy")["id"] == nid
    assert location(f"/s/{sid}/r/r_unknown")[0] == 404 and location("/view/r_unknown")[0] == 404
    assert get_status("/api/shared/r_unknown") == 404
    ok("old render links redirect to the narration that replaced the render; an unknown render is 404")


async def editing_steps(client, sid, fx):
    """get_step and update_step: exact markdown edits, a refused change saves nothing, wrong fields are refused."""
    started = await call(client, "start_render", session_id=sid, title="Edit check")
    nid = started["narration_id"]
    added = await call(client, "add_steps", narration_id=nid, steps=[{"say": "First words.", "markdown": "## Title\n\nOld text here.\n"}])
    step_id = added["accepted"][0]
    got = await call(client, "get_step", narration_id=nid, step_id=step_id)
    assert got["ok"] and got["step"]["markdown"].startswith("## Title"), got
    edited = await call(client, "update_step", narration_id=nid, step_id=step_id, edits=[{"old_text": "Old text", "new_text": "New text"}])
    assert edited["ok"] and "New text" in edited["step"]["markdown"] and edited["step"]["say"] == "First words.", edited
    assert "New text" in edited["changed"], edited
    bad = await call(client, "update_step", narration_id=nid, step_id=step_id, edits=[{"old_text": "nowhere", "new_text": "x"}])
    assert not bad["ok"] and "Nothing was saved" in bad["errors"][0], bad
    assert "New text" in (await call(client, "get_step", narration_id=nid, step_id=step_id))["step"]["markdown"]
    said = await call(client, "update_step", narration_id=nid, step_id=step_id, say="Changed words.")
    assert said["ok"] and said["step"]["say"] == "Changed words.", said
    wrong = await call(client, "update_step", narration_id=nid, step_id=step_id, file="/tmp/none.md")
    assert not wrong["ok"] and "cannot change on a markdown card" in wrong["errors"][0], wrong
    missing = await call(client, "get_step", narration_id=nid, step_id="st_nope")
    assert not missing["ok"], missing

    # a code point voiced by parts: its parts can be replaced, say is refused, a range that leaves a part out is refused
    code = (await call(client, "start_render", session_id=sid, title="Code edits", root=str(fx["repo"])))["narration_id"]
    main = str(fx["repo"] / "app" / "main.py")
    parted = (await call(client, "add_steps", narration_id=code, steps=[{"file": main, "lines": "1-3", "starts": "def main", "ends": "return 0",
              "parts": [{"say": "It prints.", "lines": "1-2", "starts": "def main", "ends": "print"}, {"say": "It returns.", "lines": "3", "starts": "return 0"}]}]))
    pid = parted["accepted"][0]
    refused = await call(client, "update_step", narration_id=code, step_id=pid, say="Nope.")
    assert not refused["ok"] and "parts" in refused["errors"][0], refused
    replaced = await call(client, "update_step", narration_id=code, step_id=pid, parts=[{"say": "All of it.", "lines": "1-3", "starts": "def main", "ends": "return 0"}])
    assert replaced["ok"] and replaced["step"]["say"] == "All of it." and len(replaced["step"]["parts"]) == 1, replaced
    chaptered = await call(client, "update_step", narration_id=code, step_id=pid, chapter="Main")
    assert chaptered["ok"] and chaptered["step"]["parts"] == replaced["step"]["parts"], chaptered
    narrowed = await call(client, "update_step", narration_id=code, step_id=pid, lines="1-2", starts="def main", ends="print")
    assert not narrowed["ok"] and "outside" in narrowed["errors"][0], narrowed

    # the viewer chooses whether a card is in the video; code points have no such choice
    def choose(n, s, include):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{BASE}/api/narrations/{n}/steps/{s}/video?include={include}", method="POST"), timeout=5) as res:
                return res.status
        except urllib.error.HTTPError as error:
            return error.code
    assert choose(nid, step_id, 0) == 204
    assert (await call(client, "get_step", narration_id=nid, step_id=step_id))["step"]["exclude_from_video"] is True
    assert choose(nid, step_id, 1) == 204
    assert (await call(client, "get_step", narration_id=nid, step_id=step_id))["step"]["exclude_from_video"] is False
    assert choose(code, pid, 0) == 404
    ok("get_step and update_step: exact markdown edits, a refused change saves nothing, wrong fields are refused")


async def diagram_checks(client, sid, fx):
    """Markdown cards are checked in the browser, as the render tool did: a broken diagram is refused at its index."""
    nid = (await call(client, "start_render", session_id=sid, title="Diagram checks"))["narration_id"]
    broken = "Before the diagram.\n\n```mermaid\nthis is not a diagram\n```\n"
    result = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "One.", "markdown": "# One\n\nFine."},
        {"say": "Two.", "markdown": "## Two\n\n```mermaid\nflowchart TD\n  A --> B\n```\n"},
        {"say": "Three.", "markdown": broken},
        {"say": "Four.", "markdown": "Never checked."},
    ])
    assert result["ok"] is False and len(result["accepted"]) == 2 and result["failed"]["index"] == 2, result
    assert "mermaid" in result["failed"]["error"] and "line" in result["failed"]["error"], result
    assert [s["index"] for s in result["not_saved"]] == [2, 3], result
    assert [s["say"] for s in get(f"/api/narrations/{nid}")["steps"]] == ["One.", "Two."]
    ok("a markdown card with a broken diagram is refused at its index; earlier points stay saved")

    step_id = result["accepted"][0]
    refused = await call(client, "update_step", narration_id=nid, step_id=step_id, edits=[{"old_text": "Fine.", "new_text": broken}])
    assert refused["ok"] is False and "Nothing was saved" in refused["errors"][0] and "mermaid" in refused["errors"][0], refused
    assert (await call(client, "get_step", narration_id=nid, step_id=step_id))["step"]["markdown"] == "# One\n\nFine."
    fixed = await call(client, "update_step", narration_id=nid, step_id=step_id, edits=[{"old_text": "Fine.", "new_text": "Checked."}])
    assert fixed["ok"] and "Checked." in fixed["step"]["markdown"], fixed
    ok("update_step with a broken diagram saves nothing; a valid change is saved")


async def reading_checks(client, sid, fx):
    """get_render shows position, exclude_from_video and preview; get_step reads long cards in parts."""
    nid = (await call(client, "start_render", session_id=sid, title="Reading checks"))["narration_id"]
    short = "# Short\n\nTiny."
    doc = "# Intro\n\nApples here.\n\n## Middle\n\n" + "\n".join(f"filler line {n} " + "x" * 90 for n in range(1, 301)) \
        + "\n\n## End\n\nThe needle is here.\n"
    lines = doc.split("\n")
    assert len(doc) > 20_000
    added = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "Short.", "markdown": short},
        {"say": "Long.", "markdown": doc, "exclude_from_video": True},
    ])
    assert added["ok"], added
    short_id, long_id = added["accepted"]
    listed = (await call(client, "get_render", narration_id=nid))["steps"]
    assert [(s["position"], s["preview"], s["exclude_from_video"]) for s in listed] == [(1, "Short", False), (2, "Intro", True)], listed

    code = (await call(client, "start_render", session_id=sid, title="Reading code", root=str(fx["repo"])))["narration_id"]
    main = str(fx["repo"] / "app" / "main.py")
    pid = (await call(client, "add_steps", narration_id=code, steps=[{"say": "The code.", "file": main, "lines": "1-3", "starts": "def main", "ends": "return 0"}]))["accepted"][0]
    code_row = (await call(client, "get_render", narration_id=code))["steps"][0]
    assert code_row["position"] == 1 and code_row["preview"] is None and code_row["exclude_from_video"] is False, code_row

    full = await call(client, "get_step", narration_id=nid, step_id=short_id)
    assert full["ok"] and full["step"]["markdown"] == short and "total_lines" not in full, full
    default = await call(client, "get_step", narration_id=nid, step_id=long_id)
    assert default["ok"] and "step" not in default and default["total_lines"] == len(lines), default
    assert default["content"].startswith("1\t# Intro") and "outline" in default["note"] and "offset=" in default["note"], default
    outlined = await call(client, "get_step", narration_id=nid, step_id=long_id, outline=True)
    assert outlined["ok"] and f"5\t## Middle" in outlined["content"] and f"{lines.index('## End') + 1}\t## End" in outlined["content"], outlined
    found = await call(client, "get_step", narration_id=nid, step_id=long_id, search="the needle")
    assert found["ok"] and "The needle is here." in found["content"] and found["matching_lines"] == [lines.index("The needle is here.") + 1], found
    part = await call(client, "get_step", narration_id=nid, step_id=long_id, offset=300, limit=3)
    assert part["ok"] and part["content"].startswith("300\t") and part["total_lines"] == len(lines), part
    mixed = await call(client, "get_step", narration_id=nid, step_id=long_id, outline=True, search="x")
    assert mixed["ok"] is False and "only one" in mixed["error"], mixed
    on_code = await call(client, "get_step", narration_id=code, step_id=pid, outline=True)
    assert on_code["ok"] is False and "markdown card" in on_code["error"], on_code
    ok("get_render shows position, exclude_from_video and preview; get_step outline, search, offset and the long card default")


async def finding(client):
    """find: words in any order, title before content, snippets, typo fallback, filters and the empty query."""
    sid = (await call(client, "start_session", name="Zebra workspace", agent="Test"))["session_id"]
    titled = (await make_doc(client, sid, "Quokka overview", "Plain text."))["narration_id"]
    inside = await make_doc(client, sid, "Other notes", "# Notes\n\nThe overview of the quokka lives here.")
    result = await call(client, "find", query="OVERVIEW quokka")
    renders = result["sessions"][0]["renders"]
    assert [r["narration_id"] for r in renders] == [titled, inside["narration_id"]] and result["fuzzy"] is False, result
    assert renders[1]["matches"][0]["step_id"] == inside["steps"][0] and "quokka" in renders[1]["matches"][0]["snippet"], result
    typo = await call(client, "find", query="quoka")
    assert typo["fuzzy"] and typo["sessions"][0]["renders"][0]["narration_id"] == titled, typo
    assert (await call(client, "find", query="qqqqzzzz"))["total"] == 0
    newest = await call(client, "find", session_id=sid, limit=1)
    assert newest["total"] == 2 and newest["sessions"][0]["renders"][0]["narration_id"] == inside["narration_id"], newest
    assert (await call(client, "find", query="quokka", root="/nowhere"))["total"] == 0
    empty = (await call(client, "start_session", name="Narwhal idle", agent="Test"))["session_id"]
    lone = await call(client, "find", query="narwhal")
    assert lone["sessions"][0]["session_id"] == empty and lone["sessions"][0]["renders"] == [], lone
    ok("find: any word order, title first, snippets, typo fallback, filters, newest first, empty sessions")


def fetch_raw(path: str) -> tuple[dict, bytes]:
    with urllib.request.urlopen(BASE + path, timeout=60) as res:
        return {k.lower(): v for k, v in res.headers.items()}, res.read()


async def document_checks(client, sid, fx):
    """A whole render as markdown and PDF; a render without a root is read as one page, one with a root is played."""
    from playwright.async_api import async_playwright, expect

    repo = fx["repo"]
    (repo / "notes.py").write_text("a = 1\nb = 2\nc = 3\n")
    walk = (await call(client, "start_render", session_id=sid, title="Whole render", root=str(repo)))["narration_id"]
    added = await call(client, "add_steps", narration_id=walk, steps=[
        {"say": "Intro card.", "markdown": "Card text here."},
        {"say": "Two lines of code.", "file": str(repo / "notes.py"), "lines": "2-3", "starts": "b = 2", "ends": "c = 3"},
    ])
    assert added["ok"], added
    headers, body = fetch_raw(f"/api/narrations/{walk}/markdown")
    expected = "# Whole render\n\nCard text here.\n\n### notes.py:2-3\n\nTwo lines of code.\n\n```python\nb = 2\nc = 3\n```\n"
    assert body.decode() == expected, body.decode()
    assert headers["content-disposition"].startswith("attachment"), headers
    headers, pdf = fetch_raw(f"/api/narrations/{walk}/pdf?theme=light")
    assert headers["content-type"] == "application/pdf" and pdf.startswith(b"%PDF"), headers
    assert b"/Type /Page" in pdf or b"/Type/Page" in pdf, "the PDF has no page"
    ok("the whole render downloads as markdown in order, and as a PDF")

    plain = await make_doc(client, sid, "Plain document", "The document body.")
    doc_nid = plain["narration_id"]
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        await page.goto(BASE + f"/s/{sid}/n/{doc_nid}")
        await expect(page.get_by_role("button", name="Play view", exact=True)).to_have_attribute("aria-pressed", "true")
        await expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
        await page.get_by_role("button", name="Read view", exact=True).click()
        await expect(page.get_by_role("button", name="Read view", exact=True)).to_have_attribute("aria-pressed", "true")
        await expect(page.get_by_role("heading", name="Plain document", level=1)).to_be_visible()
        await expect(page.get_by_text("The document body.")).to_be_visible()
        await page.get_by_role("button", name="Play view", exact=True).click()
        await expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()
        ok("a document opens in Play mode, Read view shows it as one page, and Play view goes back")

        await page.goto(BASE + f"/s/{sid}/n/{walk}")
        await expect(page.get_by_role("button", name="Play view", exact=True)).to_have_attribute("aria-pressed", "true")
        ok("a render with a root opens in Play mode")
        await browser.close()


async def card_checks(client, sid):
    """Markdown cards in the player: Include in video, the long-card note, the card downloads, and the long-card dialog before an MP4."""
    from playwright.async_api import async_playwright, expect

    short = await make_doc(client, sid, "Short card render", "Just a line.")
    short_nid, short_id = short["narration_id"], short["steps"][0]
    long_text = "\n\n".join(f"Paragraph {n} says something that takes up a line of its own." for n in range(1, 121))
    started = await call(client, "start_render", session_id=sid, title="Long card render")
    nid = started["narration_id"]
    added = await call(client, "add_steps", narration_id=nid, steps=[
        {"say": "The long card.", "markdown": "# Long card\n\n" + long_text},
        {"say": "The short card.", "markdown": "# Short card\n\nTiny."},
    ])
    assert added["ok"], added
    long_id, short_card_id = added["accepted"]

    def excluded(narration, step_id):
        return next(s for s in get(f"/api/narrations/{narration}")["steps"] if s["id"] == step_id)["exclude_from_video"]

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1280, "height": 800})

        async def open_play(narration):
            await page.goto(BASE + f"/s/{sid}/n/{narration}")
            await page.get_by_role("button", name="Play view", exact=True).click()
            await expect(page.get_by_role("button", name="Play", exact=True)).to_be_visible()

        def card_menu():
            return page.locator(".narr-frame").get_by_role("button", name="Download menu")

        await open_play(short_nid)
        await card_menu().click()
        include = page.get_by_role("menuitemcheckbox", name="Include in video")
        await expect(include).to_have_attribute("aria-checked", "true")
        await include.click()
        await wait_until(lambda: excluded(short_nid, short_id) is True)
        await card_menu().click()
        await expect(page.get_by_role("menuitemcheckbox", name="Include in video")).to_have_attribute("aria-checked", "false")
        await page.get_by_role("menuitemcheckbox", name="Include in video").click()
        await wait_until(lambda: excluded(short_nid, short_id) is False)
        ok("the card's Include in video choice is saved both ways")

        await card_menu().click()
        async with page.expect_download() as download:
            await page.get_by_role("menuitem", name="Download PDF").click()
        assert (await download.value).suggested_filename.endswith(".pdf")
        await card_menu().click()
        async with page.expect_download() as download:
            await page.get_by_role("menuitem", name="Download markdown").click()
        assert (await download.value).suggested_filename.endswith(".md")
        ok("the card downloads as a PDF and as markdown")

        # no long card: the export starts straight away, with no dialog
        await page.goto(BASE + f"/s/{sid}/n/{short_nid}")
        await page.locator("header").get_by_role("button", name="Download menu").click()
        await page.get_by_role("menuitem", name="Download MP4").click()
        await wait_until(lambda: get(f"/api/narrations/{short_nid}/video")["state"] == "done", timeout=300)
        await expect(page.get_by_role("dialog")).to_have_count(0)
        ok("a render with no long card makes its video without asking")

        # one long card (about 9 screens) and one short card
        await open_play(nid)
        await card_menu().click()
        await expect(page.get_by_text(re.compile(r"This card is about \d+ screens"))).to_be_visible(timeout=120_000)
        await page.keyboard.press("Escape")
        ok("a long card's menu says how many screens it takes and how long it adds")

        await page.goto(BASE + f"/s/{sid}/n/{nid}")
        await page.locator("header").get_by_role("button", name="Download menu").click()
        await page.get_by_role("menuitem", name="Download MP4").click()
        dialog = page.get_by_role("dialog")
        await expect(dialog.get_by_text("Long cards in this video")).to_be_visible()
        boxes = dialog.get_by_role("checkbox")
        await expect(boxes).to_have_count(1)
        await expect(boxes).not_to_be_checked()
        await expect(dialog).to_contain_text("Long card")
        await expect(dialog).not_to_contain_text("Short card")
        await expect(dialog).to_contain_text(re.compile(r"about \d+ s"))
        await dialog.get_by_role("button", name="Cancel").click()
        await expect(dialog).to_have_count(0)
        assert excluded(nid, long_id) is False
        ok("the long-card dialog lists only the long card, unticked; Cancel changes nothing")

        await page.locator("header").get_by_role("button", name="Download menu").click()
        await page.get_by_role("menuitem", name="Download MP4").click()
        await expect(dialog).to_be_visible()
        await dialog.get_by_role("button", name="Make video").click()
        await wait_until(lambda: excluded(nid, long_id) is True)
        assert excluded(nid, short_card_id) is False
        await wait_until(lambda: get(f"/api/narrations/{nid}/video")["state"] in ("done", "error"), timeout=300)
        ok("Make video with the card unticked leaves it out of the video")
        await browser.close()


async def run_all(db_path: str, fx: dict, fake: FakeVoice):
    global fx_sid
    seed_legacy_render(db_path)
    proc = start_server(db_path, str(fx["allowed"]), fake.url)
    try:
        old_links(db_path)
        async with Client(BASE + "/mcp") as client:
            sid = await call(client, "start_session", name="Narration tests", agent="Test")
            sid = sid["session_id"]
            fx["sid"] = sid
            fx["db"] = db_path
            fx_sid = [sid]
            await validation(client, sid, fx)
            await editing_steps(client, sid, fx)
            await diagram_checks(client, sid, fx)
            await reading_checks(client, sid, fx)
            await finding(client)
            await document_checks(client, sid, fx)
            await robustness(client, sid, fx)
            await removing(client, sid, fx)
            nid = await feature_and_snapshot(client, sid, fx)
            await finish_rules(client, nid, fx)
            cid = await versions(client, sid, fx)
            await bad_revisions(client, sid, fx)
            await audio_and_links(client, nid, cid)
            await spoken_and_state(nid, fake)
            await many_steps(client, sid, fx)
            walk, live = await ui_setup(client, sid, fx)
            await wait_until(lambda: all(s["audio"] == "ready" for s in get(f"/api/narrations/{walk}")["steps"]))
            await video_export(client, walk)
            await ui_checks(sid, walk, cid, live, client, str(fx["repo"]))
            await card_checks(client, sid)
    finally:
        stop_server(proc)
    # a second server with the voice server down
    down = start_server(db_path + ".down", str(fx["allowed"]), f"http://127.0.0.1:{free_port()}/tts")
    try:
        async with Client(BASE + "/mcp") as client:
            sid = (await call(client, "start_session", name="Offline", agent="Test"))["session_id"]
            fx["sid"] = sid
            fx["db"] = db_path
            down_nid = await tts_down(client, sid, fx)
            await ui_voice_down(sid, down_nid)
    finally:
        stop_server(down)


fx_sid: list = []


if __name__ == "__main__":
    fake = FakeVoice()
    with tempfile.TemporaryDirectory() as tmp:
        fixture = make_fixture(Path(tmp))
        old_database_upgrade(tmp); voice_order(); caption_timing(); video_timing(); network_access()
        asyncio.run(run_all(f"{tmp}/narration.db", fixture, fake))
    fake.close()
    print("ALL PASSED")
