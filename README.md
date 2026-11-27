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

## Narrator

An agent can narrate code: a voiced walk-through that plays in the browser, with the code shown
line by line. Narrations work for a feature (files on disk now), a commit (`base=<sha>^`, `ref=<sha>`)
or uncommitted changes (`base=HEAD`, with a before and after diff).

| Tool | Inputs | Result |
|---|---|---|
| `start_narration` | `session_id`, `title`, `root`, `base?`, `ref?` | `narration_id`, `url` |
| `add_steps` | `narration_id`, `steps` (1 to 5 per call, any number in total: `say`, `file?`, `lines?`, `starts?`, `ends?`, `side?`, `chapter?`) | `accepted`; or `failed` and `not_saved` |
| `get_narration` | `narration_id` | Title and steps (no file contents) |

Documents and narrations share a session: call `start_session` once, then use `render` for things to
read and the narration tools for walk-throughs. They share one numbering, appear in the same sidebar,
history and search, and `[` `]` move through both. A narration's points are in the right column, beside
History. The bar under the caption shows the current point; click or drag it to move within that point. A new item opens by itself while the page is following; pressing Play stops that, and a
button offers anything new.

Long narrations stay light: the page downloads each file once, then only the points that changed.
The voice for the point on screen and the next few is made before the rest.

A narration never closes: an agent can add points to its end at any time. At the last point the player
shows an end screen. Points that arrive within two minutes play on by themselves; later ones wait for
a Continue button. A file shown again later is the copy saved when the narration first used it.

The caption at the bottom marks the word being spoken. The voice gives no word
timings, so they are estimated from word length and the pauses in the audio; expect small drift.

Agents send only absolute paths, line ranges and short explanations. The server reads the files itself.

Narrations need the voice server and ffmpeg. Start the voice server (the binary is in the speech
research project) on the port that `TTS_URL` points to:

```bash
~/Documents/speech-to-text-research/.venv/bin/pocket-tts serve --port 8001
```

| Variable | Default |
|---|---|
| `AGENT_RENDERER_ROOTS` | `~/Documents` (folders, separated by `:`, that narrations may read) |
| `TTS_URL` | `http://localhost:8001/tts` |

If the voice server is down, the narration still works: its points are marked "Voice unavailable"
and the page does not advance past them. Audio is cached in `audio/` next to the database.

Security: a narration can read any text file under `root` that is inside `AGENT_RENDERER_ROOTS`,
except `.git` data, secret and key files (for example `.env`, `*.pem`, `id_rsa*`), binary files and
files over 1 MB. Anything a local process can reach through the server is readable by it, so keep
`AGENT_RENDERER_ROOTS` to folders you are happy to share with the agents you connect.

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
.venv/bin/python tests/test_narration.py
```

Needs a built dashboard and ffmpeg. They use ports 8797 and 8798, temporary databases and a fake voice server.

## Known limits

- Colour is not the only clue in line charts (dash patterns). Bar and pie charts rely on colour,
  legends and order, with only five colours before they repeat.
- The chart field check is skipped when transforms or composed charts make field names unclear.
- The dashboard is one large bundle; this is fine locally.
