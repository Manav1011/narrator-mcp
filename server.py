"""Agent Renderer: one local process serving MCP, the dashboard and live updates."""
import asyncio
import json
import os
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from pydantic import Field
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse

from db import DB
from validator import ValidationUnavailable, Validator

HOST = "127.0.0.1"
PORT = int(os.environ.get("AGENT_RENDERER_PORT", "8790"))
BASE_URL = f"http://{HOST}:{PORT}"
DIST = Path(__file__).parent / "web" / "dist"
ALLOWED_HOSTS = [f"{HOST}:{PORT}", f"localhost:{PORT}"]
ALLOWED_ORIGINS = [f"http://{h}" for h in ALLOWED_HOSTS]
MAX_MARKDOWN_BYTES = 200 * 1024
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

db = DB(Path(os.environ.get("AGENT_RENDERER_DB", Path.home() / ".agent-renderer" / "history.db")))
validator = Validator(BASE_URL)
viewers: set[asyncio.Queue] = set()
# Keep each under 2048 characters: Claude Code is understood to truncate longer text.
# Instructions say WHEN and WHAT FORMAT; the render description is the syntax reference.
INSTRUCTIONS = """Agent Renderer shows your answer as a styled document in the user's browser, because long
or structured text is hard to read in a terminal.

WHEN TO RENDER: explanations, plans, comparisons, reviews, reports, architecture or flows: anything
longer than about 10 lines or with structure. Keep in the terminal: short answers, confirmations,
progress notes, and questions the user must answer. If the user asks to render something, do it.

FLOW: call start_session once per task and reuse its session_id. Then call render. On success, reply
in the terminal with one or two lines (the takeaway, any question, the link); do not repeat the
document. If the renderer is unavailable, answer in the terminal.

WRITE FOR SCANNING: answer first, short sections, short paragraphs, only what helps the reader.

PICK THE SIMPLEST FORM THAT FITS. Most renders need NO diagram or chart; never add one for decoration.
- A few points or ordered steps: list
- Items compared on several attributes: table
- Branching flow, who-calls-whom, states, data relations: Mermaid diagram
- Numbers where trend or size matters: chart (a few exact values: table). Only real data from your
  work: never invent numbers; label examples as sample data.
- One risk or key fact to notice: callout, at most 2-3 per document
- Code, commands, config: fenced code, only the relevant lines
One good visual beats several. Do not show the same information twice.

Never send secrets, tokens or personal data: renders are saved and any local process can read them."""

mcp = FastMCP("agent-renderer", instructions=INSTRUCTIONS)


def publish(event: dict) -> None:
    for queue in viewers:
        queue.put_nowait(event)


@mcp.tool
def start_session(
    name: Annotated[str, Field(min_length=1, max_length=120, description="Short sidebar label, e.g. project and task")],
    agent: Annotated[str | None, Field(max_length=60, description="Your agent name, e.g. Claude")] = None,
) -> dict:
    """Start a renderer session. Call once per task, before the first render, and reuse the returned
    session_id for every render in that task. Returns session_id and the dashboard url."""
    sid = db.create_session(name, agent)
    publish({"type": "session", "session_id": sid})
    return {"session_id": sid, "url": f"{BASE_URL}/s/{sid}"}


RENDER_DESCRIPTION = """Show a markdown document to the user in the Agent Renderer web page. Each call is a new complete
document; earlier renders stay in history. The title is the page heading: do not repeat it with `#`.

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
    session_id: Annotated[str, Field(description="From start_session")],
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
    row = db.render(request.path_params["rid"])
    return JSONResponse(row) if row else JSONResponse({"error": "Unknown render"}, 404)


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
        host=HOST,
        port=PORT,
        middleware=[Middleware(LocalOnly)],
        host_origin_protection=True,
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=ALLOWED_ORIGINS,
        uvicorn_config={"timeout_graceful_shutdown": 2},  # open SSE streams must not block exit
    )
