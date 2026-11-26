# Agent Renderer

A local MCP server that lets any agent show markdown, Mermaid diagrams and Vega-Lite charts as a
styled web document, with sessions and history. "Agent Renderer" is a working name.

## Install

Needs Python 3.10+ and Node 22+ (Node is only used to build the dashboard).

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
npm --prefix web ci && npm --prefix web run build
```

## Run

```bash
.venv/bin/python server.py
```

Open http://127.0.0.1:8790. Keep the server running while agents use it.
Rebuild the dashboard after changing anything in `web/`, then reload the page.

## Connect an agent

```bash
claude mcp add --transport http renderer http://127.0.0.1:8790/mcp
```

Add `--scope user` to use it in every project. Any MCP client that supports HTTP can use the same URL.

Suggested agent rule (for example in `CLAUDE.md`):

> For anything longer than a few lines, use the renderer's `render` tool, then reply with one line.

## Tools

| Tool | Inputs | Result |
|---|---|---|
| `start_session` | `name`, `agent?` | `session_id`, `url` |
| `render` | `session_id`, `title`, `markdown`, `subtitle?`, `section?` | `ok`, `render_id`, `number`, `url`, `viewers`, or `errors` |
| `get_render` | `render_id`, and one of `offset`/`limit`, `search`, `outline` | Numbered lines and document details |
| `update_render` | `render_id`, `edits?` (`old_text`, `new_text`, `replace_all?`), `title?`, `subtitle?`, `section?` | New `version` and changed lines, or `errors` |

Edits keep the render's ID and link. Earlier versions are kept and can be viewed from the `v2` menu in
the dashboard. Copy a render ID from the dashboard and ask your agent to change that document.

Every diagram and chart is rendered in headless Chromium before saving. One error rejects the whole
render. A pass does not guarantee that a diagram is readable or a chart is correct.

## PDF download

Open any render and press the download button in the top bar. The PDF is A4 and keeps the dark theme.
Wide diagrams are scaled down to fit the page.

## Settings and data

| Variable | Default |
|---|---|
| `AGENT_RENDERER_PORT` | `8790` |
| `AGENT_RENDERER_DB` | `~/.agent-renderer/history.db` |

The server listens on this computer only and has **no authentication**: any local process can read
and write renders, so do not send secrets. There is no delete button; remove the database file
(with the server stopped) to clear history.

## Test

```bash
.venv/bin/python tests/test_render.py
```

Needs a built dashboard. It uses port 8797 and a temporary database.

## Known limits

- Colour is not the only clue in line charts (dash patterns). Bar and pie charts rely on colour,
  legends and order, with only five colours before they repeat.
- The chart field check is skipped when transforms or composed charts make field names unclear.
- The dashboard is one large bundle; this is fine locally.
