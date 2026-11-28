"""Agent Renderer: one local process serving MCP, the dashboard and live updates."""
import asyncio
import json
import os
import re
import subprocess
import traceback
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from pydantic import BaseModel, Field
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse

import editing
import video
import tts
import narration as narration_module
from db import DB
from validator import ValidationUnavailable, Validator

HOST = "127.0.0.1"
PORT = int(os.environ.get("AGENT_RENDERER_PORT", "8790"))
BASE_URL = f"http://{HOST}:{PORT}"
DIST = Path(__file__).parent / "web" / "dist"
ALLOWED_HOSTS = [f"{HOST}:{PORT}", f"localhost:{PORT}", f"100.97.175.46:{PORT}"]
ALLOWED_ORIGINS = [f"http://{h}" for h in ALLOWED_HOSTS]
MAX_MARKDOWN_BYTES = 200 * 1024
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self' data:; media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

db = DB(Path(os.environ.get("AGENT_RENDERER_DB", Path.home() / ".agent-renderer" / "history.db")))
validator = Validator(BASE_URL)
narrator = narration_module.Narrator(db, lambda event: publish(event), BASE_URL, db.path.parent / "audio")
viewers: set[asyncio.Queue] = set()
# ponytail: one lock for all updates (one process); use per-render locks if updates ever queue up
update_lock = asyncio.Lock()
video_lock = asyncio.Lock()  # one video at a time: each runs its own browser and encoder
video_jobs: dict[str, dict] = {}  # narration id -> {state, progress, theme, error, task}
# Keep each under 2048 characters: Claude Code is understood to truncate longer text.
# Instructions say WHEN and WHAT FORMAT; the render description is the syntax reference.
INSTRUCTIONS = """Agent Renderer shows your work in the user's browser, in two forms:
- DOCUMENT (render): something to READ: plans, reports, reviews, comparisons, docs, architecture.
- NARRATION (start_narration, then add_steps): a voiced walk-through of REAL CODE that
  plays like a video. Use it when the user asks you to narrate, walk through or explain code: a feature,
  a commit, a branch, or changes (including yours).
A narration never closes: to add to or expand one, even much later, use add_steps on it.
Use one or the other for the same content, not both. If the user asks to render or narrate, do it.
Otherwise render explanations, plans, reports and the like longer than about 10 lines or with structure.
Keep short answers, confirmations, progress notes and questions the user must answer in the terminal.

ONE SESSION PER CONVERSATION: call start_session only once and reuse its session_id for every render
and narration. A new task or topic is NOT a new session; start another only if the user explicitly asks.

AFTER RENDERING OR NARRATING, reply in the terminal in 1-2 lines with the link; do not repeat the
content. If the tools are unavailable, answer in the terminal.

CHANGING A DOCUMENT (the user may give its r_ id): get_render to read only the part you need, then
update_render. Do not resend it with render.

DOCUMENTS: answer first, short sections and paragraphs, only what helps. Use the simplest form that
fits: list for points or steps; table to compare; Mermaid for flows and relations; chart only for real
numbers where trend or size matters (never invent them; label sample data); callout for a key risk, at
most 2-3; fenced code with only the relevant lines. Most need NO diagram. Never show the same
information twice.

Never send secrets, tokens or personal data: everything is saved and local processes can read it."""

mcp = FastMCP("agent-renderer", instructions=INSTRUCTIONS)


def publish(event: dict) -> None:
    for queue in viewers:
        queue.put_nowait(event)


@mcp.tool
def start_session(
    name: Annotated[str, Field(min_length=1, max_length=120, description="Short sidebar label for the whole conversation, e.g. the project name")],
    agent: Annotated[str | None, Field(max_length=60, description="Your agent name, e.g. Claude")] = None,
) -> dict:
    """Start a renderer session. Call ONLY ONCE per conversation, before the first render or narration.
    If you already have a session_id from earlier in this conversation, do not call this: reuse it, even
    for a new task or topic. Start another only if the user explicitly asks for a new session.
    Returns session_id and the dashboard url."""
    sid = db.create_session(name, agent)
    publish({"type": "session", "session_id": sid})
    return {"session_id": sid, "url": f"{BASE_URL}/s/{sid}"}


RENDER_DESCRIPTION = """Show a markdown document to the user in the Agent Renderer web page. Each call is a new complete
document; to change an existing one use update_render. To walk through real code by voice, use start_narration instead. The title is the page heading: do not repeat it with `#`.

MARKDOWN: ## starts a section (### subsection), bold, italic, ~~strike~~, `inline code`, links,
lists, task lists (- [x] / - [ ]), tables, quotes, --- rule, fenced code with a language tag
(python, ts, bash, json, sql, diff...). Single line breaks are kept.
NOT supported: raw HTML, images, LaTeX math, footnotes.

CALLOUT: NOTE or TIP (grey); IMPORTANT, WARNING or CAUTION (red).
> [!WARNING]
> This deletes data.

DIAGRAM: ```mermaid: flowchart, sequenceDiagram, stateDiagram-v2, erDiagram, classDiagram, gantt,
mindmap, pie. Keep to about 12 nodes; use flowchart TD beyond 4 steps in a row. Quote labels with
punctuation: A["save()"]. No %%{...}%% directives, frontmatter, style or classDef colors.
```mermaid
flowchart TD
  A[Request] --> B{"Valid?"}
  B -->|yes| C["save()"]
```

CHART: ```vega-lite: strict JSON. Inline data.values only. No url, href, image mark, config or
colors. Encoding fields must exist in the data. Name axes with "title"; "sort": null keeps data
order; at most 5 color series. Group bars with "xOffset". Line points and dashes are automatic.
```vega-lite
{"data":{"values":[{"step":"build","sec":42},{"step":"test","sec":90}]},
 "mark":"bar",
 "encoding":{"x":{"field":"step","type":"nominal","sort":null},
  "y":{"field":"sec","type":"quantitative","title":"Seconds"}}}
```

LIMITS: 200 KB, 30 diagrams and charts. One bad block rejects the whole render and saves nothing:
fix the blocks listed in errors (block number, line, message) and resend the whole document. After
3 failures, answer in the terminal."""


def failure(message: str) -> dict:
    return {"ok": False, "errors": [{"block": 0, "type": "document", "line": 1, "message": message}]}


@mcp.tool(description=RENDER_DESCRIPTION)
async def render(
    session_id: Annotated[str, Field(description="This conversation's session_id from start_session; reuse it")],
    title: Annotated[str, Field(min_length=1, max_length=200, description="Short, specific page heading")],
    markdown: Annotated[str, Field(min_length=1, description="The complete document body")],
    subtitle: Annotated[str | None, Field(max_length=400, description="Optional one-sentence summary")] = None,
    section: Annotated[str | None, Field(max_length=80, description="Optional small label above the title, e.g. PLAN or REVIEW")] = None,
) -> dict:
    if not db.has_session(session_id):
        return failure("Unknown session_id. Call start_session first.")
    if len(markdown.encode()) > MAX_MARKDOWN_BYTES:
        return failure("Markdown is larger than 200 KB.")
    try:
        errors = await validator.validate(markdown)
    except ValidationUnavailable as e:
        return failure(f"{e} Nothing was saved.")
    if errors:
        return {"ok": False, "errors": errors}
    saved = db.add_render(session_id, title, subtitle, section, markdown)
    publish({"type": "render", **saved})
    return {
        "ok": True,
        "render_id": saved["id"],
        "number": saved["number"],
        "url": f"{BASE_URL}/s/{session_id}/r/{saved['id']}",
        "viewers": len(viewers),
    }


@mcp.tool
def get_render(
    render_id: Annotated[str, Field(description="r_ id, from render or copied from the dashboard")],
    offset: Annotated[int | None, Field(ge=1, description="First line to read")] = None,
    limit: Annotated[int | None, Field(ge=1, le=1000, description="Number of lines to read")] = None,
    search: Annotated[str | None, Field(min_length=1, max_length=500, description="Plain text to find")] = None,
    outline: Annotated[bool, Field(description="List headings, diagrams and charts with line numbers")] = False,
) -> dict:
    """Read a saved render, or just part of it. With only render_id, returns the first 200 lines.
    For long documents use ONE of: outline=true (find the part), search (matching lines with context),
    or offset/limit (a line range). Lines come as 'number<TAB>text'; the number and tab are not part of
    the document, so leave them out of update_render's old_text."""
    row = db.render(render_id)
    if not row:
        return failure("Unknown render_id.")
    if (outline) + (search is not None) + (offset is not None or limit is not None) > 1:
        return failure("Use only one of outline, search, or offset/limit.")
    try:
        if outline:
            part = editing.outline(row["markdown"])
        elif search is not None:
            part = editing.search_lines(row["markdown"], search)
        else:
            part = editing.read_lines(row["markdown"], offset or 1, limit or editing.DEFAULT_LIMIT)
    except editing.EditError as e:
        return failure(str(e))
    details = {key: row[key] for key in ("session_id", "number", "version", "title", "subtitle", "section")}
    return {"ok": True, "render_id": render_id, **details, "total_lines": row["markdown"].count("\n") + 1, **part}


class Edit(BaseModel):
    old_text: str = Field(min_length=1, description="Exact text to replace, without line numbers")
    new_text: str = Field(description="Replacement text. Empty deletes old_text")
    replace_all: bool = Field(False, description="Replace every match instead of requiring exactly one")


@mcp.tool
async def update_render(
    render_id: Annotated[str, Field(description="r_ id of the render to change")],
    edits: Annotated[list[Edit] | None, Field(max_length=50, description="Text replacements, applied in order")] = None,
    title: Annotated[str | None, Field(min_length=1, max_length=200, description="New title")] = None,
    subtitle: Annotated[str | None, Field(max_length=400, description="New subtitle; empty removes it")] = None,
    section: Annotated[str | None, Field(max_length=80, description="New section label; empty removes it")] = None,
) -> dict:
    """Change an existing render without resending it. Works like a code editor's replace: each old_text
    must match the markdown exactly once (or set replace_all). To add content, put nearby text in
    old_text and repeat it in new_text with the addition. To delete, use an empty new_text.
    All or nothing: if any edit fails or the result has a bad diagram or chart, nothing is saved.
    The render keeps its id and link; the user can still view earlier versions. Markdown rules are
    the same as for render. Returns the new version and the changed lines."""
    async with update_lock:  # edits always apply to the latest content, one update at a time
        row = db.render(render_id)
        if not row:
            return failure("Unknown render_id.")
        try:
            markdown = editing.apply_edits(row["markdown"], edits or [])
        except editing.EditError as e:
            return failure(f"{e} Nothing was saved.")
        new = {
            "title": row["title"] if title is None else title,
            "subtitle": row["subtitle"] if subtitle is None else subtitle or None,
            "section": row["section"] if section is None else section or None,
            "markdown": markdown,
        }
        if all(new[key] == row[key] for key in new):
            return failure("Nothing to change.")
        if not markdown.strip():
            return failure("The document would be empty. Nothing was saved.")
        if len(markdown.encode()) > MAX_MARKDOWN_BYTES:
            return failure("Markdown is larger than 200 KB. Nothing was saved.")
        if markdown != row["markdown"]:
            try:
                errors = await validator.validate(markdown)
            except ValidationUnavailable as e:
                return failure(f"{e} Nothing was saved.")
            if errors:  # block and line numbers refer to the edited document
                return {"ok": False, "errors": errors}
        saved = db.update_render(render_id, row["version"], **new)
    publish({"type": "update", "id": render_id, "session_id": saved["session_id"], "version": saved["version"]})
    return {
        "ok": True,
        "render_id": render_id,
        "version": saved["version"],
        "url": f"{BASE_URL}/s/{saved['session_id']}/r/{render_id}",
        "viewers": len(viewers),
        "total_lines": markdown.count("\n") + 1,
        "changed": editing.changed_lines(row["markdown"], markdown),
    }


START_NARRATION_DESCRIPTION = """Start a voiced walk-through of real code, played in the browser. It joins this conversation's one
session (reuse your session_id). You send only paths, line ranges and spoken explanations; the server
reads the code. Never send code.

BEFORE CALLING: read the code (and for changes, the diff) with line numbers, so every range is real.
Plan the story in the order the program runs, not file order.

root: absolute project folder, inside a folder the server allows.
base = git version to compare FROM, ref = version to SHOW. With base, the page shows before and after.
- feature or existing code: neither (files on disk now)
- one commit: base=<sha>^, ref=<sha>
- several commits as one story: base=<first>^, ref=<last>. If asked for each commit, one narration each.
- uncommitted changes: base=HEAD, no ref (includes ALL uncommitted edits, also ones that are not yours;
  say so if that matters)
- changes you made and committed: base=<commit before your work>, ref=<your last commit>
- branch: base=<merge-base with main>, ref=<branch>

THEN: BEFORE the first add_steps, write the url to the user so they can watch while you work. Then
send points in calls of at most 5, as you write them. A narration stays open: no finishing step. One narration per explanation, however long."""

ADD_STEPS_DESCRIPTION = """Add points to the END of a narration, in playing order. AT MOST 5 PER CALL (more saves nothing); a
narration can have any number. Each call shows on the page at once: write a few, send them.
NEVER CLOSES: add more at any time. If later asked to add or explain more, use the SAME narration
(its n_ id; the user can copy it from the page), not a new one. First get_narration to see it. New points go last, so open them with a markdown card saying what you now cover.

Fields: say (max 600 characters; required unless a code step has parts). For code all of: file (ABSOLUTE path), lines ("52" or
"40-78", any length), starts and ends (text copied exactly from the FIRST and the LAST line of the
range; both are checked). Optional: side "old" for removed code, with old line numbers (needs base);
chapter (max 80, only on the point that begins it). Without file it is a markdown card: markdown
(required, max 20000 characters) is shown on screen with the same syntax as render (tables, lists,
code, callouts, mermaid, vega-lite); say is only spoken, so keep it plain.

PARTS (code step only, INSTEAD of say). Use them whenever a block needs more than two sentences or is
longer than about 15 lines: the whole block stays marked and the highlight moves to the lines being
spoken. parts is 1 to 10 of {say (max 300), lines, starts, ends}. Each part's lines must be INSIDE the
step's lines; starts and ends are copied from that part's first and last line (ends may be left out for
a single line). List parts in speaking order; they may skip lines or go back. All parts are voiced as one
clip. Each part's say is one or two full sentences. One wrong part rejects the whole point.
{"file": "/abs/app.py", "lines": "10-24", "starts": "def save", "ends": "return row", "parts": [
  {"say": "First it checks the input.", "lines": "11-14", "starts": "if not data", "ends": "raise"},
  {"say": "Then it saves the row.", "lines": "20-24", "starts": "row =", "ends": "return row"}]}

GOOD NARRATIONS
- First a markdown card: what this is and covers. Last: the takeaway. One idea per point.
- THE RANGE IS WHAT GETS HIGHLIGHTED: ALL the code say talks about. For a function, route or class:
  first decorator to last body line, never only the signature; same for an if, loop or query. A route from decorator on line 64 to final return on 71 is "64-71", NOT "64-65" or
  "64-70". Read to the end of the block before choosing ends.
- say is read aloud by text-to-speech: 1-3 short plain sentences on what and WHY, easy to speak. Never
  copy identifiers: no EXTERNAL_API_KEY, get_caller, camelCase, file paths, routes like /api/me or
  symbols. Say what they are in words: "the external A P I key setting", "the caller lookup".
- For changes: before, now, why; point out risks. Say what you skip. Claim only what you checked.

ERRORS: points are checked in order; the first bad one stops the call. Earlier ones ARE saved. Fix it
and resend EVERY point in not_saved, in order, to the SAME narration. Never drop one, resend saved
ones or start a new narration. If unsure what is saved, use get_narration. No editing yet.
Blocked: .git, secrets, keys, binaries, files over 1 MB, outside root."""

GET_NARRATION_DESCRIPTION = """Read a narration: title, url and every point (say, parts, file, lines, starts, side, chapter, voice status),
without file contents. Use it before adding to an existing narration, and after an error or an
interruption, to see what is already saved. Voice "pending" is normal; "failed" means the voice server
had a problem (the text still plays): tell the user, do not remake the narration."""


@mcp.tool(description=START_NARRATION_DESCRIPTION)
async def start_narration(
    session_id: Annotated[str, Field(description="This conversation's session_id from start_session; reuse it")],
    title: Annotated[str, Field(min_length=1, max_length=200, description="Short title of the walk-through")],
    root: Annotated[str, Field(description="Absolute folder of the code, e.g. /home/me/project")],
    base: Annotated[str | None, Field(max_length=300, description="Older git revision to compare from")] = None,
    ref: Annotated[str | None, Field(max_length=300, description="Git revision to show; omit for files on disk")] = None,
) -> dict:
    result = await narrator.start(session_id, title, root, base, ref)
    return {**result, "viewers": len(viewers)} if result["ok"] else result


@mcp.tool(description=ADD_STEPS_DESCRIPTION)
async def add_steps(
    narration_id: Annotated[str, Field(description="n_ id from start_narration")],
    steps: Annotated[list[dict], Field(
        description="1 to 5 points, in playing order",
        # no maxItems here: the server must be the one to refuse, so its reply can say what to do
        json_schema_extra={"items": narration_module.step_schema()},
    )],
) -> dict:
    return await narrator.add_steps(narration_id, steps)


@mcp.tool(description=GET_NARRATION_DESCRIPTION)
async def get_narration(narration_id: Annotated[str, Field(description="n_ id from start_narration")]) -> dict:
    result = narrator.get(narration_id)
    return result if result else {"ok": False, "error": f"Unknown narration_id {narration_id!r}."}


def asked_version(request: Request) -> int | None:
    """?version=N, or None for the latest. Anything that is not a version number matches nothing."""
    raw = request.query_params.get("version")
    return None if raw is None else int(raw) if raw.isdecimal() and len(raw) < 10 else 0


def page(name: str):
    file = DIST / name
    if not file.is_file():
        return PlainTextResponse("Frontend not built. Run: npm --prefix web run build", 503)
    return FileResponse(file, headers={"Cache-Control": "no-cache"})


@mcp.custom_route("/", methods=["GET"])
async def index(request: Request):
    return page("index.html")


@mcp.custom_route("/s/{path:path}", methods=["GET"])
async def deep_link(request: Request):
    return page("index.html")


@mcp.custom_route("/validate", methods=["GET"])
async def validate_page(request: Request):
    return page("validate.html")


@mcp.custom_route("/print", methods=["GET"])
async def print_page(request: Request):
    return page("print.html")


@mcp.custom_route("/video", methods=["GET"])
async def video_page(request: Request):
    return page("video.html")


@mcp.custom_route("/assets/{name}", methods=["GET"])
async def asset(request: Request):
    file = DIST / "assets" / request.path_params["name"]
    if file.parent != DIST / "assets" or not file.is_file():
        return PlainTextResponse("Not found", 404)
    return FileResponse(file, headers={"Cache-Control": "public, max-age=31536000, immutable"})


@mcp.custom_route("/api/sessions", methods=["GET"])
async def api_sessions(request: Request):
    return JSONResponse(db.sessions())


@mcp.custom_route("/api/sessions/{sid}/renders", methods=["GET"])
async def api_session_renders(request: Request):
    sid = request.path_params["sid"]
    if not db.has_session(sid):
        return JSONResponse({"error": "Unknown session"}, 404)
    return JSONResponse(db.session_renders(sid))


@mcp.custom_route("/api/renders", methods=["GET"])
async def api_renders(request: Request):
    return JSONResponse(db.all_renders())


@mcp.custom_route("/api/renders/{rid}", methods=["GET"])
async def api_render(request: Request):
    row = db.render(request.path_params["rid"], asked_version(request))
    return JSONResponse(row) if row else JSONResponse({"error": "Unknown render"}, 404)


@mcp.custom_route("/api/renders/{rid}/pdf", methods=["GET"])
async def api_render_pdf(request: Request):
    row = db.render(request.path_params["rid"], asked_version(request))
    if not row:
        return JSONResponse({"error": "Unknown render"}, 404)
    try:
        mode = "light" if request.query_params.get("theme") == "light" else "dark"
        pdf = await validator.pdf(row["id"], row["version"], mode)
    except ValidationUnavailable as e:
        return JSONResponse({"error": str(e)}, 503)
    return Response(pdf, media_type="application/pdf", headers=attachment(row, "pdf"))


@mcp.custom_route("/api/renders/{rid}/markdown", methods=["GET"])
async def api_render_markdown(request: Request):
    row = db.render(request.path_params["rid"], asked_version(request))
    if not row:
        return JSONResponse({"error": "Unknown render"}, 404)
    return Response(row["markdown"], media_type="text/markdown; charset=utf-8", headers=attachment(row, "md"))


def attachment(row: dict, ext: str) -> dict:
    slug = re.sub(r"[^a-z0-9]+", "-", row["title"].lower()).strip("-")[:60] or "render"
    if row["version"] != row["latest_version"]:
        slug += f"-v{row['version']}"
    return {"Content-Disposition": f'attachment; filename="{row["number"]:03d}-{slug}.{ext}"'}


@mcp.custom_route("/api/narrations", methods=["GET"])
async def api_narrations(request: Request):
    return JSONResponse(narrator.summaries())


@mcp.custom_route("/api/narrations/{nid}", methods=["GET"])
async def api_narration(request: Request):
    since = request.query_params.get("since", "")
    row = narrator.detail(request.path_params["nid"], int(since) if since.isdecimal() and len(since) < 12 else -1)
    return JSONResponse(row) if row else JSONResponse({"error": "Unknown narration"}, 404)


@mcp.custom_route("/api/narrations/{nid}/files/{fid:int}", methods=["GET"])
async def api_narration_file(request: Request):
    row = narrator.file_detail(request.path_params["nid"], request.path_params["fid"])
    return JSONResponse(row) if row else JSONResponse({"error": "Unknown file"}, 404)


@mcp.custom_route("/api/narrations/{nid}/focus", methods=["POST"])
async def api_narration_focus(request: Request):
    """The player says which point is on screen, so its voice is made first."""
    position = request.query_params.get("position", "")
    if position.isdecimal() and len(position) < 12:
        narrator.focus(request.path_params["nid"], int(position))
    return Response(status_code=204)


@mcp.custom_route("/api/narrations/{nid}/steps/{step}/audio", methods=["GET"])
async def api_narration_audio(request: Request):
    path = narrator.audio_path(request.path_params["nid"], request.path_params["step"])
    if path is None:
        return JSONResponse({"error": "Audio not ready"}, 404)
    return FileResponse(path, media_type="audio/wav", headers={"Cache-Control": "no-cache"})


@mcp.custom_route("/api/narrations/{nid}/steps/{step}/pauses", methods=["GET"])
async def api_narration_pauses(request: Request):
    path = narrator.audio_path(request.path_params["nid"], request.path_params["step"])
    if path is None:
        return JSONResponse({"error": "Audio not ready"}, 404)
    try:
        return JSONResponse(await asyncio.to_thread(tts.pauses, path))
    except (OSError, subprocess.SubprocessError):
        return JSONResponse([])  # the captions are then timed by word length alone


def video_file(nid: str, theme: str) -> Path:
    return db.path.parent / "videos" / f"{nid}-{theme}.mp4"


def video_status(nid: str) -> dict:
    job = video_jobs.get(nid)
    if not job:
        return {"state": "none"}
    return {key: job[key] for key in ("state", "progress", "theme", "error")}


async def make_video(nid: str, job: dict) -> None:
    try:
        async with video_lock:
            job["state"] = "running"

            def progress(value: float):
                job["progress"] = round(value, 3)

            await video.export(BASE_URL, nid, job["theme"], lambda step: narrator.audio_path(nid, step),
                               video_file(nid, job["theme"]), progress)
        job["state"] = "done"
    except Exception as error:  # the page is told; a failed export must never take the server down
        traceback.print_exc()
        job.update(state="error", error=str(error)[:300])


@mcp.custom_route("/api/narrations/{nid}/video", methods=["GET", "POST"])
async def api_narration_video(request: Request):
    """POST starts an export; GET tells how far it is."""
    nid = request.path_params["nid"]
    if not db.narration(nid):
        return JSONResponse({"error": "Unknown narration"}, 404)
    if request.method == "GET" or video_status(nid)["state"] in ("waiting", "running"):
        return JSONResponse(video_status(nid))
    narrator.requeue(nid)  # a failed or forgotten voice clip gets another try
    voices = [step["audio"] for step in db.narration_steps(nid)]
    if not voices:
        return JSONResponse({"error": "This narration has no points yet."}, 409)
    if "failed" in voices:
        return JSONResponse({"error": f"The voice failed for {voices.count('failed')} points. "
                                      "Check the voice server, then try again."}, 409)
    if "pending" in voices:
        return JSONResponse({"error": f"The voice is still being made for {voices.count('pending')} points. "
                                      "Try again shortly."}, 409)
    theme = "light" if request.query_params.get("theme") == "light" else "dark"
    job = video_jobs[nid] = {"state": "waiting", "progress": 0.0, "theme": theme, "error": None}
    job["task"] = asyncio.create_task(make_video(nid, job))  # kept, so it is not garbage collected
    return JSONResponse(video_status(nid), 202)


@mcp.custom_route("/api/narrations/{nid}/video/file", methods=["GET"])
async def api_narration_video_file(request: Request):
    nid = request.path_params["nid"]
    job = video_jobs.get(nid)
    narration = db.narration(nid)
    if not narration or not job or job["state"] != "done" or not video_file(nid, job["theme"]).is_file():
        return JSONResponse({"error": "No video is ready"}, 404)
    name = {**narration, "version": 1, "latest_version": 1}
    return FileResponse(video_file(nid, job["theme"]), media_type="video/mp4", headers=attachment(name, "mp4"))


@mcp.custom_route("/events", methods=["GET"])
async def events(request: Request):
    async def stream():
        queue: asyncio.Queue = asyncio.Queue()
        viewers.add(queue)
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), 15)
                    yield f"data: {json.dumps(event)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            viewers.discard(queue)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


class LocalOnly:
    """Host/Origin check and security headers for EVERY route, not only /mcp."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        origin = headers.get("origin")
        if headers.get("host") not in ALLOWED_HOSTS or (origin is not None and origin not in ALLOWED_ORIGINS):
            return await PlainTextResponse("Forbidden", 403)(scope, receive, send)

        async def send_secured(message):
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message.get("headers", []),
                    (b"content-security-policy", CSP.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                ]
            await send(message)

        await self.app(scope, receive, send_secured)


if __name__ == "__main__":
    print(f"Agent Renderer: {BASE_URL}   MCP: {BASE_URL}/mcp")
    mcp.run(
        transport="http",
        host="0.0.0.0",
        port=PORT,
        middleware=[Middleware(LocalOnly)],
        host_origin_protection=True,
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=ALLOWED_ORIGINS,
        uvicorn_config={"timeout_graceful_shutdown": 2},  # open SSE streams must not block exit
    )
