import os
import sys
import json
import time
import uuid
import base64
import ctypes
import subprocess
import threading
import platform
import logging
import keyboard
from concurrent.futures import ThreadPoolExecutor
from core.brain.Memory.Memory import ContextMemory
from core.voice.stt_status import hide_stt_popup
from core.main.CommandHandler import (
    main_command_processor,
    is_jarvis_busy,
    get_active_brain,
    enqueue_fast_chain,
)
from core.ui.terminalUi import terminal_ui
from core.utils.ProcessManager import proc_manager
from core.utils.shutdown import is_shutdown

_is_popup_open = False
_is_agent_asking = False
_popup_state_lock = threading.Lock()
_active_popup_proc = None
_last_voice_hotkey_ts = 0.0

_MARKER_B64 = "JARVIS_CMD_B64:::"
_MARKER_LEGACY = "JARVIS_CMD:::"
_POPUP_TIMEOUT_SECONDS = 1800


def _allow_foreground_for_pid(pid: int) -> None:
    if platform.system() != "Windows" or not pid:
        return
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(int(pid))
    except Exception:
        pass


def _build_popup_env(question: str = "", placeholder: str = "", prev_hwnd: int = 0) -> dict:
    child_env = os.environ.copy()
    child_env["PYTHONIOENCODING"] = "utf-8"
    child_env["PYTHONUTF8"] = "1"
    child_env["PYTHONUNBUFFERED"] = "1"
    child_env["JARVIS_DISABLE_FILE_LOG"] = "1"
    child_env["JARVIS_PLAIN_CONSOLE"] = "1"

    if question:
        child_env["JARVIS_ASK_QUESTION"] = question
    else:
        child_env.pop("JARVIS_ASK_QUESTION", None)

    if placeholder:
        child_env["JARVIS_ASK_PLACEHOLDER"] = placeholder
    else:
        child_env.pop("JARVIS_ASK_PLACEHOLDER", None)

    if prev_hwnd:
        child_env["JARVIS_PREV_HWND"] = str(int(prev_hwnd))
    else:
        child_env.pop("JARVIS_PREV_HWND", None)

    return child_env


def _get_popup_script_path() -> str:
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base_dir, "core", "ui", "InputPopup", "InputPopup.py")


class _InputPopupDaemon:
    def __init__(self):
        self._lock = threading.RLock()
        self._proc = None
        self._ready_event = threading.Event()
        self._pending = {}
        self._results = {}
        self._stopped = False

    def _is_alive_locked(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _fail_all_pending(self, value=None):
        with self._lock:
            pending_items = list(self._pending.items())
            self._pending.clear()
            for req_id, ev in pending_items:
                self._results[req_id] = value
                ev.set()

    def _stdout_reader(self, proc):
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                ev_type = msg.get("event")
                if ev_type == "ready":
                    self._ready_event.set()
                elif ev_type == "result":
                    req_id = str(msg.get("req_id") or "")
                    encoded = str(msg.get("command_b64") or "")
                    decoded = ""
                    if encoded:
                        try:
                            decoded = base64.b64decode(encoded).decode("utf-8", errors="replace")
                        except Exception as exc:
                            logging.error("Failed to decode base64 command from popup daemon: %s", exc)
                    with self._lock:
                        waiter = self._pending.pop(req_id, None)
                        if waiter is not None:
                            self._results[req_id] = decoded
                            waiter.set()
        except Exception:
            pass
        finally:
            with self._lock:
                if self._proc is proc:
                    self._proc = None
                    self._ready_event.clear()
            self._fail_all_pending(None)

    def _stderr_reader(self, proc):
        try:
            for raw_line in proc.stderr:
                line = raw_line.strip()
                if line:
                    logging.warning("InputPopup daemon stderr: %s", line[:500])
        except Exception:
            pass

    def ensure_started(self, timeout: float = 6.0) -> bool:
        if is_shutdown():
            return False
        script_path = _get_popup_script_path()
        if not os.path.exists(script_path):
            return False

        with self._lock:
            self._stopped = False
            if self._is_alive_locked() and self._ready_event.is_set():
                return True
            if not self._is_alive_locked():
                self._ready_event.clear()
                creation_flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
                try:
                    proc = proc_manager.spawn(
                        [sys.executable, script_path, "--daemon"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                        env=_build_popup_env(),
                        creationflags=creation_flags,
                    )
                except Exception as exc:
                    logging.warning("Failed to start warm InputPopup daemon: %s", exc)
                    return False
                self._proc = proc
                threading.Thread(
                    target=self._stdout_reader,
                    args=(proc,),
                    daemon=True,
                    name="InputPopupStdout",
                ).start()
                threading.Thread(
                    target=self._stderr_reader,
                    args=(proc,),
                    daemon=True,
                    name="InputPopupStderr",
                ).start()

        return self._ready_event.wait(timeout=max(0.5, float(timeout)))

    def _send_json_locked(self, payload: dict) -> bool:
        if not self._is_alive_locked() or self._proc.stdin is None:
            return False
        try:
            self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
            return True
        except Exception:
            return False

    def request_input(
        self,
        question: str = "",
        placeholder: str = "",
        timeout_sec: int = _POPUP_TIMEOUT_SECONDS,
        prev_hwnd: int = 0,
    ):
        if not self.ensure_started(timeout=4.5):
            return None

        req_id = uuid.uuid4().hex[:12]
        wait_ev = threading.Event()
        with self._lock:
            if not self._is_alive_locked():
                return None
            self._pending[req_id] = wait_ev
            self._results.pop(req_id, None)
            _allow_foreground_for_pid(self._proc.pid)
            sent = self._send_json_locked({
                "cmd": "show",
                "req_id": req_id,
                "question": question or "",
                "placeholder": placeholder or "",
                "prev_hwnd": int(prev_hwnd or 0),
            })
            if not sent:
                self._pending.pop(req_id, None)
                return None

        deadline = time.monotonic() + max(1.0, float(timeout_sec))
        while True:
            if wait_ev.wait(timeout=0.25):
                with self._lock:
                    return self._results.pop(req_id, "")
            if is_shutdown():
                with self._lock:
                    self._pending.pop(req_id, None)
                    self._send_json_locked({"cmd": "cancel", "req_id": req_id})
                return ""
            with self._lock:
                if not self._is_alive_locked():
                    self._pending.pop(req_id, None)
                    return None
            if time.monotonic() >= deadline:
                logging.error("InputPopup timed out after %s seconds. Cancelling popup.", timeout_sec)
                with self._lock:
                    self._pending.pop(req_id, None)
                    self._send_json_locked({"cmd": "cancel", "req_id": req_id})
                return ""

    def shutdown(self) -> None:
        with self._lock:
            self._stopped = True
            proc = self._proc
            self._proc = None
            self._ready_event.clear()
            if proc is not None and proc.poll() is None and proc.stdin is not None:
                try:
                    proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    proc.stdin.flush()
                except Exception:
                    pass
        self._fail_all_pending("")
        if proc is not None:
            try:
                proc.wait(timeout=0.6)
            except Exception:
                try:
                    proc_manager.kill_process_tree(proc.pid)
                except Exception:
                    pass


_popup_daemon = _InputPopupDaemon()


def warmup_input_popup() -> bool:
    if is_shutdown():
        return False
    ok = _popup_daemon.ensure_started(timeout=6.0)
    if ok:
        logging.info("Warm InputPopup daemon ready (<30ms hotkey launch).")
    return ok


def shutdown_input_popup() -> None:
    _popup_daemon.shutdown()


def is_popup_active() -> bool:
    with _popup_state_lock:
        return bool(_is_popup_open or _is_agent_asking)


def is_agent_asking_user() -> bool:
    with _popup_state_lock:
        return bool(_is_agent_asking)


def _decode_command_from_stdout(stdout):
    if not stdout:
        return ""
    for line in stdout.splitlines():
        if _MARKER_B64 in line:
            encoded = line.split(_MARKER_B64, 1)[1].strip()
            if not encoded:
                return ""
            try:
                return base64.b64decode(encoded).decode("utf-8", errors="replace")
            except Exception as exc:
                logging.error("Failed to decode base64 command from popup: %s", exc)
                return ""
        if _MARKER_LEGACY in line:
            legacy = line.split(_MARKER_LEGACY, 1)[1].strip()
            return legacy if legacy else ""
    return ""


def _spawn_and_capture_oneshot(question: str = "", placeholder: str = "", timeout_sec: int = _POPUP_TIMEOUT_SECONDS, prev_hwnd: int = 0) -> str:
    global _active_popup_proc

    popup_script = _get_popup_script_path()
    if not os.path.exists(popup_script):
        logging.warning("InputPopup.py not found at %s", popup_script)
        return ""

    creation_flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
    child_env = _build_popup_env(question=question, placeholder=placeholder, prev_hwnd=prev_hwnd)

    popup_proc = proc_manager.spawn(
        [sys.executable, popup_script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env,
        creationflags=creation_flags,
    )
    _active_popup_proc = popup_proc

    try:
        stdout, stderr = popup_proc.communicate(timeout=timeout_sec)
    except subprocess.TimeoutExpired:
        logging.error("InputPopup timed out after %s seconds. Killing popup.", timeout_sec)
        try:
            popup_proc.kill()
        except Exception:
            pass
        try:
            popup_proc.communicate(timeout=5)
        except Exception:
            pass
        return ""
    finally:
        _active_popup_proc = None

    if popup_proc.returncode not in (None, 0):
        logging.error("InputPopup exited with non-zero code: %s", popup_proc.returncode)

    if stderr:
        cleaned_stderr = stderr.strip()
        if cleaned_stderr:
            logging.warning("InputPopup stderr: %s", cleaned_stderr[:2000])

    return _decode_command_from_stdout(stdout)


def _spawn_and_capture_popup(question: str = "", placeholder: str = "", timeout_sec: int = _POPUP_TIMEOUT_SECONDS, prev_hwnd: int = 0) -> str:
    popup_script = _get_popup_script_path()
    if not os.path.exists(popup_script):
        logging.warning("InputPopup.py not found at %s", popup_script)
        return ""

    try:
        from core.voice.stt import close_follow_up_window
        close_follow_up_window(hide_popup=True)
    except Exception:
        pass
    try:
        hide_stt_popup()
    except Exception:
        pass

    daemon_res = _popup_daemon.request_input(
        question=question,
        placeholder=placeholder,
        timeout_sec=timeout_sec,
        prev_hwnd=prev_hwnd,
    )
    if daemon_res is not None:
        return daemon_res

    return _spawn_and_capture_oneshot(
        question=question,
        placeholder=placeholder,
        timeout_sec=timeout_sec,
        prev_hwnd=prev_hwnd,
    )


def ask_user_via_popup(question: str, placeholder: str = "", timeout_sec: int = _POPUP_TIMEOUT_SECONDS) -> str:
    global _is_popup_open, _is_agent_asking, _active_popup_proc

    with _popup_state_lock:
        if _is_popup_open and _active_popup_proc is not None:
            try:
                _active_popup_proc.kill()
            except Exception:
                pass
        _is_popup_open = True
        _is_agent_asking = True

    prev_hwnd = 0
    try:
        try:
            from tools.SystemTools.GuiTools import capture_foreground_hwnd
            prev_hwnd = capture_foreground_hwnd()
        except Exception:
            prev_hwnd = 0

        terminal_ui.show_ask_user(question)
        time.sleep(0.05)
        cmd = _spawn_and_capture_popup(
            question=question,
            placeholder=placeholder,
            timeout_sec=timeout_sec,
            prev_hwnd=prev_hwnd,
        )
        if prev_hwnd:
            try:
                from tools.SystemTools.GuiTools import focus_hwnd_direct
                focus_hwnd_direct(prev_hwnd)
            except Exception:
                pass
        logging.info("Agent ask_user InputPopup returned length: %d chars", len(cmd))
        terminal_ui.show_ask_user(question, reply=cmd)
        return cmd
    except Exception as exc:
        logging.error("ask_user_via_popup failed: %s", exc, exc_info=True)
        return ""
    finally:
        with _popup_state_lock:
            _is_agent_asking = False
            _is_popup_open = False


def run_popup_task(executor: ThreadPoolExecutor, memory: ContextMemory):
    global _is_popup_open

    with _popup_state_lock:
        if _is_popup_open or _is_agent_asking:
            return
        _is_popup_open = True

    prev_hwnd = 0
    busy_at_open = is_jarvis_busy()
    try:
        if not busy_at_open:
            try:
                from tools.SystemTools.GuiTools import capture_foreground_hwnd, prewarm_fast_snapshot
                prev_hwnd = capture_foreground_hwnd()
                from core.brain.config import FAST_PREWARM_ENABLED
                if FAST_PREWARM_ENABLED and prev_hwnd:
                    prewarm_fast_snapshot(
                        target_hwnd=prev_hwnd,
                        capture_frame_sync=True,
                        async_run=True,
                    )
            except Exception as pre_err:
                logging.debug("Hotkey GUI prewarm skipped: %s", pre_err)

        cmd = _spawn_and_capture_popup(question="", placeholder="", prev_hwnd=prev_hwnd)

        logging.info("InputPopup returned command length: %d chars", len(cmd))

        if not cmd:
            logging.warning("No command captured from popup.")
            return

        if prev_hwnd and not is_jarvis_busy():
            try:
                from tools.SystemTools.GuiTools import focus_hwnd_direct
                focus_hwnd_direct(prev_hwnd)
            except Exception:
                pass

        try:
            hide_stt_popup()
        except Exception as exc:
            logging.debug("Could not hide STT popup: %s", exc, exc_info=True)

        if is_jarvis_busy():
            if get_active_brain() != "agentic" and enqueue_fast_chain(cmd):
                logging.info("Typed command queued in Fast Chain.")
            elif hasattr(memory, "add_live_feedback"):
                try:
                    memory.add_live_feedback(cmd)
                    logging.info("Command injected as live feedback (Jarvis busy).")
                    terminal_ui.show_notice("Live Feedback", cmd[:120], level="info")
                except Exception as exc:
                    logging.error("Could not save typed input as live feedback: %s", exc, exc_info=True)
        else:
            logging.info("Submitting command to processor: %s", cmd[:100].replace("\n", " ⏎ "))
            executor.submit(main_command_processor, cmd, executor, memory, "popup")

    except Exception as exc:
        logging.error("Popup logic failed: %s", exc, exc_info=True)
    finally:
        with _popup_state_lock:
            if not _is_agent_asking:
                _is_popup_open = False


def run_voice_hotkey_task():
    global _last_voice_hotkey_ts
    now = time.monotonic()
    with _popup_state_lock:
        if _is_popup_open or _is_agent_asking:
            return
        if (now - _last_voice_hotkey_ts) < 0.35:
            return
        _last_voice_hotkey_ts = now
    try:
        from core.voice import stt
        if not getattr(stt.engine, "mic_available", False):
            return
        if stt.trigger_manual_wake():
            logging.info("Instant voice hotkey triggered.")
    except Exception as exc:
        logging.error("Voice hotkey trigger failed: %s", exc)


def setup_hotkeys(executor: ThreadPoolExecutor, memory: ContextMemory, enable_voice_hotkey: bool = True):
    try:
        keyboard.add_hotkey(
            "ctrl+shift+j",
            lambda: threading.Thread(
                target=run_popup_task,
                args=(executor, memory),
                daemon=True,
            ).start(),
        )
        logging.info("✅ Hotkey Ctrl+Shift+J registered for text input.")
    except Exception as exc:
        logging.error("Hotkey binding failed: %s", exc, extra={"ui_shown": True})
        terminal_ui.show_notice("Hotkey", f"Ctrl+Shift+J registration failed: {exc}", level="warning")

    if enable_voice_hotkey:
        try:
            from core.voice import stt
            if getattr(stt.engine, "mic_available", False):
                keyboard.add_hotkey(
                    "ctrl+shift+space",
                    lambda: threading.Thread(
                        target=run_voice_hotkey_task,
                        daemon=True,
                    ).start(),
                )
                logging.info("✅ Hotkey Ctrl+Shift+Space registered for instant voice input.")
        except Exception as exc:
            logging.warning("Instant voice hotkey registration failed: %s", exc)