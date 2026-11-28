"""Makes an MP4 of a narration: screenshots of the video page, timed to the voice clips, joined by ffmpeg."""
import asyncio
import subprocess
import tempfile
import wave
from pathlib import Path

from playwright.async_api import async_playwright

FPS = 15
SCROLL_FRAMES = 6  # a scroll inside one point takes 0.4 s
GAP_SECONDS = 0.4  # a breath between points
CARD_PAGE_SECONDS = 4.0  # a long card gets at least this long per screen, however short its voice is
CODE_PAGE_SECONDS = 2.0  # the same for the last screens of a tall block of code
RATE = 48000  # what tts.synthesize writes: 48 kHz mono 16-bit


class VideoError(Exception):
    pass


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def timeline(shots: list[dict], tops: list[list[int]], clip: float, page_seconds: float) -> tuple[list[tuple], int]:
    """For one point: [(first frame, shot, scroll top)] in order, and how many frames the point lasts.

    A shot is one subtitle. Shots in a row about the same lines (all of a card, a block without parts, or one
    part) form a run, and the run's screens are read once, top to bottom, while its subtitles change.
    tops[i] are the scroll positions that show what shot i talks about.
    """
    runs = [i for i, shot in enumerate(shots) if i == 0 or shot["part"] != shots[i - 1]["part"]]
    events, length = [], clip + GAP_SECONDS
    for n, first in enumerate(runs):
        after = runs[n + 1] if n + 1 < len(runs) else len(shots)
        start, pages = shots[first]["at"], tops[first]
        end = shots[after]["at"] if after < len(shots) else clip
        if after == len(shots) and len(pages) > 1:  # silence may be added at the end, never inside the voice
            end = max(end, start + len(pages) * page_seconds)
            length = max(length, end + GAP_SECONDS)
        turns = [start + (end - start) * k / len(pages) for k in range(len(pages))]
        for at in sorted({*turns, *(shots[i]["at"] for i in range(first, after))}):
            shot = max(i for i in range(first, after) if shots[i]["at"] <= at)
            events.append((at, shot, pages[max(k for k, turn in enumerate(turns) if turn <= at)]))
    return [(round(at * FPS), shot, top) for at, shot, top in events], round(length * FPS)


def frames(events: list[tuple], total: int) -> list[tuple]:
    """[(shot, scroll top, frame count)] covering exactly `total` frames, with eased steps between positions."""
    out, previous = [], None
    for n, (start, shot, top) in enumerate(events):
        count = (events[n + 1][0] if n + 1 < len(events) else total) - start
        if count <= 0:
            continue
        if previous is not None and previous != top:
            moving = min(SCROLL_FRAMES, count - 1)
            for step in range(1, moving + 1):
                out.append((shot, round(previous + (top - previous) * ease(step / (moving + 1))), 1))
            count -= moving
        out.append((shot, top, count))
        previous = top
    return out


def read_clip(path: Path) -> bytes:
    with wave.open(str(path), "rb") as clip:
        if (clip.getframerate(), clip.getnchannels(), clip.getsampwidth()) != (RATE, 1, 2):
            raise VideoError(f"unexpected audio format in {path.name}")
        return clip.readframes(clip.getnframes())


async def export(base_url: str, nid: str, theme: str, audio_path, out: Path, progress) -> None:
    """audio_path(step id) gives the step's voice clip or None. progress(0..1) is called as work goes on."""
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        folder = Path(tmp)
        listing, total_frames = [], 0
        with wave.open(str(folder / "voice.wav"), "wb") as voice:
            voice.setnchannels(1)
            voice.setsampwidth(2)
            voice.setframerate(RATE)
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch()
                try:
                    context = await browser.new_context(
                        viewport={"width": 1280, "height": 720}, device_scale_factor=1.5, service_workers="block")

                    async def guard(route):  # the page may only talk to this server
                        if route.request.url.startswith(base_url + "/"):
                            await route.continue_()
                        else:
                            await route.abort()

                    await context.route("**/*", guard)
                    page = await context.new_page()
                    await page.goto(f"{base_url}/video?id={nid}&theme={theme}")
                    await page.wait_for_selector("body[data-ready]", timeout=60_000)
                    plan = await page.evaluate("() => window.videoPlan()")
                    shown = 0
                    for index, point in enumerate(plan):
                        path = audio_path(point["id"])
                        if path is None:
                            raise VideoError(f"the voice for point {index + 1} is not ready")
                        clip = read_clip(path)
                        show = "([step, shot]) => window.videoShow(step, shot)"
                        tops = [await page.evaluate(show, [index, i]) for i in range(len(point["shots"]))]
                        events, length = timeline(point["shots"], tops, len(clip) / 2 / RATE,
                                                 CARD_PAGE_SECONDS if point["card"] else CODE_PAGE_SECONDS)
                        current, taken = None, {}
                        for shot, top, count in frames(events, length):
                            if (shot, top) not in taken:
                                if shot != current:
                                    await page.evaluate(show, [index, shot])
                                    current = shot
                                await page.evaluate("top => window.videoScroll(top)", top)
                                taken[shot, top] = f"{shown:06d}.png"
                                await page.screenshot(path=str(folder / taken[shot, top]))
                                shown += 1
                            listing.append((taken[shot, top], count))
                        # the picture and the sound of a point are exactly the same length, so they never drift
                        wanted = length * RATE // FPS * 2
                        voice.writeframes(clip[:wanted] + bytes(max(0, wanted - len(clip))))
                        total_frames += length
                        progress(0.85 * (index + 1) / len(plan))
                finally:
                    await browser.close()
        lines = [f"file '{name}'\nduration {count / FPS:.6f}\n" for name, count in listing]
        lines.append(f"file '{listing[-1][0]}'\n")  # the concat reader drops the last duration without this
        (folder / "frames.txt").write_text("".join(lines))
        command = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", "frames.txt",
                   "-i", "voice.wav", "-vf", f"fps={FPS},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "20", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                   "-t", f"{total_frames / FPS:.6f}", "video.mp4"]
        done = await asyncio.to_thread(
            subprocess.run, command, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1800)
        if done.returncode != 0:
            raise VideoError(f"ffmpeg failed: {done.stderr[-500:]}")
        (folder / "video.mp4").replace(out)
        progress(1.0)
