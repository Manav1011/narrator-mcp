"""Narration voice: sends text to the local pocket-tts server, re-encodes it with ffmpeg and caches it."""
import atexit
import functools
import hashlib
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import wave
from pathlib import Path

VOICE = "alba"  # the narration voice; fixed


def tts_url() -> str:
    return os.environ.get("TTS_URL", "http://localhost:8001/tts")


POCKET_TTS_BIN = os.environ.get(
    "POCKET_TTS_BIN",
    str(Path.home() / "Documents/speech-to-text-research/.venv/bin/pocket-tts"),
)


def start_voice_server() -> subprocess.Popen | None:
    """Start the pocket-tts server on TTS_URL's port unless something is already listening there."""
    from urllib.parse import urlparse

    parsed = urlparse(tts_url())
    if parsed.hostname not in ("localhost", "127.0.0.1"):
        return None  # a remote voice server is started by whoever runs it
    port = parsed.port or 80
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return None  # already running
    if not Path(POCKET_TTS_BIN).is_file():
        print(f"voice server not found at {POCKET_TTS_BIN}; narration audio will be unavailable", file=sys.stderr, flush=True)
        return None
    proc = subprocess.Popen([POCKET_TTS_BIN, "serve", "--port", str(port)])
    atexit.register(proc.terminate)
    deadline = time.monotonic() + 180  # the voice model takes a while to load
    while time.monotonic() < deadline and proc.poll() is None:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(1)
    else:
        print("voice server did not start; narration retries will keep trying", file=sys.stderr, flush=True)
    return proc


def spoken_text(say: str) -> str:
    """What the voice reads: identifiers and paths are split into words, the caption stays as written."""
    text = say.replace("`", "")
    text = text.replace("e.g.", "\x00eg\x00").replace("i.e.", "\x00ie\x00")  # protected abbreviations
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)  # camelCase
    text = re.sub(r"(?<=[A-Za-z])\.(?=[A-Za-z0-9])", " dot ", text)  # db.py, index.html
    text = text.replace("_", " ").replace("/", " slash ")
    text = text.replace("\x00eg\x00", "e.g.").replace("\x00ie\x00", "i.e.")
    return re.sub(r" {2,}", " ", text).strip()


def cache_path(audio_dir: Path, spoken: str) -> Path:
    key = hashlib.sha256(f"{VOICE}\0{spoken}".encode()).hexdigest()
    return audio_dir / f"{key}.wav"


def duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


@functools.lru_cache(maxsize=1024)  # a cached clip never changes
def pauses(path: Path) -> tuple[tuple[float, float], ...]:
    """The silences in a clip, as (start, end) seconds. The player uses them to time the captions. Blocking."""
    log = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "silencedetect=noise=-35dB:d=0.18",
         "-f", "null", "-"],
        check=True, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    ).stderr
    starts = [max(0.0, float(x)) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    return tuple(zip(starts, ends))


def _fetch(text: str) -> bytes:
    boundary = uuid.uuid4().hex
    body = b""
    for name, value in (("text", text), ("voice_url", VOICE)):
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        body += value.encode("utf-8") + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        tts_url(), data=body, method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=300) as res:
        return res.read()


def synthesize(spoken: str, audio_dir: Path) -> float:
    """Makes (or reuses) the WAV for this text and returns its duration in seconds. Blocking."""
    final = cache_path(audio_dir, spoken)
    if not final.is_file():
        audio_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        raw = _fetch(spoken)
        with tempfile.TemporaryDirectory(dir=audio_dir) as tmp:
            raw_path, out_path = Path(tmp) / "raw.wav", Path(tmp) / "out.wav"
            raw_path.write_bytes(raw)
            # re-encode: fixes the streamed header, 48 kHz mono, loudness normalised (same as explainer/pipeline/tts.ts)
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_path), "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                 "-ar", "48000", "-ac", "1", str(out_path)],
                check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=300,
            )
            os.replace(out_path, final)
    return duration(final)
