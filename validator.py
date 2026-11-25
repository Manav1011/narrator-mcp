"""Runs the viewer's own render module in headless Chromium to check content."""
import asyncio

from playwright.async_api import Browser, async_playwright

TIMEOUT_SECONDS = 10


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

    async def _run(self, context, markdown: str) -> list[dict]:
        async def guard(route):
            if route.request.url.startswith(self.base_url + "/"):
                await route.continue_()
            else:
                await route.abort()

        await context.route("**/*", guard)
        page = await context.new_page()
        # module scripts run before "load", so window.validate exists once goto returns.
        # (wait_for_function polls with eval, which the page's CSP forbids.)
        await page.goto(self.base_url + "/validate", wait_until="load")
        return await page.evaluate("md => window.validate(md)", markdown)

    async def validate(self, markdown: str) -> list[dict]:
        async with self._slots:
            context = None
            try:
                browser = await self._get_browser()
                context = await browser.new_context(service_workers="block")
                return await asyncio.wait_for(self._run(context, markdown), TIMEOUT_SECONDS)
            except asyncio.TimeoutError:
                # a stuck page can hang the whole browser, so start over next time
                await self._discard()
                context = None
                raise ValidationUnavailable(f"Validation took longer than {TIMEOUT_SECONDS} seconds.")
            except Exception as e:
                await self._discard()
                context = None
                raise ValidationUnavailable(f"The validator browser failed: {str(e)[:500]}")
            finally:
                if context:
                    await context.close()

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
