"""Runs the viewer's own render module in headless Chromium: to check content and to make PDFs."""
import asyncio

from playwright.async_api import Browser, async_playwright

TIMEOUT_SECONDS = 10
PDF_TIMEOUT_SECONDS = 30


class ValidationUnavailable(Exception):
    """Content could not be checked, so it must not be saved."""


class Validator:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self._playwright = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(4)

    async def _get_browser(self) -> Browser:
        async with self._lock:
            if not self._browser or not self._browser.is_connected():  # first use, or after a crash
                self._playwright = self._playwright or await async_playwright().start()
                self._browser = await self._playwright.chromium.launch()
            return self._browser

    async def _check(self, page, markdown: str) -> list[dict]:
        # module scripts run before "load", so window.validate exists once goto returns.
        # (wait_for_function polls with eval, which the page's CSP forbids.)
        await page.goto(self.base_url + "/validate", wait_until="load")
        return await page.evaluate("md => window.validate(md)", markdown)

    async def _print(self, page, query: str) -> bytes:
        await page.goto(f"{self.base_url}/print?{query}")
        await page.wait_for_selector("body[data-ready]")
        # one page as tall as the document; Chromium caps a PDF page at 200 inches (19200 px)
        # a few spare pixels so rounding never spills onto a second page
        height = await page.evaluate("document.documentElement.scrollHeight") + 24
        if height > 19200:  # too tall for one PDF page: A4 pages, the rest flows onto the next ones
            return await page.pdf(print_background=True, width="794px", height="1123px", prefer_css_page_size=False)
        return await page.pdf(print_background=True, width="794px", height=f"{height}px", prefer_css_page_size=False)

    async def _in_page(self, job, argument, timeout: float, **context_options):
        """Runs one job in a fresh, local-only page."""

        async def guard(route):
            if route.request.url.startswith(self.base_url + "/"):
                await route.continue_()
            else:
                await route.abort()

        async def run(context):
            await context.route("**/*", guard)
            return await job(await context.new_page(), argument)

        async with self._slots:
            context = None
            try:
                browser = await self._get_browser()
                context = await browser.new_context(service_workers="block", **context_options)
                return await asyncio.wait_for(run(context), timeout)
            except asyncio.TimeoutError:
                # a stuck page can hang the whole browser, so start over next time
                await self._discard()
                context = None
                raise ValidationUnavailable(f"The browser took longer than {timeout} seconds.")
            except Exception as e:
                await self._discard()
                context = None
                raise ValidationUnavailable(f"The headless browser failed: {str(e)[:500]}")
            finally:
                if context:
                    await context.close()

    async def validate(self, markdown: str) -> list[dict]:
        return await self._in_page(self._check, markdown, TIMEOUT_SECONDS)

    async def print_pdf(self, query: str) -> bytes:
        """query is what the print page reads: a narration, or one of its markdown cards."""
        return await self._in_page(self._print, query, PDF_TIMEOUT_SECONDS,
                                   viewport={"width": 794, "height": 1123})

    async def _discard(self):
        browser, self._browser = self._browser, None
        if browser:
            try:
                await asyncio.wait_for(browser.close(), 3)
            except Exception:
                pass

    async def close(self):
        await self._discard()
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None
