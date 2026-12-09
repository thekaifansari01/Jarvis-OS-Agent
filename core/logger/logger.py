import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from rich.logging import RichHandler
from rich.console import Console
from rich.theme import Theme
from core.brain.config import CONFIG

jarvis_theme = Theme({
    "info": "cyan",
    "warning": "yellow",
    "error": "bold red",
    "critical": "bold white on red",
    "success": "bold green"
})

console = Console(theme=jarvis_theme)

_PLAIN_CONSOLE = os.getenv("JARVIS_PLAIN_CONSOLE", "").strip().lower() in ("1", "true", "yes")
_DISABLE_FILE_LOG = os.getenv("JARVIS_DISABLE_FILE_LOG", "").strip().lower() in ("1", "true", "yes")

if _PLAIN_CONSOLE:
    _console_handler = logging.StreamHandler(sys.stdout)
    _console_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] [%(module)s] %(message)s")
    )
else:
    _console_handler = RichHandler(
        console=console,
        rich_tracebacks=True,
        markup=False,
        show_path=False
    )

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="[%X]",
    handlers=[_console_handler]
)

logger = logging.getLogger("rich")
_console_logging_enabled = True

_NOISY_LOGGERS = (
    "httpx",
    "httpcore",
    "urllib3",
    "comtypes",
    "sentence_transformers",
    "chromadb",
    "werkzeug",
    "googleapiclient.discovery_cache",
)

for _noisy_logger in _NOISY_LOGGERS:
    logging.getLogger(_noisy_logger).setLevel(logging.WARNING)

_UI_IGNORED_LOGGERS = {
    "httpx",
    "httpcore",
    "urllib3",
    "comtypes",
    "sentence_transformers",
    "chromadb",
    "werkzeug",
    "googleapiclient",
    "telethon",
    "asyncio",
    "uvicorn",
    "websockets",
    "PIL",
    "matplotlib",
    "numba",
    "torch",
    "transformers",
    "huggingface_hub",
    "filelock",
    "charset_normalizer",
    "aiohttp",
}

_MODULE_TITLE_MAP = {
    "AgenticBrain": "Agentic",
    "FastBrain": "FastBrain",
    "Processor": "Router",
    "executor": "Executor",
    "BackgroundServices": "Services",
    "ServiceWatchdog": "Watchdog",
    "TelegramRemoteBot": "Telegram",
    "HotKeyManager": "Hotkey",
    "proactive_agent": "Proactive",
    "Memory": "Memory",
    "LifetimeMemory": "LTM",
    "BehavioralEngine": "Behavioral",
    "CommandHandler": "Command",
    "RagEngine": "RAG",
    "MCPManager": "MCP",
    "main": "System",
}


class _SafeRotatingFileHandler(RotatingFileHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._rollover_retry_after = 0.0

    def shouldRollover(self, record):
        if time.monotonic() < self._rollover_retry_after:
            return 0
        return super().shouldRollover(record)

    def doRollover(self):
        try:
            super().doRollover()
            self._rollover_retry_after = 0.0
        except (PermissionError, OSError):
            self._rollover_retry_after = time.monotonic() + 30.0
            if self.stream is None or getattr(self.stream, "closed", False):
                try:
                    self.stream = self._open()
                except Exception:
                    pass


class _TerminalUILogHandler(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.ERROR)
        self._enabled = False
        self._callback = None
        self._lock = threading.Lock()
        self._local = threading.local()
        self._recent = {}
        self._window_ts = []

    def configure(self, callback=None, enabled: bool = True, verbose: bool = False) -> None:
        with self._lock:
            if callback is not None:
                self._callback = callback
            self._enabled = bool(enabled)
            self.setLevel(logging.WARNING if verbose else logging.ERROR)

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

    def emit(self, record: logging.LogRecord) -> None:
        if not self._enabled or _console_logging_enabled:
            return
        if getattr(record, "ui_shown", False):
            return
        if getattr(self._local, "in_emit", False):
            return

        root_name = (record.name or "").split(".")[0]
        if root_name in _UI_IGNORED_LOGGERS and record.levelno < logging.ERROR:
            return

        try:
            raw_msg = record.getMessage() or ""
        except Exception:
            raw_msg = str(record.msg or "")

        first_line = ""
        for ln in str(raw_msg).splitlines():
            stripped = ln.strip()
            if stripped:
                first_line = stripped
                break

        if not first_line and record.exc_info and record.exc_info[1]:
            first_line = f"{type(record.exc_info[1]).__name__}: {record.exc_info[1]}"
        if not first_line:
            return

        now = time.monotonic()
        dedup_key = (record.levelno, record.module, first_line[:120])

        with self._lock:
            if not self._enabled:
                return
            last_seen = self._recent.get(dedup_key, 0.0)
            if (now - last_seen) < 3.0:
                return
            self._window_ts = [ts for ts in self._window_ts if (now - ts) < 2.0]
            if len(self._window_ts) >= 12:
                return
            self._recent[dedup_key] = now
            self._window_ts.append(now)
            if len(self._recent) > 200:
                cutoff = now - 10.0
                self._recent = {k: v for k, v in self._recent.items() if v >= cutoff}
            cb = self._callback

        if cb is None:
            try:
                from core.ui.terminalUi import terminal_ui
                cb = terminal_ui.show_notice
                with self._lock:
                    self._callback = cb
            except Exception:
                return

        if record.levelno >= logging.ERROR:
            ui_level = "error"
        elif record.levelno >= logging.WARNING:
            ui_level = "warning"
        else:
            ui_level = "info"

        title = _MODULE_TITLE_MAP.get(record.module, record.module or "System")

        self._local.in_emit = True
        try:
            cb(title, first_line[:140], level=ui_level)
        except Exception:
            pass
        finally:
            self._local.in_emit = False


_ui_bridge_handler = _TerminalUILogHandler()
logging.getLogger().addHandler(_ui_bridge_handler)


def set_console_logging(enabled: bool, level: int = logging.INFO) -> None:
    global _console_logging_enabled
    _console_logging_enabled = bool(enabled)
    _console_handler.setLevel(level if enabled else logging.CRITICAL + 10)


def configure_ui_log_bridge(callback=None, enabled: bool = True, verbose: bool = False) -> None:
    _ui_bridge_handler.configure(callback=callback, enabled=enabled, verbose=verbose)


def set_ui_log_bridge_enabled(enabled: bool) -> None:
    _ui_bridge_handler.set_enabled(enabled)


def get_active_log_file() -> Path:
    override = os.getenv("JARVIS_LOG_FILE", "").strip()
    return Path(override) if override else Path(CONFIG["LOG_FILE"])


file_handler = None
if not _DISABLE_FILE_LOG:
    try:
        log_path = get_active_log_file()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = _SafeRotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
            delay=True,
        )
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] [%(module)s] %(message)s")
        )
        logging.getLogger().addHandler(file_handler)
    except Exception as exc:
        logger.exception("Failed to configure file logging: %s", exc)


def log_unhandled_exception(exc_type, exc_value, exc_traceback):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    logger.critical("Unhandled exception", exc_info=(exc_type, exc_value, exc_traceback))


def log_thread_exception(args):
    if issubclass(args.exc_type, (KeyboardInterrupt, SystemExit)):
        return
    t_name = getattr(args.thread, "name", "Thread")
    logger.critical(
        "Unhandled thread exception (%s)",
        t_name,
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


sys.excepthook = log_unhandled_exception
threading.excepthook = log_thread_exception