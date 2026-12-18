"""Narrator TTS via Gemini Flash TTS (Google AI Studio API key).

Server-side wrapper called by /tts in gm-display-app.py. Reads the API key
from GM_TTS_KEY env var → GEMINI_API_KEY env var → ~/.config/open-tabletop-gm/tts.key
(in that order). Returns None on any failure so the caller can silently
degrade to text-only narration.

stdlib only — no requests, no google-cloud-sdk, no dependencies.
Setup walkthrough: docs/SKILL-tts.md.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

# ── Configuration ───────────────────────────────────────────────────────────

GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"
GEMINI_TTS_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_TTS_MODEL}:generateContent"
)

KEY_FILE = Path.home() / ".config" / "open-tabletop-gm" / "tts.key"

# Curated 9-voice catalog. The full Gemini API exposes 30 voices; this set
# is held to keep the per-block dropdown scannable. Extend VALID_VOICES and
# the matching arrays in display/templates/index.html if you want the full
# catalog.
VALID_VOICES = frozenset({
    # Male
    "Charon", "Enceladus", "Fenrir", "Umbriel",
    # Female
    "Aoede", "Gacrux", "Kore", "Vindemiatrix", "Zephyr",
})
DEFAULT_VOICE = "Enceladus"

# Gemini Flash TTS responses degrade in latency past this point and may
# truncate. Bigger blocks should be chunked by the caller; the GM display
# narration path naturally chunks at block flush.
MAX_TEXT_CHARS = 2000

DEFAULT_TIMEOUT = 30.0

# On-disk clip cache. Replaying a block, a second device pressing play on the
# same block, or auto-narrate re-reading it after a reload would otherwise pay
# for the same synthesis again. Keyed on (model, voice, text) so a different
# voice or model never serves a stale clip. Bounded: once the directory passes
# CACHE_MAX_BYTES, least-recently-used clips are deleted. GM_TTS_CACHE_MB=0
# turns it off.
CACHE_DIR_DEFAULT = Path.home() / ".cache" / "open-tabletop-gm" / "tts"
CACHE_MAX_BYTES_DEFAULT = 200 * 1024 * 1024


# ── Key resolution ──────────────────────────────────────────────────────────

def _get_api_key() -> Optional[str]:
    """Resolve the Gemini API key. Env vars take precedence over the key file."""
    for env in ("GM_TTS_KEY", "GEMINI_API_KEY"):
        v = os.environ.get(env)
        if v and v.strip():
            return v.strip()
    if KEY_FILE.exists():
        try:
            return KEY_FILE.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None
    return None


def key_source() -> str:
    """Return a human description of where the key came from, for diagnostics."""
    for env in ("GM_TTS_KEY", "GEMINI_API_KEY"):
        v = os.environ.get(env)
        if v and v.strip():
            return f"env:{env}"
    if KEY_FILE.exists() and KEY_FILE.read_text(encoding="utf-8").strip():
        return f"file:{KEY_FILE}"
    return "unset"


# ── Synthesis ───────────────────────────────────────────────────────────────

# ── Clip cache ──────────────────────────────────────────────────────────────

def cache_dir() -> Path:
    raw = os.environ.get("GM_TTS_CACHE_DIR", "").strip()
    return Path(raw).expanduser() if raw else CACHE_DIR_DEFAULT


def cache_max_bytes() -> int:
    raw = os.environ.get("GM_TTS_CACHE_MB", "").strip()
    if not raw:
        return CACHE_MAX_BYTES_DEFAULT
    try:
        return max(0, int(float(raw) * 1024 * 1024))
    except ValueError:
        return CACHE_MAX_BYTES_DEFAULT


def cache_key(text: str, voice: str, model: str = GEMINI_TTS_MODEL) -> str:
    h = hashlib.sha256()
    for part in (model, voice, text):
        h.update(part.encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def cache_get(text: str, voice: str) -> Optional[bytes]:
    if cache_max_bytes() <= 0:
        return None
    path = cache_dir() / f"{cache_key(text, voice)}.pcm"
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not data:
        return None
    try:
        os.utime(path, None)       # mark recently used for eviction
    except OSError:
        pass
    return data


def cache_put(text: str, voice: str, pcm: bytes) -> None:
    limit = cache_max_bytes()
    if limit <= 0 or not pcm or len(pcm) > limit:
        return
    d = cache_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{cache_key(text, voice)}.pcm"
        tmp = path.with_suffix(f".tmp{os.getpid()}")
        tmp.write_bytes(pcm)
        os.replace(tmp, path)       # never leave a half-written clip
        _cache_evict(d, limit)
    except OSError:
        pass                        # a cache that cannot write is just a miss


def _cache_evict(d: Path, limit: int) -> None:
    clips = []
    for f in d.glob("*.pcm"):
        try:
            st = f.stat()
        except OSError:
            continue
        clips.append((st.st_mtime, st.st_size, f))
    total = sum(size for _, size, _ in clips)
    for _, size, f in sorted(clips, key=lambda c: c[0]):
        if total <= limit:
            break
        try:
            f.unlink()
            total -= size
        except OSError:
            pass


def synthesize_cached(text: str, voice: str = DEFAULT_VOICE,
                      timeout: float = DEFAULT_TIMEOUT) -> tuple:
    """Return (pcm, from_cache). Raises TtsError like synthesize_strict."""
    text = (text or "").strip()[:MAX_TEXT_CHARS]
    if voice not in VALID_VOICES:
        voice = DEFAULT_VOICE
    hit = cache_get(text, voice)
    if hit is not None:
        return hit, True
    pcm = synthesize_strict(text, voice, timeout)
    cache_put(text, voice, pcm)
    return pcm, False


class TtsError(Exception):
    """Raised by synthesize_strict; caught by synthesize to fail silently."""


def _as_pcm(audio: bytes) -> bytes:
    """Raw L16 PCM from what the API returned.

    The 2.5 preview model returned bare PCM; the 3.8 models return a complete
    WAV file on unary requests. The player and the clip cache both expect
    bare 24 kHz mono 16-bit PCM, so a WAV is unwrapped to its data chunk and
    any other format is refused rather than played as noise.
    """
    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        return audio
    pos, fmt_ok = 12, False
    while pos + 8 <= len(audio):
        cid = audio[pos:pos + 4]
        size = int.from_bytes(audio[pos + 4:pos + 8], "little")
        body = audio[pos + 8:pos + 8 + size]
        if cid == b"fmt ":
            fmt, channels = (int.from_bytes(body[i:i + 2], "little") for i in (0, 2))
            rate = int.from_bytes(body[4:8], "little")
            bits = int.from_bytes(body[14:16], "little")
            if (fmt, channels, rate, bits) != (1, 1, 24000, 16):
                raise TtsError(f"unexpected wav format {fmt}/{channels}ch/{rate}Hz/{bits}bit")
            fmt_ok = True
        elif cid == b"data":
            if not fmt_ok:
                raise TtsError("wav data before fmt")
            return body
        pos += 8 + size + (size & 1)
    raise TtsError("wav without a data chunk")


def synthesize_strict(
    text: str,
    voice: str = DEFAULT_VOICE,
    timeout: float = DEFAULT_TIMEOUT,
) -> bytes:
    """Call Gemini Flash TTS and return raw L16 PCM bytes (24 kHz mono).

    Raises TtsError for any failure. Use synthesize() for the silent-fail path.
    """
    key = _get_api_key()
    if not key:
        raise TtsError("no api key configured")

    text = (text or "").strip()
    if not text:
        raise TtsError("empty text")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]

    if voice not in VALID_VOICES:
        voice = DEFAULT_VOICE

    body = {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {"voiceName": voice}
                }
            },
        },
    }
    body_bytes = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(
        GEMINI_TTS_URL,
        data=body_bytes,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # The key goes in a header, not in the URL as ?key=: URLs are written to
    # proxy and server access logs and show up in error reports, while
    # request headers normally are not logged. Unredirected, because urllib
    # copies ordinary headers to wherever a 30x redirect points.
    req.add_unredirected_header("x-goog-api-key", key)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                raise TtsError(f"http {resp.status}")
            raw = resp.read()
    except urllib.error.HTTPError as e:
        snippet = ""
        try:
            snippet = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        raise TtsError(f"http {e.code}: {snippet}") from e
    except urllib.error.URLError as e:
        raise TtsError(f"network: {e.reason}") from e
    except Exception as e:
        raise TtsError(f"unexpected: {e}") from e

    try:
        data = json.loads(raw)
        b64 = data["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
        raise TtsError(f"bad response shape: {e}") from e

    try:
        pcm = _as_pcm(base64.b64decode(b64))
    except TtsError:
        raise
    except Exception as e:
        raise TtsError(f"bad base64: {e}") from e

    if not pcm:
        raise TtsError("empty pcm payload")
    return pcm


def synthesize(text: str, voice: str = DEFAULT_VOICE) -> Optional[bytes]:
    """Silent-fail wrapper. Returns L16 PCM bytes or None on any failure."""
    try:
        return synthesize_strict(text, voice)
    except TtsError:
        return None


# ── CLI for verification ────────────────────────────────────────────────────

def _cli() -> int:
    import argparse
    import sys

    p = argparse.ArgumentParser(
        description="Verify Gemini Flash TTS setup for the GM display companion.",
    )
    p.add_argument(
        "--test", action="store_true",
        help="Check key source + run a synthesis call. Writes nothing.",
    )
    p.add_argument(
        "--speak", action="store_true",
        help="Also play the synthesized audio via afplay (macOS).",
    )
    p.add_argument(
        "--text", default="Hello, narrator voice test. The torchlit hall awaits.",
        help="Override the default test phrase.",
    )
    p.add_argument(
        "--voice", default=DEFAULT_VOICE,
        help=f"Voice name (default: {DEFAULT_VOICE}). Valid: {sorted(VALID_VOICES)}",
    )
    args = p.parse_args()

    if not args.test:
        p.print_help()
        return 0

    src = key_source()
    print(f"API key source: {src}")
    if src == "unset":
        print("  → no key found. See docs/SKILL-tts.md to configure one.")
        return 2

    print(f"Model: {GEMINI_TTS_MODEL}")
    print(f"Voice: {args.voice}")
    print(f"Text:  {args.text!r}")
    print("Calling Gemini Flash TTS…")
    try:
        pcm = synthesize_strict(args.text, args.voice)
    except TtsError as e:
        print(f"  FAIL: {e}")
        return 1

    print(f"  OK — received {len(pcm)} bytes of L16 PCM (24 kHz mono).")

    if args.speak:
        import struct
        import subprocess
        import tempfile

        sample_rate = 24000
        byte_rate = sample_rate * 2
        wav_header = (
            b"RIFF"
            + struct.pack("<I", 36 + len(pcm))
            + b"WAVE"
            + b"fmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, byte_rate, 2, 16)
            + b"data"
            + struct.pack("<I", len(pcm))
        )
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_header + pcm)
            wav_path = f.name
        print(f"  Playing via afplay: {wav_path}")
        try:
            subprocess.run(["afplay", wav_path], check=False)
        except FileNotFoundError:
            print("  (afplay not found — non-macOS? PCM file kept at the path above.)")
            return 0
        os.unlink(wav_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
