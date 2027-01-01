import asyncio
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ["DEEPGRAM_TTS_PREWARM_ENABLED"] = "false"

import pytest

from core.brain import config
from core.voice import tts, tts_engines


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class _FakeOutputStream:
    def __init__(self, write_delay_s: float = 0.0):
        self.write_delay_s = float(write_delay_s)
        self.chunks = []
        self.closed = False
        self.stopped = False

    def write(self, data: bytes):
        if self.write_delay_s > 0.0:
            time.sleep(self.write_delay_s)
        self.chunks.append(bytes(data))

    def stop_stream(self):
        self.stopped = True

    def close(self):
        self.closed = True


class _FakePyAudioModule:
    paInt16 = 8

    def __init__(self, write_delay_s: float = 0.0):
        self.write_delay_s = float(write_delay_s)
        self.opened_streams = []
        self.open_kwargs = []
        self.terminated = 0

    def PyAudio(self):
        parent = self

        class _Instance:
            def open(self_inner, **kwargs):
                stream = _FakeOutputStream(write_delay_s=parent.write_delay_s)
                parent.opened_streams.append(stream)
                parent.open_kwargs.append(dict(kwargs))
                return stream

            def terminate(self_inner):
                parent.terminated += 1

        return _Instance()


class _FakeHttpError(Exception):
    def __init__(self, status_code: int, message: str = ""):
        self.status_code = int(status_code)
        super().__init__(message or f"HTTP {status_code}")


class _FakeWs:
    def __init__(self, responder=None):
        self.responder = responder
        self.sent = []
        self.closed = False
        self.ping_count = 0
        self._incoming = asyncio.Queue()

    async def send(self, payload: str):
        self.sent.append(payload)
        if callable(self.responder):
            await self.responder(self, payload)

    async def push(self, item):
        await self._incoming.put(item)

    async def ping(self):
        self.ping_count += 1
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        return fut

    async def close(self):
        if not self.closed:
            self.closed = True
            await self._incoming.put(None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        item = await self._incoming.get()
        if item is None:
            raise StopAsyncIteration
        return item


def test_no_sarvam_or_google_tts_leftovers():
    target_files = [
        PROJECT_ROOT / "core" / "voice" / "tts.py",
        PROJECT_ROOT / "core" / "voice" / "tts_engines.py",
        PROJECT_ROOT / "core" / "brain" / "config.py",
        PROJECT_ROOT / ".env.example",
        PROJECT_ROOT / "install.ps1",
    ]
    forbidden = (
        "sarvam",
        "bulbul:v4",
        "aditya_hi_conversational",
        "translate.googleapis.com",
        "tts_api_key",
        "tts_endpoint",
    )
    for path in target_files:
        assert path.exists(), f"Missing expected file: {path}"
        content = path.read_text(encoding="utf-8", errors="ignore").lower()
        for token in forbidden:
            assert token not in content, f"Stale token '{token}' found in {path.name}"


def test_config_exports_and_bounds():
    assert isinstance(config.DEEPGRAM_TTS_MODEL, str) and len(config.DEEPGRAM_TTS_MODEL) > 0
    assert config.DEEPGRAM_TTS_SAMPLE_RATE in (8000, 16000, 24000, 32000, 48000)
    assert 0.70 <= config.DEEPGRAM_TTS_SPEED <= 1.30
    assert -2 <= config.DEEPGRAM_TTS_EXPRESSIVITY <= 2
    assert isinstance(config.DEEPGRAM_TTS_DYNAMIC_SPEED_ENABLED, bool)
    assert isinstance(config.EDGE_TTS_VOICE, str) and len(config.EDGE_TTS_VOICE) > 0


def test_text_cleaning_emotion_and_pronunciation():
    emo, body = tts._extract_leading_emotion("[cheerful] नमस्ते, boss! Check main.py on 127.0.0.1:8000")
    assert emo == "cheerful"
    assert body == "नमस्ते, boss! Check main.py on 127.0.0.1:8000"

    display = tts._clean_display_text("**Hello** `main.py`... [ignore] 🚀 https://example.com")
    assert "main.py..." in display
    assert "ignore" not in display
    assert "🚀" not in display

    sentences = tts.smart_split_into_sentences("System पूरी तरह live है। अब सब smooth चल रहा है।")
    assert len(sentences) == 2

    spoken = tts.clean_text_for_speech("Press Ctrl+Shift+C on main.py — 127.0.0.1:8000 (250ms, 4GB)")
    assert "control shift C" in spoken
    assert "main dot pie - localhost port 8000" in spoken
    assert "250 milliseconds" in spoken
    assert "4 G B" in spoken


def test_context_pacing_controller_profiles():
    locked_ctrl = tts_engines.ContextPacingController(
        model_name="flux-vikram-hi",
        base_speed=1.0,
        base_expressivity=0,
        enabled=True,
        dynamic_speed=False,
    )
    locked_ctrl.update_context(user_text="Bhai jaldi batao system live hai?")
    locked_prof = locked_ctrl.compute_turn_profile(emotion="excited", text="Haan live hai.")
    assert locked_prof["speed"] == 1.0
    assert locked_prof["edge_rate"] == "+20%"

    dyn_ctrl = tts_engines.ContextPacingController(
        model_name="flux-vikram-hi",
        base_speed=1.0,
        base_expressivity=0,
        enabled=True,
        dynamic_speed=True,
    )
    dyn_ctrl.update_context(user_text="Bhai jaldi batao system live hai?")
    urgent_prof = dyn_ctrl.compute_turn_profile(emotion="excited", text="Haan live hai.")
    assert 1.05 <= urgent_prof["speed"] <= 1.15
    assert urgent_prof["emotion"] == "excited"

    dyn_ctrl.update_context(user_text="Please explain this crash step by step in detail")
    calm_prof = dyn_ctrl.compute_turn_profile(emotion="sad", text=" ".join(["word"] * 70))
    assert 0.85 <= calm_prof["speed"] <= 0.90
    assert calm_prof["edge_rate"] == "+5%"

    dyn_ctrl.record_assistant_turn("Sab theek ho jayega.", mood="reassuring")
    follow_prof = dyn_ctrl.compute_turn_profile(text="Agla step dekhte hain ab aage chal ke.")
    assert follow_prof["emotion"] == "reassuring"

    disabled = tts_engines.ContextPacingController(model_name="flux-vikram-hi", base_speed=1.0, enabled=False)
    flat_prof = disabled.compute_turn_profile(emotion="excited", text="Short.", context="jaldi fast")
    assert flat_prof["speed"] == 1.0


def test_pcm_player_48k_prebuffer_lead_in_offset_and_barge_in(monkeypatch):
    fake_pa = _FakePyAudioModule(write_delay_s=0.0)
    monkeypatch.setattr(tts_engines, "pyaudio", fake_pa)

    player = tts_engines.PcmStreamPlayer(sample_rate=48000, prebuffer_ms=40)
    try:
        assert player.available
        assert player.prepare()
        assert fake_pa.open_kwargs[0]["frames_per_buffer"] == 4096
        assert fake_pa.open_kwargs[0]["rate"] == 48000
        assert len(fake_pa.opened_streams[0].chunks) == 1
        assert len(fake_pa.opened_streams[0].chunks[0]) == 3840
        assert player.get_session_played_ms() == 0

        play_timestamps = []
        player.begin_generation(1)
        for idx in range(3):
            cb = (lambda ts: play_timestamps.append(ts)) if idx == 0 else None
            player.enqueue_pcm(1, b"\x01\x00" * 2400, track_session_offset=True, on_play=cb)
        done_1 = player.mark_turn_end(1)
        assert done_1.wait(timeout=2.0)
        assert len(play_timestamps) == 1
        assert player.get_session_played_ms() == 150

        player.begin_generation(2)
        player.enqueue_pcm(2, b"\x02\x00" * 4800, track_session_offset=False)
        done_2 = player.mark_turn_end(2)
        assert done_2.wait(timeout=2.0)
        assert player.get_session_played_ms() == 150

        fake_pa.opened_streams[-1].write_delay_s = 0.03
        player.begin_generation(3)
        for _ in range(12):
            player.enqueue_pcm(3, b"\x03\x00" * 2048, track_session_offset=True)
        done_3 = player.mark_turn_end(3)
        time.sleep(0.05)
        offset_at_stop = player.stop_now(new_gen_id=4)
        assert done_3.wait(timeout=0.5)
        assert offset_at_stop >= 150
    finally:
        player.shutdown()


def test_flux_engine_whitespace_preserved_and_locked_speed(monkeypatch):
    connect_urls = []
    created_ws = []

    async def responder(ws: _FakeWs, raw_msg: str):
        data = json.loads(raw_msg)
        if data.get("type") == "Flush":
            await ws.push(json.dumps({"type": "SpeechStarted", "speech_id": "sp_ws"}))
            await ws.push(b"\x10\x20" * 400)
            await ws.push(json.dumps({"type": "Flushed"}))
            await ws.push(json.dumps({"type": "SpeechMetadata"}))

    async def fake_connect(url, **kwargs):
        connect_urls.append(url)
        ws = _FakeWs(responder=responder)
        created_ws.append(ws)
        return ws

    class _FakeWebsockets:
        connect = staticmethod(fake_connect)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets)

    engine = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        model="flux-vikram-hi",
        sample_rate=48000,
        speed=1.0,
        expressivity=0,
        dynamic_speed=False,
    )
    try:
        h = engine.begin_turn(gen_id=1, cancel_event=threading.Event(), speed=1.10)
        h.push_text("नमस्ते, boss!")
        h.push_text(" System live है।")
        h.finish()
        assert h.done_event.wait(timeout=3.0)
        assert h.completed
        assert "sample_rate=48000" in connect_urls[0]
        sent_objs = [json.loads(m) for m in created_ws[0].sent]
        assert all(m.get("type") != "Configure" for m in sent_objs)
        speak_texts = [m["text"] for m in sent_objs if m.get("type") == "Speak"]
        assert speak_texts == ["नमस्ते, boss!", " System live है।"]
    finally:
        engine.shutdown()


def test_flux_engine_turn_continuity_and_dynamic_configure(monkeypatch):
    connect_urls = []
    created_ws = []

    async def responder(ws: _FakeWs, raw_msg: str):
        data = json.loads(raw_msg)
        mtype = data.get("type")
        if mtype == "Configure":
            await ws.push(json.dumps({"type": "ConfigureFailure", "err_code": "SPEED_NOT_SUPPORTED"}))
        elif mtype == "Flush":
            await ws.push(json.dumps({"type": "SpeechStarted", "speech_id": "sp_turn"}))
            await ws.push(b"\x10\x20" * 400)
            await ws.push(b"\x11\x21" * 400)
            await ws.push(json.dumps({"type": "Flushed"}))
            await ws.push(json.dumps({"type": "SpeechMetadata"}))

    async def fake_connect(url, **kwargs):
        connect_urls.append(url)
        ws = _FakeWs(responder=responder)
        created_ws.append(ws)
        return ws

    class _FakeWebsockets:
        connect = staticmethod(fake_connect)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets)

    success_hits = []
    engine = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        model="flux-vikram-hi",
        sample_rate=48000,
        speed=1.0,
        expressivity=0,
        normalize_volume=True,
        dynamic_speed=True,
        keepalive_s=10.0,
        on_success=lambda: success_hits.append(1),
    )
    try:
        chunks_t1 = []
        h1 = engine.begin_turn(
            gen_id=1,
            cancel_event=threading.Event(),
            speed=1.0,
            on_audio_chunk=chunks_t1.append,
        )
        h1.push_text("Namaste boss.")
        h1.finish()
        assert h1.done_event.wait(timeout=3.0)
        assert h1.got_audio and h1.completed
        assert sum(len(c) for c in chunks_t1) == 1600
        assert len(connect_urls) == 1
        assert "model=flux-vikram-hi" in connect_urls[0]

        chunks_t2 = []
        h2 = engine.begin_turn(
            gen_id=2,
            cancel_event=threading.Event(),
            speed=1.05,
            on_audio_chunk=chunks_t2.append,
        )
        h2.push_text("Agla turn bhi smooth hai.")
        h2.finish()
        assert h2.done_event.wait(timeout=3.0)
        assert h2.completed
        assert len(connect_urls) == 1
        assert engine._supports_configure_speed is False

        sent_before_t3 = len(created_ws[0].sent)
        h3 = engine.begin_turn(gen_id=3, cancel_event=threading.Event(), speed=0.95)
        h3.push_text("Teesra turn.")
        h3.finish()
        assert h3.done_event.wait(timeout=3.0)
        assert h3.completed
        t3_msgs = [json.loads(m)["type"] for m in created_ws[0].sent[sent_before_t3:]]
        assert "Configure" not in t3_msgs
        assert len(success_hits) == 3
    finally:
        engine.shutdown()


def test_flux_engine_barge_in_interrupt_offset(monkeypatch):
    async def responder(ws: _FakeWs, raw_msg: str):
        data = json.loads(raw_msg)
        mtype = data.get("type")
        if mtype == "Speak":
            await ws.push(json.dumps({"type": "SpeechStarted", "speech_id": "sp_barge"}))
            await ws.push(b"\x01\x02" * 300)
        elif mtype == "Interrupt":
            await ws.push(
                json.dumps({
                    "type": "SpeechInterrupted",
                    "speech_id": "sp_barge",
                    "text_spoken": "Namaste boss",
                    "text_remaining": "baaki ka text",
                })
            )

    ws_holder = []

    async def fake_connect(url, **kwargs):
        ws = _FakeWs(responder=responder)
        ws_holder.append(ws)
        return ws

    class _FakeWebsockets:
        connect = staticmethod(fake_connect)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets)

    engine = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        model="flux-vikram-hi",
        sample_rate=48000,
    )
    try:
        got_first = threading.Event()
        interrupted_payloads = []
        handle = engine.begin_turn(
            gen_id=10,
            cancel_event=threading.Event(),
            on_audio_chunk=lambda _: got_first.set(),
            on_interrupted=interrupted_payloads.append,
        )
        handle.push_text("Namaste boss baaki ka text.")
        assert got_first.wait(timeout=2.0)

        handle.cancel(playback_offset_ms=420)
        assert handle.done_event.wait(timeout=2.5)

        intr_msgs = [json.loads(m) for m in ws_holder[0].sent if json.loads(m).get("type") == "Interrupt"]
        assert len(intr_msgs) == 1
        assert intr_msgs[0]["playback_offset"] == 420
        assert len(interrupted_payloads) == 1
        last_info = engine.get_last_interrupted_info()
        assert last_info["text_spoken"] == "Namaste boss"
        assert last_info["text_remaining"] == "baaki ka text"
        assert last_info["playback_offset_ms"] == 420
        assert not ws_holder[0].closed
    finally:
        engine.shutdown()


def test_flux_engine_http_400_fallback_and_quota_error(monkeypatch):
    urls_400 = []

    async def connect_400_then_ok(url, **kwargs):
        urls_400.append(url)
        if "expressivity=" in url:
            raise _FakeHttpError(400, "HTTP 400 Bad Request")
        async def _resp(ws, raw_msg):
            if json.loads(raw_msg).get("type") == "Flush":
                await ws.push(b"\x01\x01" * 200)
                await ws.push(json.dumps({"type": "Flushed"}))
                await ws.push(json.dumps({"type": "SpeechMetadata"}))
        return _FakeWs(responder=_resp)

    class _FakeWebsockets400:
        connect = staticmethod(connect_400_then_ok)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets400)

    engine = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        model="flux-vikram-hi",
        expressivity=1,
    )
    try:
        h = engine.begin_turn(gen_id=1, cancel_event=threading.Event())
        h.push_text("Testing 400 param fallback.")
        h.finish()
        assert h.done_event.wait(timeout=3.0)
        assert h.completed
        assert len(urls_400) == 2
        assert "expressivity=1" in urls_400[0]
        assert "expressivity=" not in urls_400[1]
    finally:
        engine.shutdown()

    quota_calls = []

    async def connect_402(url, **kwargs):
        raise _FakeHttpError(402, "HTTP 402 Payment Required")

    class _FakeWebsockets402:
        connect = staticmethod(connect_402)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets402)

    engine_q = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        on_quota_error=lambda code, msg: quota_calls.append((code, msg)),
    )
    try:
        hq = engine_q.begin_turn(gen_id=2, cancel_event=threading.Event())
        hq.push_text("Quota test.")
        hq.finish()
        assert hq.done_event.wait(timeout=3.0)
        assert not hq.got_audio
        assert len(quota_calls) == 1
        assert quota_calls[0][0] == 402
    finally:
        engine_q.shutdown()


def test_flux_engine_keepalive_ping(monkeypatch):
    ws_holder = []

    async def fake_connect(url, **kwargs):
        ws = _FakeWs()
        ws_holder.append(ws)
        return ws

    class _FakeWebsockets:
        connect = staticmethod(fake_connect)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets)

    engine = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        keepalive_s=0.10,
    )
    try:
        engine.prewarm()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if ws_holder and ws_holder[0].ping_count >= 1:
                break
            time.sleep(0.03)
        assert ws_holder and ws_holder[0].ping_count >= 1
    finally:
        engine.shutdown()


def test_tts_speak_cache_word_sync_and_edge_fallback(monkeypatch, tmp_path):
    status_file = str(tmp_path / "tts_status.json")
    sync_file = str(tmp_path / "tts_word_sync.json")
    quota_file = str(tmp_path / "tts_quota_state.json")

    monkeypatch.setattr(tts, "TTS_STATUS_FILE", status_file)
    monkeypatch.setattr(tts, "TTS_WORD_SYNC_FILE", sync_file)
    monkeypatch.setattr(tts, "TTS_QUOTA_STATE_FILE", quota_file)

    with tts._cache_lock:
        tts._audio_cache.clear()
        tts._edge_timings_cache.clear()
    with tts._state_lock:
        tts._deepgram_cooldown_until = 0.0
        tts._deepgram_consecutive_failures = 0
        tts._edge_cooldown_until = 0.0

    fake_pa = _FakePyAudioModule(write_delay_s=0.0)
    monkeypatch.setattr(tts_engines, "pyaudio", fake_pa)
    test_player = tts_engines.PcmStreamPlayer(sample_rate=48000, prebuffer_ms=0)
    monkeypatch.setattr(tts, "_pcm_player", test_player)

    flux_calls = []
    word_sync_snapshots = []
    orig_write_sync = tts._write_word_sync

    def spy_write_sync(*args, **kwargs):
        word_sync_snapshots.append(args)
        return orig_write_sync(*args, **kwargs)

    monkeypatch.setattr(tts, "_write_word_sync", spy_write_sync)

    class _MockFluxEngine:
        def is_configured(self):
            return True

        def interrupt_active_turn(self, playback_offset_ms=0):
            pass

        def begin_turn(self, gen_id, cancel_event, speed=1.0, on_audio_chunk=None, on_speech_started=None, on_interrupted=None):
            flux_calls.append(speed)

            class _H:
                def __init__(self):
                    self.got_audio = False
                    self.completed = False
                    self.done_event = threading.Event()

                def push_text(self, text):
                    if callable(on_audio_chunk):
                        on_audio_chunk(b"\x01\x02" * 2400)
                        self.got_audio = True

                def finish(self):
                    self.completed = True
                    self.done_event.set()

                def cancel(self, playback_offset_ms=0):
                    self.done_event.set()

            return _H()

    monkeypatch.setattr(tts, "_flux_engine", _MockFluxEngine())

    try:
        tts.speak("[cheerful] Volume बढ़ा दिया।")
        assert len(flux_calls) == 1
        assert test_player.get_session_played_ms() == 50
        assert len(word_sync_snapshots) == 1
        assert word_sync_snapshots[0][1] == "Volume बढ़ा दिया।"

        status_after = json.loads(Path(status_file).read_text(encoding="utf-8"))
        assert status_after["speaking"] is False
        assert status_after["text"] == "Volume बढ़ा दिया।"

        tts.speak("[cheerful] Volume बढ़ा दिया।")
        assert len(flux_calls) == 1
        assert test_player.get_session_played_ms() == 50

        tts._on_flux_quota_error(402, "insufficient credits")
        assert tts._is_deepgram_available() is False
        quota_saved = json.loads(Path(quota_file).read_text(encoding="utf-8"))
        assert "deepgram_cooldown_until" in quota_saved
        assert "sarvam" not in json.dumps(quota_saved).lower()

        edge_fallback_calls = []
        monkeypatch.setattr(
            tts,
            "_speak_via_edge_fallback",
            lambda display_text, spoken_text, profile, gen_id, cancel_event, started_at: (
                edge_fallback_calls.append((display_text, profile["edge_rate"])) or True
            ),
        )
        tts.speak("[calm] Edge fallback check.")
        assert len(edge_fallback_calls) == 1
        assert edge_fallback_calls[0][0] == "Edge fallback check."
        assert edge_fallback_calls[0][1] == "+10%"
    finally:
        with tts._state_lock:
            tts._deepgram_cooldown_until = 0.0
        test_player.shutdown()


def test_tts_stream_session_spaced_chunks_and_cancel(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "TTS_STATUS_FILE", str(tmp_path / "s.json"))
    monkeypatch.setattr(tts, "TTS_WORD_SYNC_FILE", str(tmp_path / "w.json"))

    with tts._state_lock:
        tts._deepgram_cooldown_until = 0.0

    fake_pa = _FakePyAudioModule(write_delay_s=0.0)
    monkeypatch.setattr(tts_engines, "pyaudio", fake_pa)
    test_player = tts_engines.PcmStreamPlayer(sample_rate=48000, prebuffer_ms=0)
    monkeypatch.setattr(tts, "_pcm_player", test_player)

    pushed_chunks = []

    class _MockFluxStream:
        def is_configured(self):
            return True

        def interrupt_active_turn(self, playback_offset_ms=0):
            pass

        def begin_turn(self, gen_id, cancel_event, speed=1.0, on_audio_chunk=None, on_speech_started=None, on_interrupted=None):
            class _H:
                def __init__(self):
                    self.got_audio = False
                    self.completed = False
                    self.done_event = threading.Event()

                def push_text(self, text):
                    pushed_chunks.append(text)
                    if callable(on_audio_chunk):
                        on_audio_chunk(b"\x04\x05" * 400)
                        self.got_audio = True

                def finish(self):
                    self.completed = True
                    self.done_event.set()

                def cancel(self, playback_offset_ms=0):
                    self.done_event.set()

            return _H()

    monkeypatch.setattr(tts, "_flux_engine", _MockFluxStream())

    try:
        sess = tts.create_stream_session(context="Bhai jaldi batao")
        for tok in ["[ex", "cited] ", "System ", "live है। ", "सब ", "smooth चल रहा है।"]:
            sess.push_token(tok)
        sess.finish(wait=True)
        assert sess.mood == "excited"
        assert sess.was_spoken() is True
        assert len(pushed_chunks) >= 2
        assert not pushed_chunks[0].startswith(" ")
        assert pushed_chunks[1].startswith(" ")

        sess_cancel = tts.create_stream_session()
        sess_cancel.push_token("[calm] अभी ")
        sess_cancel.cancel()
        assert sess_cancel.was_spoken() is False
    finally:
        test_player.shutdown()


def test_executor_already_spoken_and_speak_text(monkeypatch):
    from core.brain import executor as ex

    spoken_calls = []
    monkeypatch.setattr(ex, "speak", lambda text: spoken_calls.append(text))

    with ThreadPoolExecutor(max_workers=1) as pool:
        ex.execute_actions({"response": "Already spoken reply.", "already_spoken": True, "agent_executed": True}, pool)
        ex.execute_actions({"response": "Normal reply.", "agent_executed": True}, pool)
        ex.execute_actions(
            {"response": "Full text.", "speak_text": "Only unspoken part.", "agent_executed": True},
            pool,
        )

    assert spoken_calls == ["Normal reply.", "Only unspoken part."]


def test_flux_engine_early_flushed_before_audio(monkeypatch):
    async def responder(ws: _FakeWs, raw_msg: str):
        data = json.loads(raw_msg)
        if data.get("type") == "Flush":
            await ws.push(json.dumps({"type": "Flushed"}))
            await asyncio.sleep(0.03)
            await ws.push(json.dumps({"type": "SpeechStarted", "speech_id": "sp_early"}))
            await ws.push(b"\x05\x06" * 600)
            await ws.push(json.dumps({"type": "SpeechMetadata"}))

    async def fake_connect(url, **kwargs):
        return _FakeWs(responder=responder)

    class _FakeWebsockets:
        connect = staticmethod(fake_connect)

    monkeypatch.setattr(tts_engines, "websockets", _FakeWebsockets)

    engine = tts_engines.DeepgramFluxTtsEngine(
        api_key="test_dg_key",
        model="flux-vikram-hi",
        sample_rate=48000,
    )
    try:
        received = []
        h = engine.begin_turn(
            gen_id=1,
            cancel_event=threading.Event(),
            on_audio_chunk=received.append,
        )
        h.push_text("Early flushed protocol test.")
        h.finish()
        assert h.done_event.wait(timeout=3.0)
        assert h.got_audio and h.completed
        assert sum(len(c) for c in received) == 1200
    finally:
        engine.shutdown()
