import math
import os
import platform
import struct
import threading
import time

try:
    import winsound
except Exception:
    winsound = None

_LOCK = threading.Lock()
_WAV_CACHE = {}
_LAST_PLAY_TS = 0.0
_SAMPLE_RATE = 22050


def _is_sfx_enabled() -> bool:
    if platform.system() != "Windows" or winsound is None:
        return False
    raw = os.getenv("JARVIS_UI_SFX")
    if raw is not None and raw.strip():
        return raw.strip().lower() in ("1", "true", "yes", "on", "enabled")
    try:
        from core.brain.config import JARVIS_UI_SFX
        return bool(JARVIS_UI_SFX)
    except Exception:
        return True


def _pack_pcm_wav(samples) -> bytes:
    n = len(samples)
    clamped = [max(-32767, min(32767, int(s * 32767.0))) for s in samples]
    pcm = struct.pack(f"<{n}h", *clamped)
    data_size = len(pcm)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        _SAMPLE_RATE,
        _SAMPLE_RATE * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + pcm


def _build_engage_wav() -> bytes:
    dur = 0.048
    n = int(_SAMPLE_RATE * dur)
    samples = []
    for i in range(n):
        t = i / float(_SAMPLE_RATE)
        p = i / float(max(1, n - 1))
        env = math.sin(min(1.0, p / 0.18) * math.pi * 0.5) * math.exp(-p * 4.4)
        freq = 390.0 + 190.0 * p
        val = (
            math.sin(2.0 * math.pi * freq * t) * 0.72
            + math.sin(2.0 * math.pi * (freq * 2.0) * t) * 0.28
        )
        samples.append(val * env * 0.14)
    return _pack_pcm_wav(samples)


def _build_tap_wav() -> bytes:
    dur = 0.024
    n = int(_SAMPLE_RATE * dur)
    samples = []
    for i in range(n):
        t = i / float(_SAMPLE_RATE)
        p = i / float(max(1, n - 1))
        env = math.sin(min(1.0, p / 0.08) * math.pi * 0.5) * math.exp(-p * 7.2)
        val = (
            math.sin(2.0 * math.pi * 1180.0 * t) * 0.52
            + math.sin(2.0 * math.pi * 440.0 * t) * 0.48
        )
        samples.append(val * env * 0.17)
    return _pack_pcm_wav(samples)


def _build_brake_wav() -> bytes:
    dur = 0.118
    n = int(_SAMPLE_RATE * dur)
    samples = []
    for i in range(n):
        t = i / float(_SAMPLE_RATE)
        val = 0.0
        if t < 0.038:
            p = t / 0.038
            env = math.sin(min(1.0, p / 0.15) * math.pi * 0.5) * math.exp(-p * 5.2)
            val = math.sin(2.0 * math.pi * 340.0 * t) * env * 0.17
        elif t >= 0.068:
            lt = t - 0.068
            p = min(1.0, lt / 0.050)
            env = math.sin(min(1.0, p / 0.15) * math.pi * 0.5) * math.exp(-p * 4.6)
            val = math.sin(2.0 * math.pi * 265.0 * lt) * env * 0.18
        samples.append(val)
    return _pack_pcm_wav(samples)


def _build_resolve_wav() -> bytes:
    dur = 0.125
    n = int(_SAMPLE_RATE * dur)
    samples = []
    for i in range(n):
        t = i / float(_SAMPLE_RATE)
        val = 0.0
        if t < 0.068:
            p1 = t / 0.068
            e1 = math.sin(min(1.0, p1 / 0.14) * math.pi * 0.5) * math.exp(-p1 * 4.8)
            val += math.sin(2.0 * math.pi * 523.25 * t) * e1 * 0.11
        if t >= 0.036:
            lt = t - 0.036
            p2 = min(1.0, lt / 0.089)
            e2 = math.sin(min(1.0, p2 / 0.14) * math.pi * 0.5) * math.exp(-p2 * 4.2)
            val += (
                math.sin(2.0 * math.pi * 659.25 * lt) * 0.78
                + math.sin(2.0 * math.pi * 1318.5 * lt) * 0.22
            ) * e2 * 0.13
        samples.append(val)
    return _pack_pcm_wav(samples)


def _build_wake_wav() -> bytes:
    dur = 0.095
    n = int(_SAMPLE_RATE * dur)
    samples = []
    for i in range(n):
        t = i / float(_SAMPLE_RATE)
        val = 0.0
        if t < 0.052:
            p1 = t / 0.052
            e1 = math.sin(min(1.0, p1 / 0.14) * math.pi * 0.5) * math.exp(-p1 * 4.5)
            val += math.sin(2.0 * math.pi * 587.33 * t) * e1 * 0.12
        if t >= 0.028:
            lt = t - 0.028
            p2 = min(1.0, lt / 0.067)
            e2 = math.sin(min(1.0, p2 / 0.14) * math.pi * 0.5) * math.exp(-p2 * 4.2)
            val += (
                math.sin(2.0 * math.pi * 880.0 * lt) * 0.76
                + math.sin(2.0 * math.pi * 1760.0 * lt) * 0.24
            ) * e2 * 0.14
        samples.append(val)
    return _pack_pcm_wav(samples)


def _build_followup_wav() -> bytes:
    dur = 0.046
    n = int(_SAMPLE_RATE * dur)
    samples = []
    for i in range(n):
        t = i / float(_SAMPLE_RATE)
        p = i / float(max(1, n - 1))
        env = math.sin(min(1.0, p / 0.16) * math.pi * 0.5) * math.exp(-p * 5.2)
        freq = 540.0 + 140.0 * p
        val = math.sin(2.0 * math.pi * freq * t) * env * 0.085
        samples.append(val)
    return _pack_pcm_wav(samples)


_BUILDERS = {
    "engage": _build_engage_wav,
    "tap": _build_tap_wav,
    "brake": _build_brake_wav,
    "resolve": _build_resolve_wav,
    "wake": _build_wake_wav,
    "followup": _build_followup_wav,
}


def _get_wav_bytes(cue: str):
    wav = _WAV_CACHE.get(cue)
    if wav is not None:
        return wav
    builder = _BUILDERS.get(cue)
    if builder is None:
        return None
    wav = builder()
    _WAV_CACHE[cue] = wav
    return wav


def play_ui_sfx(cue: str) -> None:
    global _LAST_PLAY_TS
    if not _is_sfx_enabled():
        return
    name = str(cue or "").strip().lower()
    if name not in _BUILDERS:
        return
    now = time.monotonic()
    with _LOCK:
        if name not in ("brake", "wake") and (now - _LAST_PLAY_TS) < 0.045:
            return
        wav = _get_wav_bytes(name)
        if not wav:
            return
        _LAST_PLAY_TS = now
    try:
        winsound.PlaySound(
            wav,
            winsound.SND_MEMORY | winsound.SND_ASYNC | winsound.SND_NODEFAULT,
        )
    except Exception:
        pass
