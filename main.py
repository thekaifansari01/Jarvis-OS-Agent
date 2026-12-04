import faulthandler
import os
import sys
import platform
import threading
import warnings
import logging
import signal
import time
import ctypes
from ctypes import wintypes
import atexit

os.environ['PYTHONUNBUFFERED'] = '1'
os.environ['OMP_NUM_THREADS'] = '4'
os.environ['MKL_NUM_THREADS'] = '4'
os.environ['KMP_DUPLICATE_LIB_OK'] = 'TRUE'
os.environ['ANONYMIZED_TELEMETRY'] = 'False'
os.environ['POSTHOG_DISABLED'] = '1'
os.environ['TOGETHER_NO_BANNER'] = '1'
os.environ['PYGAME_HIDE_SUPPORT_PROMPT'] = '1'
os.environ['TF_CPP_MIN_LOG_LEVEL'] = '3'

warnings.filterwarnings('ignore')

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(PROJECT_ROOT)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(write_through=True)
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(write_through=True)

from core.logger.logger import logger, set_console_logging
from core.ui.terminalUi import terminal_ui
from terminalCommands import handle_cli_commands, create_lock_file, remove_lock_file, is_jarvis_running

_faulthandler_file = None


def _setup_faulthandler():
    global _faulthandler_file
    try:
        from pathlib import Path
        from core.brain.config import CONFIG
        log_dir = Path(CONFIG["LOG_FILE"]).parent
    except Exception:
        from pathlib import Path
        log_dir = Path(PROJECT_ROOT) / "Data" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        _faulthandler_file = open(log_dir / "faulthandler.log", "a", encoding="utf-8")
        faulthandler.enable(file=_faulthandler_file)
    except Exception:
        pass


_setup_faulthandler()

_is_running = True
_shutdown_lock = threading.Lock()
_shutdown_started = False
_console_hwnd = None
_tray_icon = None
_executor = None
_console_ctrl_handler_ref = None
_restore_grace_until = 0.0

SW_HIDE = 0
SW_SHOW = 5
SW_RESTORE = 9
GA_ROOTOWNER = 3
HWND_TOPMOST = wintypes.HWND(-1)
HWND_NOTOPMOST = wintypes.HWND(-2)
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_SHOWWINDOW = 0x0040

_user32 = None
_kernel32 = None

if platform.system() == "Windows":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _kernel32.GetConsoleWindow.restype = wintypes.HWND
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    _user32.SetWindowPos.restype = wintypes.BOOL


def _get_window_class(hwnd):
    if not _user32 or not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def _get_window_text(hwnd):
    if not _user32 or not hwnd:
        return ""
    try:
        length = _user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        _user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value
    except Exception:
        return ""


def _find_windows_terminal_hwnd(title_hint="Jarvis"):
    if not _user32:
        return None
    try:
        matched = []
        fallback = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd, lparam):
            if not _user32.IsWindow(hwnd):
                return True
            if _get_window_class(hwnd) == "CASCADIA_HOSTING_WINDOW_CLASS":
                text = _get_window_text(hwnd)
                if title_hint and title_hint.lower() in text.lower():
                    matched.append(hwnd)
                elif _user32.IsWindowVisible(hwnd):
                    fallback.append(hwnd)
            return True

        cb = WNDENUMPROC(_enum_cb)
        _user32.EnumWindows(cb, 0)
        if matched:
            return matched[0]
        fg_hwnd = _user32.GetForegroundWindow()
        if fg_hwnd and _get_window_class(fg_hwnd) == "CASCADIA_HOSTING_WINDOW_CLASS":
            return fg_hwnd
        if fallback:
            return fallback[0]
    except Exception:
        pass
    return None


def get_console_hwnd():
    global _console_hwnd
    if platform.system() != "Windows" or not _user32 or not _kernel32:
        return None
    if _console_hwnd and _user32.IsWindow(_console_hwnd):
        return _console_hwnd
    if os.environ.get("TERM_PROGRAM", "").lower() == "vscode":
        return None
    try:
        if os.environ.get("WT_SESSION"):
            wt_hwnd = _find_windows_terminal_hwnd("Jarvis")
            if wt_hwnd:
                _console_hwnd = wt_hwnd
                return wt_hwnd
        hwnd = _kernel32.GetConsoleWindow()
        if hwnd and _user32.IsWindow(hwnd):
            root = _user32.GetAncestor(hwnd, GA_ROOTOWNER)
            target = root if root and _user32.IsWindow(root) else hwnd
            cls = _get_window_class(target)
            if cls in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS") or _user32.IsWindowVisible(target):
                _console_hwnd = target
                return target
        wt_hwnd = _find_windows_terminal_hwnd("Jarvis")
        if wt_hwnd:
            _console_hwnd = wt_hwnd
            return wt_hwnd
    except Exception:
        return None
    return None


def disable_quickedit():
    if platform.system() == "Windows":
        try:
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-10)
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                mode.value &= ~0x0040
                mode.value |= 0x0080
                kernel32.SetConsoleMode(handle, mode)
        except Exception:
            pass


def lock_console_window(cols=96, rows=28, width_px=860, height_px=540, buffer_rows=5000):
    if platform.system() != "Windows":
        return
    disable_quickedit()


def restore_console():
    global _restore_grace_until
    if platform.system() == "Windows" and _user32:
        try:
            hwnd = get_console_hwnd()
            if hwnd:
                _restore_grace_until = time.time() + 1.2
                _user32.ShowWindow(hwnd, SW_SHOW)
                _user32.ShowWindow(hwnd, SW_RESTORE)
                flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
                _user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
                _user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
                _user32.BringWindowToTop(hwnd)
                _user32.SetForegroundWindow(hwnd)
        except Exception:
            pass


def set_terminal_title(title="Jarvis"):
    try:
        if platform.system() == "Windows":
            ctypes.windll.kernel32.SetConsoleTitleW(title)
            if os.environ.get("WT_SESSION"):
                sys.stdout.write(f"\033]0;{title}\007")
                sys.stdout.flush()
        else:
            sys.stdout.write(f"\033]0;{title}\007")
            sys.stdout.flush()
    except Exception:
        pass


def render_banner(state="ONLINE", clear=True):
    terminal_ui.render_header(state=state, clear=clear)


def shutdown_jarvis(reason="Shutdown signal received", exit_code=0):
    global _is_running, _shutdown_started, _tray_icon, _executor
    with _shutdown_lock:
        if _shutdown_started:
            return
        _shutdown_started = True
        _is_running = False

    restore_console()
    terminal_ui.show_shutdown(reason)
    logger.info(f"{reason}. Initiating graceful shutdown...")

    try:
        from core.utils.shutdown import set_shutdown
        set_shutdown()
    except Exception as e:
        logger.error(f"Error setting shutdown flag: {e}")

    try:
        remove_lock_file()
    except Exception as e:
        logger.error(f"Error removing lock file: {e}")

    if _tray_icon is not None:
        try:
            _tray_icon.stop()
        except Exception:
            pass
        _tray_icon = None

    if "core.brain.Memory.LifetimeMemory" in sys.modules:
        try:
            from core.brain.Memory.LifetimeMemory import ltm_engine
            ltm_engine._save_graph()
            logger.info("LTM Graph saved successfully.")
        except Exception as e:
            logger.error(f"Error saving LTM graph: {e}")

    if "core.brain.Memory.BehavioralEngine" in sys.modules:
        try:
            from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
            behavioral_pattern_engine.shutdown()
            logger.info("Behavioral Pattern Engine state saved successfully.")
        except Exception as e:
            logger.error(f"Error saving Behavioral Pattern Engine state: {e}")

    if _executor is not None:
        try:
            _executor.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            try:
                _executor.shutdown(wait=False)
            except Exception:
                pass
        except Exception:
            pass
        _executor = None

    try:
        from core.voice import stt
        if hasattr(stt, "engine") and stt.engine is not None:
            try:
                stt.engine.stop()
            except (OSError, RuntimeError, AttributeError) as stt_err:
                logger.warning(f"STT stop warning (non-fatal): {stt_err}")
    except Exception as e:
        logger.error(f"Error stopping STT engine: {e}")

    try:
        from core.voice import tts
        try:
            tts.stop_speaking()
        except Exception:
            pass
        tts.cleanup_temp()
    except Exception as e:
        logger.error(f"Error cleaning up TTS: {e}")

    try:
        import pygame
        pygame.quit()
    except Exception:
        pass

    try:
        from core.main.ServiceWatchdog import stop_watchdog
        stop_watchdog()
    except Exception as e:
        logger.error(f"Error stopping watchdog: {e}")

    try:
        from core.main.BackgroundServices import stop_all_services
        stop_all_services()
    except Exception as e:
        logger.error(f"Error stopping background services: {e}")

    try:
        from core.utils.ProcessManager import proc_manager
        proc_manager.cleanup()
    except Exception as e:
        logger.error(f"Error cleaning up process manager: {e}")

    logger.info("Shutdown sequence complete.")
    if _faulthandler_file is not None:
        try:
            _faulthandler_file.flush()
            _faulthandler_file.close()
        except Exception:
            pass
    os._exit(exit_code)


def signal_handler(signum, frame):
    shutdown_jarvis(reason=f"Signal {signum} received", exit_code=0)


def register_shutdown_handlers():
    global _console_ctrl_handler_ref
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal_handler)
    atexit.register(lambda: shutdown_jarvis(reason="Process exit triggered", exit_code=0))

    if platform.system() == "Windows":
        try:
            HANDLER_ROUTINE = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.DWORD)

            def _win_ctrl_handler(ctrl_type):
                if ctrl_type in (0, 1, 2, 5, 6):
                    shutdown_jarvis(reason=f"Windows console close event ({ctrl_type})", exit_code=0)
                    return True
                return False

            _console_ctrl_handler_ref = HANDLER_ROUTINE(_win_ctrl_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(_console_ctrl_handler_ref, True)
        except Exception as e:
            logger.error(f"Failed to register Windows console handler: {e}")


def start_tray_icon():
    global _tray_icon
    try:
        import pystray
        from PIL import Image
    except ImportError:
        logger.error("pystray or PIL not installed. Run 'pip install pystray pillow' for system tray feature.")
        return

    def show_window(icon, item):
        restore_console()

    def exit_app(icon, item):
        shutdown_jarvis(reason="System tray exit requested", exit_code=0)

    menu = pystray.Menu(
        pystray.MenuItem('Open Jarvis', show_window, default=True),
        pystray.MenuItem('Exit Jarvis', exit_app)
    )

    def _build_fallback_tray_image():
        from PIL import ImageDraw
        img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((8, 8, 120, 120), fill=(15, 23, 42, 255), outline=(56, 189, 248, 255), width=8)
        draw.ellipse((32, 32, 96, 96), outline=(14, 165, 233, 255), width=5)
        draw.ellipse((52, 52, 76, 76), fill=(125, 211, 252, 255))
        return img

    def _render_svg_to_png(svg_path, cache_path):
        try:
            import cairosvg
            cairosvg.svg2png(url=svg_path, write_to=cache_path, output_width=128, output_height=128)
            if os.path.exists(cache_path):
                return True
        except Exception:
            pass

        try:
            import fitz
            doc = fitz.open(svg_path)
            page = doc[0]
            scale = 128.0 / max(page.rect.width, page.rect.height, 1.0)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True)
            pix.save(cache_path)
            doc.close()
            if os.path.exists(cache_path):
                return True
        except Exception:
            pass

        try:
            from svglib.svglib import svg2rlg
            from reportlab.graphics import renderPM
            drawing = svg2rlg(svg_path)
            if drawing:
                renderPM.drawToFile(drawing, cache_path, fmt="PNG")
                if os.path.exists(cache_path):
                    return True
        except Exception:
            pass

        try:
            import subprocess
            qt_script = (
                "import sys\n"
                "from PyQt5.QtGui import QGuiApplication, QImage, QPainter, QIcon\n"
                "from PyQt5.QtCore import Qt\n"
                "app = QGuiApplication([])\n"
                "src, dst = sys.argv[1], sys.argv[2]\n"
                "ok = False\n"
                "try:\n"
                "    from PyQt5.QtSvg import QSvgRenderer\n"
                "    r = QSvgRenderer(src)\n"
                "    if r.isValid():\n"
                "        img = QImage(128, 128, QImage.Format_ARGB32)\n"
                "        img.fill(Qt.transparent)\n"
                "        p = QPainter(img)\n"
                "        p.setRenderHint(QPainter.Antialiasing, True)\n"
                "        r.render(p)\n"
                "        p.end()\n"
                "        ok = img.save(dst, 'PNG')\n"
                "except Exception:\n"
                "    ok = False\n"
                "if not ok:\n"
                "    pm = QIcon(src).pixmap(128, 128)\n"
                "    if not pm.isNull():\n"
                "        pm.save(dst, 'PNG')\n"
            )
            creation_flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
            subprocess.run(
                [sys.executable, "-c", qt_script, svg_path, cache_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                creationflags=creation_flags,
            )
            if os.path.exists(cache_path):
                return True
        except Exception:
            pass

        return False

    def _load_tray_icon_image():
        svg_candidates = [
            os.path.join(PROJECT_ROOT, "Data", "jarvis.svg"),
            os.path.join(PROJECT_ROOT, "Data", "icons", "jarvis.svg"),
        ]
        cache_dir = os.path.join(PROJECT_ROOT, "Data", "icons")
        cache_path = os.path.join(cache_dir, ".jarvis_svg_cache.png")

        for svg_path in svg_candidates:
            if os.path.exists(svg_path):
                try:
                    os.makedirs(cache_dir, exist_ok=True)
                    needs_render = (
                        not os.path.exists(cache_path)
                        or os.path.getmtime(cache_path) < os.path.getmtime(svg_path)
                    )
                    if needs_render:
                        _render_svg_to_png(svg_path, cache_path)
                    if os.path.exists(cache_path):
                        with Image.open(cache_path) as cached_img:
                            return cached_img.convert("RGBA")
                except Exception as exc:
                    logger.warning(f"Failed loading SVG tray icon {svg_path}: {exc}")

        png_path = os.path.join(PROJECT_ROOT, "Data", "icons", "jarvis_icon.png")
        if os.path.exists(png_path):
            try:
                with Image.open(png_path) as png_img:
                    return png_img.convert("RGBA")
            except Exception:
                pass

        return _build_fallback_tray_image()

    image = _load_tray_icon_image()
    _tray_icon = pystray.Icon("Jarvis", image, "Jarvis", menu)

    def monitor():
        while _is_running:
            try:
                if _user32 and time.time() >= _restore_grace_until:
                    target_hwnd = get_console_hwnd()
                    if target_hwnd and _user32.IsWindowVisible(target_hwnd) and _user32.IsIconic(target_hwnd):
                        _user32.ShowWindow(target_hwnd, SW_HIDE)
            except Exception:
                pass
            time.sleep(0.15)

    threading.Thread(target=monitor, daemon=True).start()
    _tray_icon.run()


def run_jarvis():
    global _is_running, _executor

    args = [arg.lower() for arg in sys.argv[1:]]
    debug_mode = "--debug" in args or "debug" in args
    set_console_logging(debug_mode)

    register_shutdown_handlers()
    render_banner(state="BOOTING", clear=True)
    terminal_ui.start_boot_panel()

    try:
        import pygame
        from concurrent.futures import ThreadPoolExecutor
        from core.brain.Memory.Memory import ContextMemory
        from core.voice import stt, tts, interrupt
        from core.voice.stt_status import hide_stt_popup
        from Proactive.proactive_agent import start_proactive_agent
        from core.main.BackgroundServices import (
            start_agent_panel,
            start_stt_popup,
            start_rag_engine,
            start_baileys_server,
            start_mobile_bridge,
            start_telegram_remote_service,
            start_mcp_service
        )
        from core.main.CommandHandler import main_command_processor, is_jarvis_busy
        from core.main.HotKeyManager import setup_hotkeys, is_popup_active
        from core.main.ServiceWatchdog import start_watchdog
        from core.main.TelegramRemoteBot import set_telegram_remote_context
    except ImportError as e:
        logger.error(f"Critical module missing: {e}. Please ensure all dependencies are installed.")
        remove_lock_file()
        sys.exit(1)

    no_wake = "no_wake" in args

    mic_available = getattr(stt.engine, 'mic_available', False)
    if mic_available:
        logger.info("Microphone detected — voice input ENABLED.")
    else:
        logger.warning("Microphone NOT detected — voice input DISABLED. Jarvis running in text-only mode.")

    try:
        from core.ui.agent_status import reset_agent_status
        reset_agent_status()
    except Exception as e:
        logger.error(f"Error resetting agent status: {e}")

    start_agent_panel()
    start_stt_popup()
    start_baileys_server()
    start_watchdog()
    start_mobile_bridge()
    start_mcp_service()

    def start_gui_warmup_background():
        try:
            from tools.SystemTools.GuiTools import warmup_gui_system
            warmup_gui_system()
        except Exception as e:
            logger.warning(f"GUI system warmup failed: {e}")

    threading.Thread(target=start_gui_warmup_background, daemon=True).start()

    try:
        from core.brain.Memory.BehavioralEngine import behavioral_pattern_engine
    except Exception as e:
        logger.error(f"Error initializing Behavioral Pattern Engine: {e}")

    def start_rag_background():
        try:
            start_rag_engine()
        except Exception as e:
            logger.error(f"RAG engine startup failed: {e}")

    threading.Thread(target=start_rag_background, daemon=True).start()

    try:
        memory = ContextMemory()
    except Exception as e:
        logger.warning(f"Failed to initialize ContextMemory, using fallback: {e}")

        class FakeMemory:
            def get_fast_history_context(self): return "No recent conversation."
            def get_agentic_fast_context(self): return "<Recent_Context>\nNo recent conversation.\n</Recent_Context>"
            def get_ephemeral_context(self, mode="agentic", current_command=""): return ""
            def get_static_ephemeral_context(self, current_command=""): return ""
            def get_dynamic_ephemeral_context(self, current_command=""): return ""
            def add_message(self, role, text, metadata=None): pass
            preferences = {"likes": []}
            ephemeral = {}
            def set_pending_confirmation(self, task_data=None, ttl_seconds=90): pass
            def clear_pending_confirmation(self): pass
            def consume_pending_confirmation(self): return None
            def consume_silent_flag(self): return False
            def set_last_artifact(self, key, file_path, ttl_seconds=600): pass
            def set_ml_ephemeral(self, ml_payload, ttl_seconds=600): pass
            def get_and_clear_feedback(self): return ""
            def add_live_feedback(self, cmd): pass
            def catchup_summaries(self): pass

        memory = FakeMemory()

    def start_memory_catchup():
        try:
            if hasattr(memory, "catchup_summaries"):
                memory.catchup_summaries()
        except Exception as e:
            logger.error(f"Memory catch-up failed at startup: {e}")

    threading.Thread(target=start_memory_catchup, daemon=True).start()

    def start_proactive_background():
        try:
            start_proactive_agent(memory, is_jarvis_busy)
        except Exception as e:
            logger.error(f"Failed to start proactive agent: {e}")

    threading.Thread(target=start_proactive_background, daemon=True).start()

    if not no_wake and mic_available:
        try:
            stt.start_background_wake_word_listener()
        except Exception as e:
            logger.error(f"Failed to start wake word listener: {e}")
    elif not mic_available:
        logger.warning("Skipping wake word listener — microphone not available.")

    lock_console_window()

    _executor = ThreadPoolExecutor(max_workers=5)
    try:
        setup_hotkeys(_executor, memory)
        set_telegram_remote_context(_executor, memory)
        start_telegram_remote_service()
        terminal_ui.finish_boot_panel(state="ONLINE")

        if no_wake or not mic_available:
            logger.info("Jarvis running in background/text-only mode. Waiting for shutdown signal...")
            while _is_running:
                time.sleep(0.5)
        else:
            while _is_running:
                try:
                    if is_popup_active():
                        try:
                            hide_stt_popup()
                        except Exception:
                            pass
                        time.sleep(0.25)
                        continue
                    command = stt.listen()
                    if not _is_running:
                        break
                    if is_popup_active():
                        try:
                            hide_stt_popup()
                        except Exception:
                            pass
                        continue
                    if not command:
                        continue
                    if command.strip().lower() in ["exit", "quit", "stop", "bye"]:
                        logger.info("Exit command received.")
                        break
                    try:
                        hide_stt_popup()
                    except Exception as e:
                        logger.error(f"Error hiding STT popup: {e}")

                    if is_jarvis_busy() and hasattr(memory, 'add_live_feedback'):
                        try:
                            memory.add_live_feedback(command)
                            terminal_ui.show_notice("Live Feedback (Voice)", command[:120], level="info")
                            interrupt.clear_interrupt()
                        except Exception as e:
                            logger.error(f"Failed to add live feedback: {e}")
                    else:
                        if _executor is not None and _is_running:
                            _executor.submit(main_command_processor, command, _executor, memory)
                        interrupt.clear_interrupt()
                except KeyboardInterrupt:
                    logger.info("Keyboard interrupt received.")
                    break
                except Exception as e:
                    logger.error(f"Error in main event loop: {e}")
                    continue
    finally:
        shutdown_jarvis(reason="Main event loop ended", exit_code=0)


def main() -> None:
    set_terminal_title("Jarvis")
    if platform.system() == "Windows" and os.environ.get("WT_SESSION"):
        time.sleep(0.08)
    get_console_hwnd()

    try:
        if handle_cli_commands():
            sys.exit(0)
    except KeyboardInterrupt:
        logger.info("Operation cancelled by user.")
        sys.exit(0)

    if is_jarvis_running():
        logger.error("Jarvis is ALREADY running in another terminal window!")
        logger.error("Please close the existing Jarvis instance before starting a new one.")
        sys.exit(1)

    lock_console_window()
    create_lock_file()

    if platform.system() == "Windows":
        try:
            import pystray
            from PIL import Image
            threading.Thread(target=start_tray_icon, daemon=True).start()
        except ImportError:
            pass

    run_jarvis()


if __name__ == "__main__":
    main()