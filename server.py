"""Agent Renderer: one local process serving MCP, the dashboard and live updates."""
import asyncio
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time
import traceback
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastmcp import FastMCP
from pydantic import BaseModel, Field
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse

import editing
import video
import tts
import narration as narration_module
from db import DB
from validator import ValidationUnavailable, Validator

HOST = "127.0.0.1"
PORT = int(os.environ.get("AGENT_RENDERER_PORT", "8790"))
BASE_URL = f"http://{HOST}:{PORT}"
PUBLIC_HOST = os.environ.get("AGENT_RENDERER_PUBLIC_HOST", "renderer-mcp.gj01.online")  # Cloudflare tunnel domain
DIST = Path(__file__).parent / "web" / "dist"
SHARED_ADDRESSES = ipaddress.ip_network("100.64.0.0/10")  # Tailscale's range, which Python does not call private
MAX_MARKDOWN_BYTES = 200 * 1024
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self' data:; media-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

db = DB(Path(os.environ.get("AGENT_RENDERER_DB", Path.home() / ".agent-renderer" / "history.db")))
validator = Validator(BASE_URL)


async def check_markdown(markdown: str) -> list[dict]:
    """The narration's markdown check: the same browser check the render tool used."""
    try:
        return await validator.validate(markdown)
    except ValidationUnavailable as error:
        raise narration_module.CheckUnavailable(str(error)) from None


narrator = narration_module.Narrator(db, lambda event: publish(event), BASE_URL, db.path.parent / "audio", check_markdown)
viewers: set[asyncio.Queue] = set()
video_lock = asyncio.Lock()  # one video at a time: each runs its own browser and encoder
video_jobs: dict[str, dict] = {}  # narration id -> {state, progress, theme, error, task}
# Keep each under 2048 characters: Claude Code is understood to truncate longer text.
# Instructions say WHEN and WHAT FORMAT; the render description is the syntax reference.
INSTRUCTIONS = """Agent Renderer shows work in the user's browser. A RENDER is an ordered list of points.
Each point is a markdown card or a code point (voiced walk-through of real code).
- DOCUMENT: start_render with a title only, then add_steps with markdown cards. For something to READ:
  plans, reports, reviews, comparisons, docs, architecture.
- CODE WALK-THROUGH: start_render with root (and base/ref for changes), then add_steps with code points,
  played like a video. Use it when asked to narrate, walk through or explain code.
A render never closes: add more later with add_steps on the same n_ id. get_render lists its points and their
st_ ids; get_step reads one point; update_step changes only the fields you give; remove_steps takes out a point
added by mistake.
EXPLAINING CODE: whenever the user asks to explain code (a function, file or change), use a CODE WALK-THROUGH,
even if it is long. Use a markdown document for code only if the user explicitly asks for markdown.
Use one form for the same content, not both. If the user asks to render or narrate, do it. Otherwise render
plans and reports longer than about 10 lines or with structure.
Keep short answers and questions in the terminal.

ONE SESSION PER CONVERSATION: call start_session once and reuse its session_id.
A new task is not a new session.

AFTER RENDERING, reply in 1-2 terminal lines with the link only. If the tools are unavailable, answer in the terminal.

CHANGING A POINT: get_render, get_step, then update_step with only the fields that change.
Markdown edits: each old_text must match exactly once.

DOCUMENTS: answer first, short sections, only what helps. Use the simplest form that fits: list
for points or steps; table to compare; Mermaid for flows and relations; chart only for real numbers where trend
or size matters (never invent them; label sample data); callout for a key risk; fenced code with
only the relevant lines. Never show the same information twice.

Never send secrets or personal data: everything is saved and local processes can read it."""

mcp = FastMCP("agent-renderer", instructions=INSTRUCTIONS)


def publish(event: dict) -> None:
    for queue in viewers:
        queue.put_nowait(event)


@mcp.tool
def start_session(
    name: Annotated[str, Field(min_length=1, max_length=120, description="Short sidebar label for the whole conversation, e.g. the project name")],
    agent: Annotated[str | None, Field(max_length=60, description="Your agent name, e.g. Claude")] = None,
) -> dict:
    """Start a renderer session. Call ONLY ONCE per conversation, before the first render.
    If you already have a session_id from earlier in this conversation, do not call this: reuse it, even
    for a new task or topic. Start another only if the user explicitly asks for a new session.
    Returns session_id and the dashboard url."""
    sid = db.create_session(name, agent)
    publish({"type": "session", "session_id": sid})
    return {"session_id": sid, "url": f"{BASE_URL}/s/{sid}"}


class Edit(BaseModel):
    old_text: str = Field(min_length=1, description="Exact text to replace, without line numbers")
    new_text: str = Field(description="Replacement text. Empty deletes old_text")
    replace_all: bool = Field(False, description="Replace every match instead of requiring exactly one")


START_RENDER_DESCRIPTION = """Start a render: a list of points shown in the browser, filled with add_steps. DOCUMENT: give only title, then add markdown cards. VOICED WALK-THROUGH OF REAL CODE: also give root, then add code points. You send only paths, line ranges and spoken explanations; the server reads the code. Never send code. It joins this conversation's one session (reuse your session_id).

BEFORE CALLING: read the code (and for changes, the diff) with line numbers, so every range is real.
Plan the story in the order the program runs, not file order.

root: absolute project folder, anywhere on this computer.
base = git version to compare FROM, ref = version to SHOW. With base, the page shows before and after.
- feature or existing code: neither (files on disk now)
- one commit: base=<sha>^, ref=<sha>
- several commits as one story: base=<first>^, ref=<last>. If asked for each commit, one render each.
- uncommitted changes: base=HEAD, no ref (includes ALL uncommitted edits, also ones that are not yours;
  say so if that matters)
- changes you made and committed: base=<commit before your work>, ref=<your last commit>
- branch: base=<merge-base with main>, ref=<branch>

THEN: BEFORE the first add_steps, write the url to the user so they can watch while you work. Then
send points in calls of at most 20 (and 2 MB of text), as you write them. A render stays open: no finishing step. One render per explanation, however long."""

ADD_STEPS_DESCRIPTION = """Add points to the END of a render, in playing order. AT MOST 20 PER CALL and 2 MB of text (more saves nothing), no
limit in total; each call shows at once. NEVER CLOSES: to add more later, use the SAME render (its
n_ id), not a new one: get_render first, then open with a card saying what you now cover.

CODE POINT: say, file (ABSOLUTE path), lines ("52" or "40-78"), starts and ends (copied exactly from
the FIRST and LAST line; both checked). Optional: side "old" for removed code, old line numbers (needs
base); chapter (only on the point that begins it).
MARKDOWN CARD (no file): markdown (shown on screen), say (only spoken), chapter. A DOCUMENT is one card or
several: a card can hold a whole document. exclude_from_video: true keeps a long card out of the MP4.
PARTS: for a block over about 15 lines or 2 sentences, give parts INSTEAD of say: 1-10 of {say (max
300), lines, starts, ends (optional for one line)}. Each lies INSIDE the point's lines, in speaking
order (may skip or go back). The highlight follows the voice; one wrong part rejects the point.
"parts": [{"say": "First it checks the input.", "lines": "11-14", "starts": "if not data", "ends": "raise"}]

GOOD RENDERS
- First a card: what this covers. Last: the takeaway. One idea per point.
- THE RANGE IS WHAT GETS HIGHLIGHTED: ALL the code you talk about. A function, route or loop runs from
  its first decorator or line to its LAST body line ("64-71", NOT just the signature, NOT "64-70").
- say is read aloud: short plain sentences on what and WHY, no identifiers or paths (say "the caller lookup", not get_caller).
- For changes: before, now, why; point out risks. Say what you skip. Claim only what you checked.

ERRORS: points are checked in order; the first bad one stops the call, earlier ones ARE saved. Fix it
and resend EVERY point in not_saved, in order, to the SAME render: never drop one, resend a saved
one or start a new render. If unsure, get_render. A wrong saved point: remove_steps.
Blocked: .git, secrets, keys, binaries, files over 1 MB, outside root."""

REMOVE_STEPS_DESCRIPTION = """Remove points from a render, for ones added by mistake: wrong lines, wrong or repeated text.
Take the ids from add_steps (accepted) or get_render. All or nothing: one unknown id removes nothing.
Open pages update at once. A removed chapter heading moves to the next point of that chapter.
To change the text of a point, use update_step (it keeps the point's id and position). There is no insert:
add_steps adds only at the END. To remove a point that is not last, remove it and every point after it, then
add them again in order. Remove only points that are wrong; never remove and remake a whole render unless
the user asks."""

GET_RENDER_DESCRIPTION = """Read a render: title, url and every point (its st_ id, say, parts, file, lines, starts, side, chapter,
voice status), without file contents or card text: use get_step for a card's markdown. Use it before adding to an existing render, and after an error or an
interruption, to see what is already saved. Voice "pending" is normal; "failed" means the voice server
had a problem (the text still plays): tell the user, do not remake the render."""


@mcp.tool(description=START_RENDER_DESCRIPTION)
async def start_render(
    session_id: Annotated[str, Field(description="This conversation's session_id from start_session; reuse it")],
    title: Annotated[str, Field(min_length=1, max_length=200, description="Short title of the walk-through")],
    root: Annotated[str | None, Field(description="Absolute folder of the code, e.g. /home/me/project. Leave out for a document of markdown cards only")] = None,
    base: Annotated[str | None, Field(max_length=300, description="Older git revision to compare from (needs root)")] = None,
    ref: Annotated[str | None, Field(max_length=300, description="Git revision to show; omit for files on disk (needs root)")] = None,
) -> dict:
    result = await narrator.start(session_id, title, root, base, ref)
    return {**result, "viewers": len(viewers)} if result["ok"] else result


@mcp.tool(description=ADD_STEPS_DESCRIPTION)
async def add_steps(
    narration_id: Annotated[str, Field(description="n_ id from start_render")],
    steps: Annotated[list[dict], Field(
        description="1 to 20 points, in playing order",
        # no maxItems here: the server must be the one to refuse, so its reply can say what to do
        json_schema_extra={"items": narration_module.step_schema()},
    )],
) -> dict:
    return await narrator.add_steps(narration_id, steps)


@mcp.tool(description=REMOVE_STEPS_DESCRIPTION)
async def remove_steps(
    narration_id: Annotated[str, Field(description="n_ id from start_render")],
    step_ids: Annotated[list[str], Field(description="st_ ids of the points to remove")],
) -> dict:
    return await narrator.remove_steps(narration_id, step_ids)


FIND_DESCRIPTION = """Find existing renders and sessions when you do not have their ids, e.g. "the render about the unified
dashboard". Searches session names, render titles, chapters, card text, spoken text, code file paths and folders.
Case is ignored and every word must appear, in any order; it is not a regex. If nothing contains the words, titles
and session names with similar words are returned (fuzzy true). Use few, distinctive words.
Results are grouped by session, best match first, with n_ ids, links and up to 3 matching points (st_ ids with a
snippet). Then get_render or get_step. Finding an old session does not change which session you start renders in,
unless the user asks."""

GET_STEP_DESCRIPTION = """Read one point of a render: its say text, the markdown card text, parts, file, lines, starts,
ends, side, chapter, exclude_from_video and voice status. Use it before update_step, so you copy the exact text.
A markdown card up to 20,000 characters comes whole. Longer: the first 200 lines plus total_lines; then use ONE of
outline (headings, diagrams, charts with line numbers), search (matching lines), or offset/limit (a line range).
Lines come as 'number<TAB>text'; leave the number and tab out of update_step's old_text."""

UPDATE_STEP_DESCRIPTION = """Change one point, keeping its id and position. Send only the fields that change.
Markdown card: markdown (the whole text) or edits (exact replacements, like a code editor; each old_text must match
exactly once). Code point: say, or parts, or file/lines/starts/ends/side (send parts again when the range changes).
Changing say makes the voice again. A field that does not fit the point type is refused. All or nothing: a refused
change saves nothing. Returns the point and, for markdown, the changed lines."""


@mcp.tool(description=FIND_DESCRIPTION)
async def find(
    query: Annotated[str, Field(max_length=300, description="Words to look for, in any order; empty lists the newest renders")] = "",
    root: Annotated[str | None, Field(description="Only renders of code in this absolute folder or below it")] = None,
    session_id: Annotated[str | None, Field(description="Only renders in this session")] = None,
    limit: Annotated[int, Field(ge=1, le=50, description="Most renders to return")] = 10,
) -> dict:
    return narrator.find(query, root, session_id, limit)


@mcp.tool(description=GET_RENDER_DESCRIPTION)
async def get_render(narration_id: Annotated[str, Field(description="n_ id from start_render")]) -> dict:
    result = narrator.get(narration_id)
    return result if result else {"ok": False, "error": f"Unknown narration_id {narration_id!r}."}


@mcp.tool(description=GET_STEP_DESCRIPTION)
async def get_step(
    narration_id: Annotated[str, Field(description="n_ id from start_render")],
    step_id: Annotated[str, Field(description="st_ id of the point, from get_render")],
    outline: Annotated[bool, Field(description="Markdown card: list headings, diagrams and charts with line numbers")] = False,
    search: Annotated[str | None, Field(min_length=1, max_length=500, description="Markdown card: plain text to find, with context lines")] = None,
    offset: Annotated[int | None, Field(ge=1, description="Markdown card: first line to read")] = None,
    limit: Annotated[int | None, Field(ge=1, le=1000, description="Markdown card: number of lines to read (default 200)")] = None,
) -> dict:
    return narrator.get_step(narration_id, step_id, outline, search, offset, limit)


@mcp.tool(description=UPDATE_STEP_DESCRIPTION)
async def update_step(
    narration_id: Annotated[str, Field(description="n_ id from start_render")],
    step_id: Annotated[str, Field(description="st_ id of the point, from get_render")],
    say: Annotated[str | None, Field(max_length=600, description="Spoken text; changing it makes the voice again")] = None,
    chapter: Annotated[str | None, Field(max_length=80, description="Chapter heading; empty removes it")] = None,
    markdown: Annotated[str | None, Field(description="Markdown card: the whole new text")] = None,
    edits: Annotated[list[Edit] | None, Field(max_length=50, description="Markdown card: exact replacements, applied in order")] = None,
    exclude_from_video: Annotated[bool | None, Field(description="Markdown card: leave it and its voice out of the MP4")] = None,
    parts: Annotated[list[dict] | None, Field(description="Code point: the parts, as in add_steps")] = None,
    file: Annotated[str | None, Field(description="Code point: ABSOLUTE path")] = None,
    lines: Annotated[str | None, Field(description="Code point: line range, e.g. 64-71")] = None,
    starts: Annotated[str | None, Field(description="Code point: text copied from the first line")] = None,
    ends: Annotated[str | None, Field(description="Code point: text copied from the last line")] = None,
    side: Annotated[str | None, Field(description="Code point: 'new' or 'old'")] = None,
) -> dict:
    given = {"say": say, "chapter": chapter, "markdown": markdown, "exclude_from_video": exclude_from_video, "parts": parts,
             "file": file, "lines": lines, "starts": starts, "ends": ends, "side": side}
    return await narrator.update_step(narration_id, step_id, {k: v for k, v in given.items() if v is not None}, edits)


def page(name: str):
    file = DIST / name
    if not file.is_file():
        return PlainTextResponse("Frontend not built. Run: npm --prefix web run build", 503)
    return FileResponse(file, headers={"Cache-Control": "no-cache"})


@mcp.custom_route("/", methods=["GET"])
async def index(request: Request):
    return page("index.html")


@mcp.custom_route("/s/{sid}/r/{rid}", methods=["GET"])
async def old_render_link(request: Request):
    """Links made before renders became narrations go to the narration that replaced them."""
    moved = db.moved_render(request.path_params["rid"])
    if not moved:
        return PlainTextResponse("Not found", 404)
    return RedirectResponse(f"/s/{moved['session_id']}/n/{moved['narration_id']}", 302)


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


def card_download(request: Request) -> tuple[dict, dict] | None:
    """The narration and the markdown card's step, with what the download's file name needs."""
    nid = request.path_params["nid"]
    narration = db.narration(nid)
    step = db.narration_step(nid, request.path_params["step"])
    if not narration or not step or step["markdown"] is None:
        return None
    row = {"number": narration["number"], "title": f"{narration['title']} {step['position'] + 1}"}
    return row, step


@mcp.custom_route("/api/narrations/{nid}/steps/{step}/markdown", methods=["GET"])
async def api_narration_card_markdown(request: Request):
    found = card_download(request)
    if not found:
        return JSONResponse({"error": "Unknown markdown card"}, 404)
    row, step = found
    return Response(step["markdown"], media_type="text/markdown; charset=utf-8", headers=attachment(row, "md"))


@mcp.custom_route("/api/narrations/{nid}/steps/{step}/pdf", methods=["GET"])
async def api_narration_card_pdf(request: Request):
    found = card_download(request)
    if not found:
        return JSONResponse({"error": "Unknown markdown card"}, 404)
    row, step = found
    mode = "light" if request.query_params.get("theme") == "light" else "dark"
    try:
        pdf = await validator.print_pdf(urlencode({"narration": request.path_params["nid"], "step": step["id"], "theme": mode}))
    except ValidationUnavailable as e:
        return JSONResponse({"error": str(e)}, 503)
    return Response(pdf, media_type="application/pdf", headers=attachment(row, "pdf"))


CODE_LANGUAGES = {
    "py": "python", "ts": "typescript", "tsx": "tsx", "js": "javascript", "jsx": "jsx", "mjs": "javascript",
    "json": "json", "md": "markdown", "sh": "bash", "css": "css", "html": "html", "yml": "yaml", "yaml": "yaml",
    "rs": "rust", "go": "go", "java": "java", "sql": "sql", "c": "c", "h": "c", "cpp": "cpp", "rb": "ruby", "toml": "toml",
}


def render_markdown(narration: dict) -> str:
    """The whole narration as markdown: its title, then each point in order."""
    parts = [f"# {narration['title']}"]
    for step in db.narration_steps(narration["id"]):
        if step["markdown"] is not None:
            parts.append(step["markdown"])
            continue
        saved = db.narration_file_by_id(narration["id"], step["file_id"])
        text = (saved["old_text"] if step["side"] == "old" else saved["new_text"]) or ""
        lines = narration_module.split_lines(text)[step["start"] - 1:step["end"]]
        display = os.path.relpath(saved["path"], narration["root"])
        span = str(step["start"]) if step["start"] == step["end"] else f"{step['start']}-{step['end']}"
        language = CODE_LANGUAGES.get(display.rsplit(".", 1)[-1], "") if "." in display else ""
        fence = "~~~~" if any(line.lstrip().startswith("```") for line in lines) else "```"
        parts.append(f"### {display}:{span}\n\n{step['say']}\n\n{fence}{language}\n" + "\n".join(lines) + f"\n{fence}")
    return "\n\n".join(parts) + "\n"


@mcp.custom_route("/api/narrations/{nid}/markdown", methods=["GET"])
async def api_narration_markdown(request: Request):
    narration = db.narration(request.path_params["nid"])
    if not narration:
        return JSONResponse({"error": "Unknown narration"}, 404)
    row = {"number": narration["number"], "title": narration["title"]}
    return Response(render_markdown(narration), media_type="text/markdown; charset=utf-8", headers=attachment(row, "md"))


@mcp.custom_route("/api/narrations/{nid}/pdf", methods=["GET"])
async def api_narration_pdf(request: Request):
    narration = db.narration(request.path_params["nid"])
    if not narration:
        return JSONResponse({"error": "Unknown narration"}, 404)
    row = {"number": narration["number"], "title": narration["title"]}
    mode = "light" if request.query_params.get("theme") == "light" else "dark"
    try:
        pdf = await validator.print_pdf(urlencode({"narration": narration["id"], "theme": mode}))
    except ValidationUnavailable as e:
        return JSONResponse({"error": str(e)}, 503)
    return Response(pdf, media_type="application/pdf", headers=attachment(row, "pdf"))


@mcp.custom_route("/api/narrations/{nid}/steps/{step}/video", methods=["POST"])
async def api_narration_card_in_video(request: Request):
    """The viewer chooses whether a markdown card is in the MP4: ?include=1 or ?include=0."""
    nid, step_id = request.path_params["nid"], request.path_params["step"]
    step = db.narration_step(nid, step_id)
    if not step or step["markdown"] is None:
        return JSONResponse({"error": "Unknown markdown card"}, 404)
    db.set_step_exclude(nid, step_id, request.query_params.get("include") != "1")
    publish({"type": "narration", "id": nid, "session_id": db.narration(nid)["session_id"]})
    return Response(status_code=204)


def lan_address() -> str | None:
    """This computer's address on the local network. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
        except OSError:
            return None


@mcp.custom_route("/view/{rest:path}", methods=["GET"])
async def view_page(request: Request):
    rest = request.path_params["rest"]
    if rest.startswith("r_"):  # a share link made for a render before renders became narrations
        moved = db.moved_render(rest)
        if not moved:
            return PlainTextResponse("Not found", 404)
        return RedirectResponse(f"/view/{moved['narration_id']}", 302)
    return page("index.html")


@mcp.custom_route("/api/share-origin", methods=["GET"])
async def api_share_origin(request: Request):
    """Where other devices reach this server: share links must not say 127.0.0.1."""
    address = lan_address()
    return JSONResponse({"origin": f"http://{address}:{PORT}" if address else None})


@mcp.custom_route("/api/shared/{item}", methods=["GET"])
async def api_shared(request: Request):
    """What the single-item page needs to know about one narration."""
    item = request.path_params["item"]
    if item.startswith("r_"):  # a render that is now a narration
        moved = db.moved_render(item)
        return RedirectResponse(f"/api/shared/{moved['narration_id']}", 302) if moved else JSONResponse({"error": "Not found"}, 404)
    row = db.narration(item)
    if not row:
        return JSONResponse({"error": "Not found"}, 404)
    session = next((s for s in db.sessions() if s["id"] == row["session_id"]), None)
    return JSONResponse({
        "id": item, "session_id": row["session_id"], "session_name": session["name"] if session else "",
        "number": row["number"], "title": row["title"],
    })


def attachment(row: dict, ext: str) -> dict:
    slug = re.sub(r"[^a-z0-9]+", "-", row["title"].lower()).strip("-")[:60] or "render"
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


KEEP_DAYS = 7  # voice clips and videos older than this are deleted; a voice is made again when its narration is opened


def sweep_old_files() -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    for folder, pattern in ((narrator.audio_dir, "*.wav"), (db.path.parent / "videos", "*.mp4")):
        for path in folder.glob(pattern):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass  # ponytail: a file in use or already gone is skipped; the next sweep tries again


def sweep_forever() -> None:
    while True:
        sweep_old_files()
        time.sleep(6 * 3600)  # ponytail: plain thread, not a scheduler; a 6-hour check is fine for a 7-day limit


def video_status(nid: str) -> dict:
    job = video_jobs.get(nid)
    if not job or (job["state"] == "done" and not video_file(nid, job["theme"]).is_file()):  # swept: export again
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
    voices = [step["audio"] for step in db.narration_steps(nid) if not step["exclude_from_video"]]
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
    return FileResponse(video_file(nid, job["theme"]), media_type="video/mp4", headers=attachment(narration, "mp4"))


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


def local_network(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip in SHARED_ADDRESSES


def own_host(host: str | None) -> bool:
    """An IP address, localhost, this computer's name, or the public tunnel domain. A website that
    points its own domain name here (DNS rebinding) to reach the server through the owner's browser
    is refused."""
    lowered = (host or "").lower()
    if lowered == PUBLIC_HOST or lowered.startswith(f"{PUBLIC_HOST}:"):  # Cloudflare sends its hostname without a port
        return True
    name, _, port = lowered.rpartition(":")
    if port != str(PORT):
        return False
    machine = socket.gethostname().lower()
    if name in ("localhost", machine, f"{machine}.local"):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


class LocalNetwork:
    """For EVERY route: any device on the local network, and only this server's own pages from a browser.
    There is no login: such a device can see everything, including the MCP endpoint."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        host, origin = headers.get("host"), headers.get("origin")
        client = scope.get("client")
        host_name = (host or "").lower().partition(":")[0]
        # LAN devices, or visitors whose Host is the public tunnel domain (only Cloudflare sends that).
        reached = host_name == PUBLIC_HOST or (client and local_network(client[0]))
        allowed_origins = (None, f"http://{host}", f"https://{PUBLIC_HOST}", f"http://{PUBLIC_HOST}")
        if not (reached and own_host(host)) or origin not in allowed_origins:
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
    threading.Thread(target=sweep_forever, daemon=True).start()
    tts.start_voice_server()
    print(f"Agent Renderer: {BASE_URL}   MCP: {BASE_URL}/mcp")
    if address := lan_address():
        print(f"On your local network: http://{address}:{PORT}")
    mcp.run(
        transport="http",
        host="0.0.0.0",
        port=PORT,
        middleware=[Middleware(LocalNetwork)],
        host_origin_protection=False,  # LocalNetwork does this, for devices that use any of this computer's addresses
        uvicorn_config={"timeout_graceful_shutdown": 2},  # open SSE streams must not block exit
    )
