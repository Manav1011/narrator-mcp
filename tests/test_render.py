"""End-to-end check of the spec's "Done when" list. Run: .venv/bin/python tests/test_render.py

Needs a built frontend. Uses its own port and a temporary database.
Set SHOTS=<dir> to save screenshots.
"""
import asyncio
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from fastmcp import Client
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parent.parent
PORT = 8797
BASE = f"http://127.0.0.1:{PORT}"
SHOTS = os.environ.get("SHOTS")


def fence(lang: str, body: str) -> str:
    return f"```{lang}\n{body}\n```\n"


DATA = {"values": [{"day": "Mon", "agent": "a", "n": 4}, {"day": "Tue", "agent": "b", "n": 7}]}
ENC = {"x": {"field": "day", "type": "nominal"}, "y": {"field": "n", "type": "quantitative"}}


def chart(**spec) -> str:
    return fence("vega-lite", json.dumps({"data": DATA, "mark": "bar", "encoding": ENC, **spec}))


GOOD = (
    "## Overview\nfirst line\nsecond line\n\n> [!IMPORTANT]\n> Validate first.\n\n- [x] done\n- [ ] open\n\n"
    "| a | b |\n|---|---|\n| 1 | 2 |\n\n" + fence("python", "print('hi')")
    + fence("mermaid", "flowchart LR\n  A[Agent] --> B[Server]")
    + fence("mermaid", "sequenceDiagram\n  A->>B: hi") + chart()
    + chart(mark="line", encoding={**ENC, "color": {"field": "agent"}})
)

BAD = {
    "mermaid": fence("mermaid", "flowchart LR\n  A-->"),
    "directive": fence("mermaid", '%%{init: {"securityLevel":"loose"}}%%\nflowchart LR\n A-->B'),
    "frontmatter": fence("mermaid", "---\nconfig:\n  theme: forest\n---\nflowchart LR\n A-->B"),
    "json": fence("vega-lite", "{nope"),
    "schema": chart(mark="banana"),
    "missing field": chart(encoding={**ENC, "y": {"field": "count", "type": "quantitative"}}),
    "data url": chart(data={"url": "https://example.com/a.csv"}),
    "lookup url": chart(transform=[{"lookup": "day", "from": {"data": {"url": "https://example.com/a"}, "key": "day", "fields": ["n"]}}]),
    "href": chart(encoding={**ENC, "href": {"field": "day"}}),
    "image mark": chart(mark="image"),
    "expression": chart(transform=[{"calculate": "nope(datum.n)", "as": "m"}]),
    "huge": "x" * (200 * 1024 + 1),
    "too many": chart() * 31,
}

HOSTILE = (
    "<script>window.pwned=1</script>\n\n<img src=x onerror='window.pwned=1'>\n\n[bad](javascript:window.pwned=1)\n\n"
    "![remote](https://example.com/pixel.png)\n\n" + chart(usermeta={"embedOptions": {"actions": True, "ast": False}})
)


def start_server(db: str) -> subprocess.Popen:
    env = {**os.environ, "AGENT_RENDERER_PORT": str(PORT), "AGENT_RENDERER_DB": db}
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


def status(path: str, headers=None, method="GET") -> int:
    req = urllib.request.Request(BASE + path, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status
    except urllib.error.HTTPError as e:
        return e.code


def get(path: str):
    with urllib.request.urlopen(BASE + path, timeout=5) as res:
        return json.load(res)


def ok(message: str):
    print("PASS", message, flush=True)


async def call(client, tool, **args):
    return (await client.call_tool(tool, args)).data


async def main(db: str):
    server = start_server(db)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        await context.grant_permissions(["clipboard-read", "clipboard-write"])
        page = await context.new_page()
        problems, external = [], []
        page.on("pageerror", lambda e: problems.append(str(e)))
        page.on("console", lambda m: m.type in ("error", "warning") and problems.append(m.text))
        context.on("request", lambda r: r.url.startswith(("http://", "https://")) and not r.url.startswith(BASE) and external.append(r.url))
        try:
            async with Client(BASE + "/mcp") as a, Client(BASE + "/mcp") as b:
                assert sorted(t.name for t in await a.list_tools()) == ["get_render", "render", "start_session", "update_render"]
                s1 = (await call(a, "start_session", name="API design", agent="Claude"))["session_id"]
                s2 = (await call(b, "start_session", name="Bug hunt", agent="Pi"))["session_id"]

                r1, r2 = await asyncio.gather(
                    call(a, "render", session_id=s1, title="First plan", markdown=GOOD, section="01 — Plan"),
                    call(b, "render", session_id=s2, title="Other work", markdown=GOOD),
                )
                assert r1["ok"] and r2["ok"], (r1, r2)
                assert r1["number"] == r2["number"] == 1 and r1["viewers"] == 0
                ok("two agents render at once into separate sessions, with no page open")

                same = await asyncio.gather(*[call(a, "render", session_id=s2, title=f"P{i}", markdown="x") for i in range(5)])
                assert sorted(r["number"] for r in same) == [2, 3, 4, 5, 6], same
                ok("numbers stay unique under concurrent renders")

                before = get("/api/renders")
                for name, markdown in BAD.items():
                    res = await call(a, "render", session_id=s1, title=name, markdown=markdown)
                    assert not res["ok"] and res["errors"][0]["message"], (name, res)
                    print(f"     rejected {name}: {res['errors'][0]['message'][:90]!r}")
                res = await call(a, "render", session_id=s1, title="pos", markdown="intro\n\n" + fence("python", "x") + "\n" + fence("mermaid", "nonsense"))
                assert (res["errors"][0]["block"], res["errors"][0]["line"]) == (2, 7), res
                res = await call(a, "render", session_id="s_nope", title="t", markdown="x")
                assert "start_session" in res["errors"][0]["message"]
                assert get("/api/renders") == before
                ok("bad content is rejected with usable errors and history is unchanged")

                await page.goto(BASE + f"/s/{s1}/r/{r1['render_id']}")
                doc = page.locator("article.doc")
                await expect(doc.locator(".viz svg")).to_have_count(4)
                await expect(doc.locator(".viz-error")).to_have_count(0)
                await expect(doc.locator(".callout.important")).to_have_count(1)
                await expect(doc.locator("li.task input")).to_have_count(2)
                assert await doc.locator("p", has_text="first line").locator("br").count() == 1
                if SHOTS:
                    await page.screenshot(path=f"{SHOTS}/desktop.png")
                    await doc.locator(".viz").nth(3).scroll_into_view_if_needed()
                    await page.screenshot(path=f"{SHOTS}/charts.png")
                ok("valid document renders every block in the viewer")

                second = await call(a, "render", session_id=s1, title="Second plan", markdown=GOOD)
                assert second["ok"] and second["viewers"] == 1, second
                await expect(page.locator(".doc-title")).to_have_text("Second plan")
                ok("opening the latest link follows live updates; validation works with a page open")

                history = page.get_by_role("complementary", name="History")
                await history.get_by_role("button", name="First plan").click()
                await expect(page.locator(".doc-title")).to_have_text("First plan")
                third = await call(a, "render", session_id=s1, title="Third plan", markdown="## Three")
                await expect(page.get_by_role("button", name="New render")).to_be_visible()
                await expect(page.locator(".doc-title")).to_have_text("First plan")
                await page.get_by_role("button", name="New render").click()
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                ok("reading an old render is not interrupted")

                await page.locator("body").press("[")
                await expect(page.locator(".doc-title")).to_have_text("Second plan")
                await page.reload()
                await expect(page.locator(".doc-title")).to_have_text("Second plan")
                await page.locator("body").press("]")
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                await page.go_back()
                await expect(page.locator(".doc-title")).to_have_text("Second plan")
                await page.go_forward()
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                await page.locator("body").press("[")
                await page.locator("body").press("l")
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                ok("links survive refresh and back/forward; [ ] L work")

                await page.get_by_role("button", name=re.compile("^Bug hunt")).click()
                await expect(page.locator(".doc-title")).to_have_text("P" + str(next(i for i, r in enumerate(same) if r["number"] == 6)))
                await page.get_by_role("button", name=re.compile("^API design")).click()
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                ok("clicking a session shows its latest render")

                sidebar = page.locator("[data-slot=sidebar]")
                tree = sidebar.get_by_role("list", name="Renders in Bug hunt")
                await expect(sidebar.get_by_role("list", name=re.compile("^Renders in"))).to_have_count(0)
                await sidebar.get_by_role("button", name="Show renders in Bug hunt").click()
                await expect(tree.get_by_role("button")).to_have_count(6)
                await expect(page.locator(".doc-title")).to_have_text("Third plan")  # expanding does not navigate
                await tree.get_by_role("button", name="Other work").click()
                await expect(page.locator(".doc-title")).to_have_text("Other work")
                panel = page.get_by_role("complementary", name="History")
                await expect(panel.locator("li")).to_have_count(6)  # history follows the selected session
                await page.reload()
                await expect(tree.get_by_role("button")).to_have_count(6)
                if SHOTS:
                    await sidebar.get_by_role("button", name="Show renders in API design").click()
                    await page.screenshot(path=f"{SHOTS}/tree.png")
                    await sidebar.get_by_role("button", name="Hide renders in API design").click()
                await sidebar.get_by_role("button", name="Hide renders in Bug hunt").click()
                await expect(tree).to_have_count(0)
                await sidebar.get_by_role("button", name=re.compile("^API design")).click()
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                ok("sidebar tree: collapsed by default, expands per session, remembered")

                await page.keyboard.press("Control+k")
                search = page.get_by_role("dialog")
                await search.get_by_role("combobox").fill("First plan")
                await page.keyboard.press("Enter")
                await expect(page.locator(".doc-title")).to_have_text("First plan")
                await page.keyboard.press("h")
                await expect(history).to_have_count(0)
                await page.reload()
                await expect(page.locator(".doc-title")).to_have_text("First plan")
                await expect(history).to_have_count(0)
                await page.keyboard.press("h")
                await history.get_by_role("button", name=f"Copy render id {third['render_id']}").click()
                assert await page.evaluate("navigator.clipboard.readText()") == third["render_id"]
                await page.get_by_role("button", name="Copy menu").click()
                await page.get_by_role("menuitem", name="Copy markdown").click()
                await expect(page.get_by_text("Markdown copied")).to_be_visible()
                assert await page.evaluate("navigator.clipboard.readText()") == GOOD
                ok("search, history toggle (remembered), ID and markdown copy work")

                async with page.expect_download() as started:
                    await page.get_by_role("button", name="Download PDF").click()
                download = await started.value
                assert download.suggested_filename == "001-first-plan.pdf", download.suggested_filename
                pdf = Path(await download.path()).read_bytes()
                assert pdf.startswith(b"%PDF") and len(pdf) > 10_000
                if SHOTS:
                    await download.save_as(f"{SHOTS}/export.pdf")
                assert status("/api/renders/r_missing/pdf") == 404
                assert status(f"/api/renders/{r1['render_id']}/pdf", {"Origin": "https://evil.example"}) == 403
                ok("any render downloads as a PDF")

                hostile = await call(a, "render", session_id=s1, title="Hostile", markdown=HOSTILE)
                assert hostile["ok"], hostile
                await page.goto(hostile["url"])
                await expect(page.locator("article.doc .viz svg")).to_have_count(1)
                await page.wait_for_timeout(500)
                assert await page.evaluate("window.pwned === undefined")
                assert await page.locator("article.doc script, article.doc a[href^='javascript:'], .vega-actions").count() == 0
                # the remote image must be stopped by CSP, which Chrome logs
                assert any("example.com/pixel.png" in p and "Content Security Policy" in p for p in problems), problems
                problems[:] = [p for p in problems if "example.com/pixel.png" not in p]
                ok("raw HTML and scripts do not run; remote image blocked; chart menu stays off")

                await page.set_viewport_size({"width": 390, "height": 800})
                await page.goto(BASE + f"/s/{s1}/r/{r1['render_id']}")
                await expect(page.locator("article.doc .viz svg")).to_have_count(4)
                assert await page.evaluate("document.documentElement.scrollWidth") <= 390
                if SHOTS:
                    await page.screenshot(path=f"{SHOTS}/mobile.png")
                await page.get_by_role("button", name="Show or hide history").click()
                await page.get_by_role("dialog").get_by_role("button", name="Third plan").click()
                await expect(page.get_by_role("dialog")).to_have_count(0)
                await expect(page.locator(".doc-title")).to_have_text("Third plan")
                await page.get_by_role("button", name="Show or hide sessions").click()
                await page.get_by_role("dialog").get_by_role("button", name=re.compile("^Bug hunt")).click()
                await expect(page.get_by_role("dialog")).to_have_count(0)
                ok("narrow screen: no sideways scroll, both drawers work")
                await page.set_viewport_size({"width": 1440, "height": 900})

                await page.goto(BASE + f"/s/{s1}/r/r_missing")
                await expect(page.get_by_text("Render not found")).to_be_visible()
                problems[:] = [p for p in problems if "404" not in p]
                await page.goto(BASE + "/s/s_missing")
                await expect(page.get_by_text("Session not found")).to_be_visible()
                empty = (await call(a, "start_session", name="Empty one"))["session_id"]
                await page.goto(BASE + f"/s/{empty}")
                await expect(page.get_by_text("This session has not rendered anything")).to_be_visible()
                ok("unknown link and empty session states")

            assert not problems, problems
            assert not external or all("example.com/pixel.png" in u for u in external), external
            ok("no page errors, CSP violations or other external requests")

            count = len(get("/api/renders"))
            await page.goto(BASE + f"/s/{s1}")
            await expect(page.locator(".doc-title")).to_be_visible()  # loaded before we cut the server
            stop_server(server)
            await expect(page.get_by_text("Server disconnected. Reconnecting")).to_be_visible(timeout=10000)
            server = start_server(db)
            await expect(page.get_by_text("Server disconnected")).to_have_count(0, timeout=20000)
            assert len(get("/api/renders")) == count
            ok("history survives a restart; the page shows disconnect and reconnects")

            assert status("/api/sessions") == 200
            for path in ["/", "/api/sessions", "/api/renders", "/events", "/validate", "/mcp"]:
                for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}):
                    code = status(path, headers)
                    assert code in (403, 421), (path, headers, code)
            assert status("/assets/..%2Findex.html") == 404
            ok("foreign Host or Origin is refused on every route")
        finally:
            await browser.close()
            if server.poll() is None:
                stop_server(server)


async def empty_state(db: str):
    server = start_server(db)
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            page = await browser.new_page(viewport={"width": 1440, "height": 900})
            await page.goto(BASE)
            await expect(page.get_by_text(f"claude mcp add --transport http renderer {BASE}/mcp")).to_be_visible()
            if SHOTS:
                await page.screenshot(path=f"{SHOTS}/empty.png")
            await browser.close()
        ok("first-run state shows the connect command")
    finally:
        stop_server(server)


LONG = (
    "## Intro\n" + "".join(f"filler {i}\n" for i in range(1, 301)) + "## Options\n| a | b |\n|---|---|\n| token | 1 |\n\n"
    + fence("mermaid", "flowchart LR\n  A-->B") + "## Code\n```python\n# not a heading\n```\nsame\nsame"
)


async def editing_tools(db: str):
    """get_render, update_render, version history, and upgrading a database from the first release."""
    old = sqlite3.connect(db)
    old.executescript(
        "CREATE TABLE sessions(id TEXT PRIMARY KEY, name TEXT NOT NULL, agent TEXT, created_at TEXT NOT NULL);"
        "CREATE TABLE renders(id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id), number INTEGER NOT NULL,"
        " title TEXT NOT NULL, subtitle TEXT, section TEXT, markdown TEXT NOT NULL, created_at TEXT NOT NULL,"
        " UNIQUE(session_id, number));"
        "INSERT INTO sessions VALUES('s_old','Old session',NULL,'2026-01-01T00:00:00+00:00');"
        "INSERT INTO renders VALUES('r_old','s_old',1,'Old render',NULL,NULL,'kept text','2026-01-01T00:00:00+00:00');"
    )
    old.commit()
    old.close()
    server = start_server(db)
    try:
        async with Client(BASE + "/mcp") as client:
            kept = await call(client, "get_render", render_id="r_old")
            assert (kept["version"], kept["content"]) == (1, "1\tkept text"), kept
            sid = (await call(client, "start_session", name="Editing"))["session_id"]
            made = await call(client, "render", session_id=sid, title="Long doc", subtitle="sub", markdown=LONG)
            assert made["ok"] and (await call(client, "render", session_id="s_old", title="after upgrade", markdown="x"))["number"] == 2
            rid = made["render_id"]
            ok("a first-release database is upgraded and keeps its renders")

            read = lambda **kw: call(client, "get_render", render_id=rid, **kw)
            first = await read()
            assert first["content"].startswith("1\t## Intro\n2\tfiller 1\n") and "200\t" in first["content"]
            assert "201\t" not in first["content"] and "offset=201" in first["note"]
            part = await read(offset=302, limit=2)
            assert part["content"] == "302\t## Options\n303\t| a | b |", part
            found = await read(search="TOKEN")
            assert found["matching_lines"] == [305] and "302\t## Options" in found["content"]
            tree = (await read(outline=True))["content"]
            assert "302\t## Options" in tree and "307-310\tmermaid block" in tree and "not a heading" not in tree, tree
            assert not (await read(outline=True, search="a"))["ok"]
            assert not (await read(offset=9999))["ok"]
            assert not (await call(client, "get_render", render_id="r_nope"))["ok"]
            ok("get_render reads by default, line range, search and outline")

            edit = lambda **kw: call(client, "update_render", render_id=rid, **kw)
            change = lambda old, new, **kw: {"old_text": old, "new_text": new, **kw}
            for edits, expected in [
                ([change("nowhere", "x")], "not found"),
                ([change("same", "x")], "matched 2 times, at lines"),
                ([change("same", "same")], "are the same"),
                ([change("| token | 1 |", "| token | 2 |"), change("nowhere", "x")], "Edit 2"),
                ([change("A-->B", "A-->")], "Parse error"),
                ([change(LONG, "")], "empty"),
            ]:
                res = await edit(edits=edits)
                assert not res["ok"] and expected in res["errors"][0]["message"], (expected, res)
            assert not (await edit())["ok"] and not (await edit(title="Long doc"))["ok"]
            assert (await read())["version"] == 1 and db_markdown(rid) == LONG
            ok("a failing edit or broken result saves nothing")

            res = await edit(edits=[change("| token | 1 |", "| token | 2 |"), change("| token | 2 |", "| token | 3 |")])
            assert res["ok"] and res["version"] == 2 and res["url"] == made["url"], res
            assert "305\t| token | 3 |" in res["changed"] and "filler" not in res["changed"], res["changed"]
            res = await edit(edits=[change("same", "changed", replace_all=True)], title="Renamed", subtitle="")
            assert res["ok"] and res["version"] == 3, res
            res = await edit(edits=[change("filler 7\n", "")])  # delete
            assert res["ok"] and res["total_lines"] == LONG.count("\n"), res
            both = await asyncio.gather(edit(edits=[change("filler 8\n", "eight\n")]), edit(edits=[change("filler 9\n", "nine\n")]))
            assert sorted(r["version"] for r in both) == [5, 6], both
            assert "eight\nnine\n" in db_markdown(rid)
            now = await read()
            assert (now["title"], now["subtitle"], now["version"]) == ("Renamed", None, 6)
            one = get(f"/api/renders/{rid}?version=1")
            assert (one["markdown"], one["title"], one["subtitle"], one["latest_version"]) == (LONG, "Long doc", "sub", 6)
            assert "token | 3" in get(f"/api/renders/{rid}?version=2")["markdown"]
            for bad in ("7", "0", "abc"):
                assert status(f"/api/renders/{rid}?version={bad}") == 404, bad
            ok("update_render edits, deletes, handles concurrent updates and keeps every version")

            async with async_playwright() as pw:
                browser = await pw.chromium.launch()
                page = await browser.new_page(viewport={"width": 1440, "height": 900})
                problems = []
                page.on("pageerror", lambda e: problems.append(str(e)))
                await page.goto(made["url"])
                title = page.locator(".doc-title")
                await expect(title).to_have_text("Renamed")
                assert (await edit(title="Edited live"))["viewers"] == 1
                await expect(title).to_have_text("Edited live")
                await page.get_by_role("button", name="Version history").click()
                await page.get_by_role("menuitem", name="Version 1", exact=True).click()
                await expect(title).to_have_text("Long doc")
                await expect(page.get_by_text("Viewing version 1 of 7")).to_be_visible()
                async with page.expect_download() as started:
                    await page.get_by_role("button", name="Download PDF").click()
                assert (await started.value).suggested_filename == "001-long-doc-v1.pdf"
                if SHOTS:
                    await page.screenshot(path=f"{SHOTS}/versions.png")
                await page.get_by_role("button", name="Back to latest version").click()
                await expect(title).to_have_text("Edited live")
                assert not problems, problems
                await browser.close()
            ok("dashboard refreshes after an edit; old versions can be viewed and downloaded")
    finally:
        stop_server(server)


def db_markdown(render_id: str) -> str:
    return get(f"/api/renders/{render_id}")["markdown"]


async def descriptions(db: str):
    """What agents read must not be truncated, and its examples must actually render."""
    server = start_server(db)
    try:
        async with Client(BASE + "/mcp") as client:
            instructions = client.instructions
            tools = {t.name: t for t in await client.list_tools()}
            for text in [instructions, *(t.description for t in tools.values())]:
                assert text and len(text) <= 2048, len(text or "")
            text = tools["render"].description
            examples = re.findall(r"^```(?:mermaid|vega-lite)\n.*?^```$", text, re.M | re.S)
            callout = re.search(r"^> \[!.*\n> .*$", text, re.M)
            assert len(examples) == 2 and callout
            sid = (await call(client, "start_session", name="docs"))["session_id"]
            res = await call(client, "render", session_id=sid, title="examples",
                             markdown="\n\n".join([callout[0], *examples]))
            assert res["ok"], res
            types = re.search(r"```mermaid: (.*?)\. Keep", text, re.S)[1].replace("\n", " ").split(", ")
            starters = {
                "flowchart": "flowchart TD\n A-->B", "sequenceDiagram": "sequenceDiagram\n A->>B: hi",
                "stateDiagram-v2": "stateDiagram-v2\n [*] --> A", "erDiagram": "erDiagram\n A ||--o{ B : has",
                "classDiagram": "classDiagram\n class A", "mindmap": "mindmap\n  root\n    a",
                "gantt": "gantt\n dateFormat YYYY-MM-DD\n section s\n t :a, 2026-01-01, 3d",
                "pie": 'pie\n "a": 3\n "b": 4',
            }
            res = await call(client, "render", session_id=sid, title="types",
                             markdown="".join(fence("mermaid", starters[t]) for t in types))
            assert res["ok"], res
        for name, text in [("instructions", instructions), *((n, t.description) for n, t in tools.items())]:
            print(f"     {name}: {len(text)} characters")
        ok("descriptions fit the size limit; their examples and listed diagram types render")
    finally:
        stop_server(server)


async def validator_recovery(db: str):
    sys.path.insert(0, str(ROOT))
    import validator as module

    server = start_server(db)
    checker = module.Validator(BASE)
    try:
        assert await checker.validate("## hi") == []
        await checker._browser.close()  # as if Chromium crashed
        assert await checker.validate("## hi") == []

        limit, module.TIMEOUT_SECONDS = module.TIMEOUT_SECONDS, 0.01
        try:
            await checker.validate(GOOD)
            raise AssertionError("expected a timeout")
        except module.ValidationUnavailable as e:
            assert "longer than" in str(e)
        module.TIMEOUT_SECONDS = limit
        assert await checker.validate(GOOD) == []

        started = time.monotonic()
        assert await checker.validate((chart() + fence("mermaid", "flowchart LR\n A-->B")) * 15) == []
        ok(f"validator recovers after a crash and a timeout; 30 blocks took {time.monotonic() - started:.1f}s")
    finally:
        await checker.close()
        stop_server(server)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(empty_state(f"{tmp}/empty.db"))
        asyncio.run(main(f"{tmp}/test.db"))
        asyncio.run(editing_tools(f"{tmp}/editing.db"))
        asyncio.run(descriptions(f"{tmp}/descriptions.db"))
        asyncio.run(validator_recovery(f"{tmp}/recovery.db"))
    print("ALL PASSED")
