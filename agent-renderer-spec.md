> **Partly out of date:** the `render`, `get_render` and `update_render` tools were removed. Everything is now a render made with `start_render`, `add_steps`, `get_render`, `get_step`, `update_step` and `remove_steps`. See the README for the current tools.

# Agent Renderer: Build Spec (v1)

"Agent Renderer" is a working name.

## 1. Goal

A local, shared MCP server. Any agent sends markdown (with diagrams and charts), and a web page shows it as a styled document, with history.

**In v1:** sessions, validated rendering, live view, history, dark theme.
**Not in v1:** accounts, cloud or LAN access, editing in the browser, export other than PDF, KaTeX, deleting history.

## 2. Architecture

```
agents --MCP (HTTP)--> FastMCP server --> validator (headless Chromium)
                           |
                           +--> SQLite
                           +--> web page <--live updates (SSE)--
```

One Python process, bound to `127.0.0.1:8790` only.

| Path | Purpose |
|---|---|
| `/mcp` | MCP endpoint |
| `/` | Viewer page |
| `/s/*` | Viewer deep links |
| `/api/sessions` | List sessions with agent, render count, last activity |
| `/api/sessions/{id}/renders` | List a session's renders (no markdown body) |
| `/api/renders` | All render titles and IDs, for search |
| `/api/renders/{id}` | One render, with markdown |
| `/api/renders/{id}/pdf` | Download one render as an A4 PDF |
| `/print` | Document-only page the server prints to PDF |
| `/events` | SSE stream announcing new sessions and renders |
| `/validate` | Blank page the validator loads |
| `/assets/*` | Built JS, CSS, fonts |

**Stack:** FastMCP (`mcp.run(transport="http", ...)`, `@mcp.custom_route` for web paths), SQLite (stdlib), Playwright + Chromium.
**Frontend:** React, TypeScript, Vite, Tailwind, shadcn/ui. Vite builds static files that the Python server serves, so Node is needed only to build.
**Browser libraries:** markdown-it, highlight.js, Mermaid, Vega, Vega-Lite, vega-embed, vega-interpreter, Ajv or a prebuilt Vega-Lite schema validator.
Install them with npm, pinned by the lockfile, and bundle them. No CDN. Pin Python versions too.

Reference: https://gofastmcp.com/docs/deployment/http

## 3. MCP tools

### `start_session(name, agent=None) -> {session_id, url}`
- The server generates `session_id`. It is separate from the MCP transport session.
- `name`: short label for the sidebar, for example the project and task.

### `render(session_id, title, markdown, subtitle=None, section=None)`
- Success: `{ok: true, render_id, number, url, viewers}`. `viewers` is the count of open pages.
- Failure: `{ok: false, errors: [{block, type, line, message}]}`
- `block` is the 1-based position among fenced blocks. `line` is the line in the submitted markdown where the block starts. Include the library's own line number inside `message` when it gives one.
- Any error rejects the whole render. Nothing is saved, and the view does not change.
- Unknown `session_id`: return an error telling the agent to call `start_session`.
- `number` counts up within a session, starting at 1.

The `render` description must tell the agent:
- Use it for explanations, plans, comparisons and anything long.
- After success, reply in the terminal with one line. Do not repeat the content.
- On errors, fix the listed blocks and call again. After 3 failed tries, answer in the terminal.
- Supported blocks, with one short example each of `mermaid`, `vega-lite` and a callout.
- Charts use inline data only. Do not set colors or themes.

### `get_render(render_id, offset=None, limit=None, search=None, outline=False)`
- Alone: the first 200 lines. Otherwise use one of `outline`, `search` (plain text, 3 lines of context, up to 20 matches) or `offset`/`limit`.
- Lines are returned as `number<TAB>text`, with version, title, subtitle, section and total lines. Output is capped at 20,000 characters.

### `update_render(render_id, edits=None, title=None, subtitle=None, section=None)`
- `edits`: list of `{old_text, new_text, replace_all}`. `old_text` must match exactly once unless `replace_all`. Edits run in order on the latest content; updates are processed one at a time.
- All or nothing: a failed edit or failed validation saves nothing.
- Success returns the new version and the changed lines. The render keeps its ID and link.
- There is no base version check: a later title change replaces an earlier one.
- Every earlier version is kept. The dashboard shows the latest, and offers earlier ones for viewing, markdown copy and PDF.

## 4. Markdown support

| Input | Output |
|---|---|
| Headings, lists, tables, links, quotes | Styled document elements |
| `##` heading | New section with divider |
| Fenced code | Card with label, language tag, highlighting |
| `> [!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]` | Labeled callout |
| ` ```mermaid ` | Themed diagram in a card |
| ` ```vega-lite ` (JSON) | Themed chart in a card |

Callouts need a small custom markdown-it rule.

## 5. Validation

The validator and the viewer must use the same render module (`web/src/render/`) and the same bundled libraries. `/validate` is a second Vite entry page without the dashboard.

1. Check limits: markdown up to 200 KB, up to 30 diagram or chart blocks.
2. Playwright loads `/validate` and runs the render module on the markdown.
3. **Mermaid:** render each block. A thrown error is a failure.
4. **Vega-Lite**, in order:
   - Valid JSON.
   - Passes the schema of the pinned Vega-Lite version.
   - Uses inline `data.values` or named `datasets` only. Reject any `url`.
   - Field check: each `encoding` field exists in the data or in a transform's `as`. Skip this check for a spec whose transforms or composition make the fields unclear, rather than reject valid charts.
   - Compiles and renders without errors.
5. Time limit: 10 seconds per call. On timeout, return an error. If Chromium crashes, restart it and report the failure. Never save unchecked content.

Reuse one browser, with a fresh page per call. Passing validation does not guarantee a diagram is readable or a chart is correct.

## 6. Security

Agent content is untrusted.

- markdown-it with `html: false`.
- Mermaid `securityLevel: "strict"`. Reject `%%{init}%%` directives and Mermaid frontmatter config, so agents cannot override security or theme.
- Content Security Policy on viewer and validator: own origin for scripts, data and connections; no external images; no `eval`. Use vega-interpreter for Vega. Allow inline styles, which Mermaid needs.
- vega-embed actions menu off.
- Block all non-local network requests in the validator browser.
- Set `host_origin_protection=True` (it is off by default). Also check `Host` and `Origin` on every custom route; do not assume the MCP guard covers them.
- No authentication in v1. Any local process can read and write renders, so do not send secrets.

## 7. Storage

```
sessions(id TEXT PK, name TEXT, agent TEXT, created_at TEXT)
render_versions(render_id TEXT FK, version INTEGER, title, subtitle, section, markdown,
                updated_at, PK(render_id, version))     -- earlier versions
renders(id TEXT PK, session_id TEXT FK, number INTEGER, title TEXT, version INTEGER, updated_at TEXT,
        subtitle TEXT, section TEXT, markdown TEXT, created_at TEXT,
        UNIQUE(session_id, number))
```

- Store markdown, not HTML, so theme changes apply to old renders. A library upgrade could change how old renders look; show a per-block error card if one fails.
- Assign `number` inside the insert transaction.
- Database file: `~/.agent-renderer/history.db`.

## 8. Viewer (dashboard)

`preview.html` is the approved visual reference for the document. Built with React and shadcn/ui.

### Layout

```
+----------------+--------------------------------------+------------------+
| SESSIONS       | Session / #004 Title     < 4 of 4 >  | HISTORY          |
| [Search  Ctrl K]|--------------------------------------|                  |
|                |                                      | Today            |
| * API design   |   +--------------------------------+ | > #004 Title     |
|   Claude  12:41|   | DOCS / 004                     | |   12:41  r_8f2a  |
|   4 renders    |   |                                | |   #003 Title     |
|                |   |   document                     | |   12:30  r_1c9d  |
|   Bug hunt   2 |   |                                | |   #002 Title     |
|   Pi     11:02 |   | END OF SECTION - 004           | | Yesterday        |
|                |   +--------------------------------+ |   #001 Title     |
| o Connected    |                                      |                  |
+----------------+--------------------------------------+------------------+
```

| Zone | Contents |
|---|---|
| Sessions (left, 260 px) | A tree. Each session shows name, agent, last activity, render count and unread count; its renders appear under it only when expanded (collapsed by default, remembered). Newest activity first, grouped by day. Live connection status below |
| Top bar | Session name, render number and title, previous and next, position, Latest button, copy menu |
| Document (center) | About 900 px maximum. Scrolls on its own |
| History (right, 280 px) | Timeline of the selected session, newest first: number, title, time, render ID. Current one highlighted, latest one tagged |

Document: red top band (`DOCS / 004`, session name), red section label, title, gray subtitle, divider, body, red bottom band (`END OF SECTION — 004`).

### IDs and links
- IDs are short and prefixed: `s_` for sessions, `r_` for renders, with enough random characters to be unique.
- `number` is for people (`#004`); the ID is for reference. Show the render ID in history, and the session ID in a session tooltip and the session header.
- Click an ID to copy it, with a short confirmation.
- Each view has its own URL: `/s/{session_id}/r/{render_id}`. Refresh and back/forward keep the place. The server returns the app for `/s/*`.
- The `url` returned by `render` is this link.

### Switching and live behavior
- First open with no link: show the newest render from any session and follow all sessions.
- Clicking a session shows its latest render and follows that session. Clicking it again returns to its latest.
- Opening an older render pauses following. A "New render" button and unread counts show new activity without moving the reader.
- The Latest button resumes following.
- Opening a render link counts as choosing that render: follow only if it is the session's latest.
- Unread state is kept in the browser.
- Remember scroll position per render while the page is open.
- After reconnecting, refetch the lists so nothing is missed.

### Keyboard

| Key | Action |
|---|---|
| `Ctrl/Cmd + K` | Search sessions and render titles |
| `[` and `]` | Previous and next render |
| `L` | Latest |
| `H` | Show or hide history |

Single-key shortcuts are off while typing or while a dialog is open.

### Premium UX rules
- The document is the focus. Dashboard chrome stays neutral; red marks only the selection, unread items and main actions.
- Compact, consistent spacing; thin borders; no gradients or glows.
- Short transitions (about 150 ms), off when reduced motion is requested.
- Skeletons while loading, with no layout jumps.
- Designed states for: no sessions (show the connect command with a copy button), session with no renders, server disconnected, unknown link, broken block.
- Copy menu: markdown, render ID, link.
- Download PDF button for the shown render: A4, dark theme, made by the headless browser (30 s limit).
- Focus rings, full keyboard navigation, labels on icon buttons.
- Both side panels collapse. Remember their state. On narrow screens they open as drawers.

### shadcn components

| Need | Component |
|---|---|
| Sessions panel | `sidebar` |
| Search | `command` |
| Lists and panels | `scroll-area`, `separator`, `badge` (panels have fixed widths) |
| Controls | `button`, `tooltip`, `dropdown-menu`, `kbd` |
| States and narrow screens | `skeleton`, `empty`, `sonner`, `sheet` |

Use shadcn for the dashboard only. The document keeps its own CSS so markdown looks like the approved preview.

### Theme

Map these tokens to shadcn's CSS variables (`--background`, `--primary`, `--border` and so on). Dark only. shadcn's `--muted` is a surface color, so name the gray text token `--faint` to avoid a clash.

| Token | Value | Use |
|---|---|---|
| `--bg` | `#101010` | Page background |
| `--surface` | `#151515` | Document |
| `--raised` | `#1F1F1F` | Code, chart and diagram cards |
| `--red` | `#D73535` | Bands, accents |
| `--red-2` | `#B92727` | Borders, hover |
| `--red-text` | `#EF6A6A` | Small red labels |
| `--text` | `#F5F5F5` | Main text |
| `--text-2` | `#B5B5B5` | Secondary text |
| `--faint` | `#777777` | Decoration only |
| `--border` | `#333333` | Dividers |

- White text on red bands. Check contrast of the final colors, targeting 4.5:1 for normal text, including `--red-text` on callout tints.
- `IMPORTANT`, `WARNING`, `CAUTION`: red tint. `NOTE`, `TIP`: gray. Every callout shows its label.
- Code highlighting: red, white and gray.
- Mermaid: `theme: "base"` with `themeVariables` from these tokens.
- Charts: one shared Vega config. Use red, white and gray, plus patterns, dashes or direct labels so color is not the only clue.
- Font: Ubuntu, matching the reference, stored locally, with a system fallback.
- Wide tables, code and diagrams scroll inside their card.

## 9. Files

```
agent-renderer/
  server.py        # tools, routes, SSE, startup
  db.py
  validator.py
  web/
    index.html  validate.html  package.json  vite.config.ts
    src/  components/  render/  lib/  theme.css
    dist/          # build output, served by server.py
  tests/test_render.py
  requirements.txt
  README.md        # install, run, connect, agent rule
```

## 10. Run and connect

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
npm --prefix web ci && npm --prefix web run build
.venv/bin/python server.py
claude mcp add --transport http renderer http://127.0.0.1:8790/mcp
```

The server must be running before an agent connects. Each agent calls `start_session` once per task session, before its first `render`.

Suggested agent rule for the README:
> For anything longer than a few lines, use the renderer's `render` tool, then reply with one line.

## 11. Build order

1. Server, both tools, SQLite.
2. Render module, dashboard and theme.
3. Validator and security rules. `render` must not ship without these.
4. Live updates and history behavior.
5. Tests and README.

## 12. Done when

- [ ] Two agents render at the same time, into separate sessions.
- [ ] History survives a server restart.
- [ ] Valid markdown with code, callout, Mermaid and chart renders correctly with no page open and with one open.
- [ ] Bad Mermaid, bad JSON, schema errors, missing chart fields and chart URLs are each rejected with a usable error.
- [ ] A rejected render leaves the view and history unchanged.
- [ ] Raw HTML and script attempts do not execute, and the page makes no external requests.
- [ ] A request with a foreign `Host` or `Origin` is refused.
- [ ] Viewing an old render is not interrupted by a new one.
- [ ] The page matches the reference design.
- [ ] Clicking a session shows its latest render; history switches between its past renders.
- [ ] A render link survives refresh and back/forward.
- [ ] Search, shortcuts, ID copy and the empty and error states work, on desktop and narrow screens.
