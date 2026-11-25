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
mcp = FastMCP("agent-renderer")


def publish(event: dict) -> None:
    for queue in viewers:
        queue.put_nowait(event)


@mcp.tool
def start_session(
    name: Annotated[str, Field(min_length=1, max_length=120, description="Short sidebar label, e.g. project and task")],
    agent: Annotated[str | None, Field(max_length=60, description="Your agent name, e.g. Claude")] = None,
) -> dict:
    """Start a renderer session. Call once per task, before the first render. Keep the session_id."""
    sid = db.create_session(name, agent)
    publish({"type": "session", "session_id": sid})
    return {"session_id": sid, "url": f"{BASE_URL}/s/{sid}"}


RENDER_DESCRIPTION = """Show a markdown document to the user in the Agent Renderer web page.

Use it for explanations, plans, comparisons and anything long.
- After success, reply in the terminal with ONE line. Do not repeat the content.
- If ok is false, fix the listed blocks and call again with the whole document. After 3 failed tries,
  answer in the terminal instead.
- Each call is a new complete document. The title is shown as the heading, so do not repeat it with `#`.

Supported: headings (## starts a section), lists, task lists, tables, links, quotes, highlighted code,
callouts, Mermaid diagrams and Vega-Lite charts. Raw HTML is not rendered.

Callout (NOTE, TIP, IMPORTANT, WARNING or CAUTION):
> [!IMPORTANT]
> Validate requests first.

Diagram (no %%{...}%% directives or frontmatter):
```mermaid
flowchart LR
  A[Agent] --> B[Server]
```

Chart (JSON; inline data only, no urls; do not set colors, themes or config):
```vega-lite
{"data":{"values":[{"day":"Mon","count":4},{"day":"Tue","count":7}]},
 "mark":"bar",
 "encoding":{"x":{"field":"day","type":"nominal"},"y":{"field":"count","type":"quantitative"}}}
```
"""


def failure(message: str) -> dict:
    return {"ok": False, "errors": [{"block": 0, "type": "document", "line": 1, "message": message}]}


@mcp.tool(description=RENDER_DESCRIPTION)
async def render(
    session_id: str,
    title: Annotated[str, Field(min_length=1, max_length=200)],
    markdown: Annotated[str, Field(min_length=1)],
    subtitle: Annotated[str | None, Field(max_length=400)] = None,
    section: Annotated[str | None, Field(max_length=80, description="Small label above the title")] = None,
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
