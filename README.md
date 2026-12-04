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

> For anything longer than a few lines, start a render with `start_render`, add its points with `add_steps`, then reply with one line.

## Tools

Everything is a render: an ordered list of points. A point is a markdown card (shown and spoken) or a code
point (a voiced walk-through of real code). Its id is `n_`; each point has an `st_` id.

| Tool | Inputs | Result |
|---|---|---|
| `start_session` | `name`, `agent?` | `session_id`, `url` |
| `start_render` | `session_id`, `title`, `root?`, `base?`, `ref?` | `narration_id`, `url`. Leave out `root` for a document of markdown cards |
| `add_steps` | `narration_id`, `steps` (1 to 20 per call and 2 MB of text, any number in total: `say`, `markdown?`, `exclude_from_video?`, `file?`, `lines?`, `starts?`, `ends?`, `side?`, `parts?`, `chapter?`) | `accepted`; or `failed` and `not_saved` |
| `find` | `query?`, `root?`, `session_id?`, `limit?` | Matching renders grouped by session, with ids, links and snippets. Every word must appear; similar words in titles and names as a fallback. An empty query lists the newest |
| `get_render` | `narration_id` | Title, url and every point with its `st_` id (no file contents) |
| `get_step` | `narration_id`, `step_id` | One point's full text, for copying exact text |
| `update_step` | `narration_id`, `step_id`, and only the fields that change: `say?`, `chapter?`, `markdown?`, `edits?` (exact replacements), `exclude_from_video?`, `parts?`, `file?`, `lines?`, `starts?`, `ends?`, `side?` | The point, and the changed lines for markdown. Refused changes save nothing |
| `remove_steps` | `narration_id`, `step_ids` | Removed points, or `errors` |

A point keeps its id and position when it is updated. Changing `say` makes its voice again.

## PDF and markdown download

Open a markdown card in the player and press the download button in the top bar. The PDF is A4 and keeps the
dark or light theme. A card taller than one page continues onto new pages.

## Narrator

An agent can narrate code: a voiced walk-through that plays in the browser, with the code shown
line by line. Narrations work for a feature (files on disk now), a commit (`base=<sha>^`, `ref=<sha>`)
or uncommitted changes (`base=HEAD`, with a before and after diff).

Renders share a session: call `start_session` once, then use `start_render` for everything. They share one numbering, appear in the same sidebar, history and search, and `[` `]` move through them. A narration's points are in the right column, beside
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
| `AGENT_RENDERER_ROOTS` | `/`, the whole computer (set folders, separated by `:`, to limit what narrations may read) |
| `TTS_URL` | `http://localhost:8001/tts` |

If the voice server is down, the narration still works: its points are marked "Voice unavailable"
and the page does not advance past them. Audio is cached in `audio/` next to the database.

Security: by default a narration can read any text file the server's user can read, except `.git`
data, files whose names look like secrets or keys (for example `.env`, `*.pem`, `id_rsa*`), binary
files and files over 1 MB. That name list does not catch every file holding a password or token.
There is no login, so **every device that can reach the server has this access**. To limit it, set
`AGENT_RENDERER_ROOTS` to the folders you are happy to share.

## Settings and data

| Variable | Default |
|---|---|
| `AGENT_RENDERER_PORT` | `8790` |
| `AGENT_RENDERER_DB` | `~/.agent-renderer/history.db` |

The server listens on this computer only and has **no authentication**: any local process can read
and write renders, so do not send secrets. There is no delete button; remove the database file
(with the server stopped) to clear history.

Renders saved by older versions are kept in the database and moved to narrations when the server starts:
each becomes a one-card narration with its latest content. Old links to them redirect to the new address.

## Test

```bash
.venv/bin/python tests/test_narration.py
```

Needs a built dashboard and ffmpeg. They use ports 8797 and 8798, temporary databases and a fake voice server.

## Known limits

- Colour is not the only clue in line charts (dash patterns). Bar and pie charts rely on colour,
  legends and order, with only five colours before they repeat.
- The chart field check is skipped when transforms or composed charts make field names unclear.
- The dashboard is one large bundle; this is fine locally.
