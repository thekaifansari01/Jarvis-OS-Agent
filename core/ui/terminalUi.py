import ctypes
from ctypes import wintypes
import platform
import re
import sys
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Set, Tuple

from rich import box
from rich.console import Console, Group
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text

try:
    from core.logger.logger import console as shared_console
except Exception:
    shared_console = Console()


_ASCII_LOGO = [
    "     ██╗ █████╗ ██████╗ ██╗   ██╗██╗███████╗",
    "     ██║██╔══██╗██╔══██╗██║   ██║██║██╔════╝",
    "     ██║███████║██████╔╝██║   ██║██║███████╗",
    "██   ██║██╔══██║██╔══██╗╚██╗ ██╔╝██║╚════██║",
    "╚█████╔╝██║  ██║██║  ██║ ╚████╔╝ ██║███████║",
    " ╚════╝ ╚═╝  ╚═╝╚═╝  ╚═╝  ╚═══╝  ╚═╝╚══════╝",
]

_LOGO_GRADIENT = [
    "bold #7DD3FC",
    "bold #38BDF8",
    "bold #0EA5E9",
    "bold #0284C7",
    "bold #38BDF8",
    "bold #7DD3FC",
]

_SERVICE_LABELS: Dict[str, str] = {
    "agent_panel": "Agent Panel",
    "stt_popup": "STT Popup",
    "voice": "Voice / Mic",
    "baileys": "WhatsApp",
    "mobile_bridge": "Mobile Bridge",
    "mcp": "MCP Manager",
    "proactive": "Proactive",
    "telegram": "Telegram Bot",
    "rag_engine": "RAG Engine",
    "indexer": "Indexer",
    "unified_portal": "Unified Portal",
}

_TOTAL_BOOT_SERVICES = len(_SERVICE_LABELS)
_EMOTION_TAG_RE = re.compile(r"^\s*\[[a-zA-Z_ -]{2,24}\]\s*")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

_STD_INPUT_HANDLE = -10
_STD_OUTPUT_HANDLE = -11
_ENABLE_MOUSE_INPUT = 0x0010
_ENABLE_INSERT_MODE = 0x0020
_ENABLE_QUICK_EDIT_MODE = 0x0040
_ENABLE_EXTENDED_FLAGS = 0x0080
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
_INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

_kernel32 = None
if platform.system() == "Windows":
    try:
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
        _kernel32.GetStdHandle.restype = wintypes.HANDLE
        _kernel32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        _kernel32.GetConsoleMode.restype = wintypes.BOOL
        _kernel32.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        _kernel32.SetConsoleMode.restype = wintypes.BOOL
    except Exception:
        _kernel32 = None


def _ensure_console_nonblocking() -> None:
    if _kernel32 is None:
        return
    try:
        h_in = _kernel32.GetStdHandle(_STD_INPUT_HANDLE)
        if h_in and h_in != _INVALID_HANDLE_VALUE:
            in_mode = wintypes.DWORD()
            if _kernel32.GetConsoleMode(h_in, ctypes.byref(in_mode)):
                bad_flags = _ENABLE_QUICK_EDIT_MODE | _ENABLE_INSERT_MODE | _ENABLE_MOUSE_INPUT
                if (in_mode.value & bad_flags) or not (in_mode.value & _ENABLE_EXTENDED_FLAGS):
                    new_in_mode = (in_mode.value & ~bad_flags) | _ENABLE_EXTENDED_FLAGS
                    _kernel32.SetConsoleMode(h_in, new_in_mode)

        h_out = _kernel32.GetStdHandle(_STD_OUTPUT_HANDLE)
        if h_out and h_out != _INVALID_HANDLE_VALUE:
            out_mode = wintypes.DWORD()
            if _kernel32.GetConsoleMode(h_out, ctypes.byref(out_mode)):
                if not (out_mode.value & _ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                    _kernel32.SetConsoleMode(
                        h_out,
                        out_mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING,
                    )
    except Exception:
        pass


class TerminalUI:
    def __init__(self, console: Console):
        self.console = console
        self._lock = threading.RLock()
        self._services: Dict[str, Tuple[str, str]] = {}
        self._boot_completed_keys: Set[str] = set()
        self._boot_start_ts: float = time.perf_counter()
        self._portal_url = "http://127.0.0.1:8000"
        self._boot_header_printed = False
        self._core_boot_done = False
        self._boot_fully_done = False
        self._verbose = False
        self._debug = False
        _ensure_console_nonblocking()

    def set_mode(self, verbose: bool = False, debug: bool = False) -> None:
        with self._lock:
            self._debug = bool(debug)
            self._verbose = bool(verbose) and not self._debug

    def is_verbose(self) -> bool:
        return self._verbose

    def is_debug(self) -> bool:
        return self._debug

    @staticmethod
    def _clean_response_text(text: str) -> str:
        if not text:
            return ""
        return _EMOTION_TAG_RE.sub("", str(text).strip(), count=1).strip()

    @staticmethod
    def _sanitize_inline(text: object, max_len: int = 0) -> str:
        cleaned = _ANSI_ESCAPE_RE.sub("", str(text or ""))
        cleaned = cleaned.replace("\r", " ").replace("\n", " ").strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        if max_len > 3 and len(cleaned) > max_len:
            return cleaned[: max_len - 3] + "..."
        return cleaned

    @staticmethod
    def _format_duration(seconds: Optional[float]) -> str:
        if seconds is None or seconds < 0:
            return ""
        if seconds < 1.0:
            return f"{seconds * 1000:.0f}ms"
        return f"{seconds:.1f}s"

    @staticmethod
    def _timestamp() -> str:
        return datetime.now().strftime("%H:%M:%S")

    def _flush_output(self) -> None:
        try:
            out_file = getattr(self.console, "file", None)
            if out_file is not None and hasattr(out_file, "flush"):
                out_file.flush()
            elif hasattr(sys.stdout, "flush"):
                sys.stdout.flush()
        except Exception:
            pass

    def _emit(self, renderable) -> None:
        _ensure_console_nonblocking()
        self.console.print(renderable)
        self._flush_output()

    def _clear_screen_in_process(self) -> None:
        _ensure_console_nonblocking()
        try:
            out_file = getattr(self.console, "file", None) or sys.stdout
            out_file.write("\x1b[3J\x1b[2J\x1b[H")
            out_file.flush()
        except Exception:
            try:
                self.console.clear()
            except Exception:
                pass

    def _boot_percent(self) -> int:
        if _TOTAL_BOOT_SERVICES <= 0:
            return 100
        return min(100, int(round((len(self._boot_completed_keys) / _TOTAL_BOOT_SERVICES) * 100)))

    def _build_header_panel(self) -> Panel:
        try:
            term_width = getattr(self.console, "width", 100) or 100
        except Exception:
            term_width = 100

        mode_label = "DEBUG" if self._debug else ("VERBOSE" if self._verbose else "")
        mode_style = "bold #F87171" if self._debug else "bold #FBBF24"

        if term_width < 82:
            title = Text("J A R V I S", style="bold #38BDF8")
            if mode_label:
                title.append(f"  [{mode_label}]", style=mode_style)
            meta = Text()
            meta.append("Hotkey ", style="#94A3B8")
            meta.append("Ctrl+Shift+J", style="bold #F8FAFC")
            meta.append(" · ", style="#475569")
            meta.append(self._portal_url, style="#38BDF8")
            meta.append(" · ", style="#475569")
            meta.append("Ctrl+C", style="#E2E8F0")
            body = Group(Padding(title, (0, 1, 1, 1)), Padding(meta, (0, 1, 0, 1)))
            return Panel(
                body,
                box=box.ROUNDED,
                border_style="#475569",
                padding=(0, 1),
                expand=True,
            )

        logo_text = Text()
        for idx, line in enumerate(_ASCII_LOGO):
            style = _LOGO_GRADIENT[idx % len(_LOGO_GRADIENT)]
            logo_text.append(line, style=style)
            if idx < len(_ASCII_LOGO) - 1:
                logo_text.append("\n")

        meta = Text()
        meta.append("Hotkey ", style="#94A3B8")
        meta.append("Ctrl+Shift+J", style="bold #F8FAFC")
        meta.append("   ·   ", style="#475569")
        meta.append("Portal ", style="#94A3B8")
        meta.append(self._portal_url, style="#38BDF8")
        meta.append("   ·   ", style="#475569")
        meta.append("Exit ", style="#94A3B8")
        meta.append("Ctrl+C", style="#E2E8F0")
        if mode_label:
            meta.append("   ·   ", style="#475569")
            meta.append("Mode ", style="#94A3B8")
            meta.append(mode_label, style=mode_style)

        body = Group(
            Padding(logo_text, (0, 1, 1, 1)),
            Padding(meta, (0, 1, 0, 1)),
        )
        return Panel(
            body,
            box=box.ROUNDED,
            border_style="#475569",
            padding=(1, 2),
            expand=False,
        )

    def render_header(self, state: str = "BOOTING", clear: bool = True) -> None:
        with self._lock:
            try:
                if clear:
                    self._clear_screen_in_process()
                self._emit(self._build_header_panel())
            except Exception:
                pass

    def start_boot_panel(self) -> None:
        with self._lock:
            try:
                if self._boot_header_printed:
                    return
                self._boot_header_printed = True
                self._boot_start_ts = time.perf_counter()
                self._boot_completed_keys.clear()
                self._services.clear()
                self._core_boot_done = False
                self._boot_fully_done = False
                title = Text()
                title.append("  [  0%] ", style="bold #64748B")
                title.append("◌ ", style="bold #FBBF24")
                title.append("Booting Jarvis services...", style="bold #CBD5E1")
                self._emit(title)
            except Exception:
                pass

    def set_portal_url(self, url: str) -> None:
        with self._lock:
            if url:
                self._portal_url = str(url).strip()

    def set_service_status(self, key: str, status: str, detail: str = "") -> None:
        with self._lock:
            try:
                clean_detail = self._sanitize_inline(detail, max_len=64)
                prev = self._services.get(key)
                self._services[key] = (status, clean_detail)
                if status == "starting":
                    _ensure_console_nonblocking()
                    return
                if prev == (status, clean_detail):
                    return

                label = _SERVICE_LABELS.get(key, str(key))
                is_first_boot_completion = (
                    not self._boot_fully_done
                    and key in _SERVICE_LABELS
                    and key not in self._boot_completed_keys
                    and status in ("ready", "skipped", "failed")
                )

                pct = None
                if is_first_boot_completion:
                    self._boot_completed_keys.add(key)
                    pct = self._boot_percent()

                line = Text()
                if pct is not None:
                    pct_style = "bold #34D399" if pct >= 100 else "bold #38BDF8"
                    line.append(f"  [{pct:>3d}%] ", style=pct_style)
                else:
                    line.append("  ")

                if status == "ready":
                    line.append("● ", style="bold #34D399")
                    line.append(f"{label:<16}", style="#E2E8F0")
                    line.append(clean_detail or "ready", style="#94A3B8")
                elif status == "skipped":
                    line.append("○ ", style="#64748B")
                    line.append(f"{label:<16}", style="#64748B")
                    line.append(clean_detail or "skipped", style="#64748B")
                elif status == "failed":
                    line.append("✖ ", style="bold #F87171")
                    line.append(f"{label:<16}", style="#FCA5A5")
                    line.append(clean_detail or "failed", style="#F87171")
                else:
                    return
                self._emit(line)

                if (
                    is_first_boot_completion
                    and self._core_boot_done
                    and not self._boot_fully_done
                    and len(self._boot_completed_keys) >= _TOTAL_BOOT_SERVICES
                ):
                    self._boot_fully_done = True
                    elapsed = time.perf_counter() - self._boot_start_ts
                    done_line = Text()
                    done_line.append("\n  ● ", style="bold #34D399")
                    done_line.append("All Systems Ready", style="bold #F8FAFC")
                    done_line.append(f"  (100% · {elapsed:.1f}s)", style="#94A3B8")
                    done_line.append("\n")
                    self._emit(done_line)
            except Exception:
                pass

    def finish_boot_panel(self, state: str = "ONLINE") -> None:
        with self._lock:
            try:
                if self._core_boot_done:
                    return
                self._core_boot_done = True
                pct = self._boot_percent()
                elapsed = time.perf_counter() - self._boot_start_ts
                ready_line = Text()
                ready_line.append("\n  ● ", style="bold #34D399")
                if pct >= 100:
                    self._boot_fully_done = True
                    ready_line.append("Jarvis Online", style="bold #F8FAFC")
                    ready_line.append(f"  (100% · {elapsed:.1f}s)", style="#94A3B8")
                else:
                    ready_line.append("Jarvis Online", style="bold #F8FAFC")
                    ready_line.append(f"  ({pct}% · background sync active)", style="#94A3B8")
                ready_line.append("   ·   ", style="#475569")
                ready_line.append("Minimize to hide in tray", style="#94A3B8")
                ready_line.append("\n")
                self._emit(ready_line)
            except Exception:
                pass

    def show_user_command(self, command: str, source: str = "voice") -> None:
        with self._lock:
            try:
                src = self._sanitize_inline(source or "voice").replace("_", " ").upper()
                raw_lines = [
                    self._sanitize_inline(ln)
                    for ln in str(command or "").strip().splitlines()
                    if ln.strip()
                ]
                if not raw_lines:
                    display_cmd = ""
                    extra_lines = 0
                else:
                    first = raw_lines[0]
                    if len(first) > 180:
                        first = first[:177] + "..."
                    display_cmd = first
                    extra_lines = len(raw_lines) - 1

                header = Text()
                header.append("\n")
                header.append("❯ ", style="bold #38BDF8")
                header.append(display_cmd, style="bold #F8FAFC")
                if extra_lines > 0:
                    header.append(f"  (+{extra_lines} lines)", style="#94A3B8")
                header.append(f"   [{src} · {self._timestamp()}]", style="#64748B")
                self._emit(header)
            except Exception:
                pass

    def show_route(
        self,
        route: str,
        domains: Optional[List[str]] = None,
        latency_ms: Optional[float] = None,
        source: str = "",
    ) -> None:
        with self._lock:
            try:
                route_upper = self._sanitize_inline(route or "FAST").upper()
                is_agentic = route_upper == "AGENTIC"
                pill_style = "bold #A78BFA" if is_agentic else "bold #38BDF8"
                line = Text()
                line.append("  ┌ ", style="#475569")
                line.append(route_upper, style=pill_style)
                if latency_ms is not None:
                    line.append(f" · {latency_ms:.0f}ms", style="#64748B")
                if domains:
                    clean_domains = [
                        self._sanitize_inline(d)
                        for d in domains
                        if d and d != "general_none"
                    ]
                    if clean_domains:
                        line.append(f" · {', '.join(clean_domains)}", style="#94A3B8")
                clean_src = self._sanitize_inline(source)
                if clean_src and clean_src not in ("tier1",):
                    line.append(f" · {clean_src}", style="#64748B")
                self._emit(line)
            except Exception:
                pass

    def show_thought(
        self,
        thought: str,
        step: Optional[int] = None,
        total_steps: Optional[int] = None,
    ) -> None:
        if not self._verbose or self._debug:
            return
        with self._lock:
            try:
                clean = self._sanitize_inline(thought, max_len=116)
                if not clean:
                    return
                line = Text()
                line.append("  │  ", style="#475569")
                line.append("◇ ", style="#A78BFA")
                if step is not None and total_steps is not None:
                    line.append(f"[{step}/{total_steps}] ", style="#64748B")
                line.append(clean, style="italic #94A3B8")
                self._emit(line)
            except Exception:
                pass

    def show_tool_event(
        self,
        tool_name: str,
        detail: str = "",
        status: str = "ok",
        step: Optional[int] = None,
        total_steps: Optional[int] = None,
        duration_s: Optional[float] = None,
        error_detail: str = "",
    ) -> None:
        if status == "running" and not self._verbose:
            return
        with self._lock:
            try:
                line = Text()
                line.append("  ├─ ", style="#475569")
                if status == "ok":
                    line.append("✓ ", style="bold #34D399")
                elif status == "error":
                    line.append("✖ ", style="bold #F87171")
                elif status == "cancelled":
                    line.append("⊘ ", style="bold #FBBF24")
                elif status == "escalate":
                    line.append("↳ ", style="bold #A78BFA")
                else:
                    line.append("◌ ", style="bold #38BDF8")

                line.append(self._sanitize_inline(tool_name), style="#E2E8F0")
                clipped = self._sanitize_inline(detail, max_len=84)
                if clipped:
                    line.append(f" · {clipped}", style="#94A3B8")
                dur_str = self._format_duration(duration_s)
                if dur_str:
                    line.append(f" · {dur_str}", style="#64748B")
                if step is not None and total_steps is not None:
                    line.append(f"  ({step}/{total_steps})", style="#64748B")
                self._emit(line)

                if status == "error" and error_detail:
                    clean_err = self._sanitize_inline(error_detail, max_len=140)
                    if clean_err:
                        err_line = Text()
                        err_line.append("  │    ↳ ", style="#475569")
                        err_line.append(clean_err, style="#FCA5A5")
                        self._emit(err_line)
            except Exception:
                pass

    def show_confirmation(
        self,
        platform_name: str,
        recipient: str,
        state: str = "waiting",
        detail: str = "",
    ) -> None:
        with self._lock:
            try:
                plat = self._sanitize_inline(platform_name or "action").upper()
                target = self._sanitize_inline(recipient or "", max_len=64)
                extra = self._sanitize_inline(detail or "", max_len=80)
                line = Text()
                line.append("  ├─ ", style="#475569")
                if state == "waiting":
                    line.append("⏸ ", style="bold #FBBF24")
                    line.append("Waiting approval", style="#FDE68A")
                elif state == "approved":
                    line.append("✓ ", style="bold #34D399")
                    line.append("Approved", style="#A7F3D0")
                elif state == "timeout":
                    line.append("✖ ", style="bold #F87171")
                    line.append("Approval timed out", style="#FCA5A5")
                else:
                    line.append("⊘ ", style="bold #F87171")
                    line.append("Cancelled", style="#FCA5A5")

                target_part = f" -> {target}" if target else ""
                line.append(f" · {plat}{target_part}", style="#94A3B8")
                if extra:
                    line.append(f" ({extra})", style="#64748B")
                self._emit(line)
            except Exception:
                pass

    def show_ask_user(self, question: str, reply: Optional[str] = None) -> None:
        with self._lock:
            try:
                line = Text()
                line.append("  ├─ ", style="#475569")
                if reply is None:
                    line.append("? ", style="bold #FBBF24")
                    line.append("Waiting for reply", style="#FDE68A")
                    q_clean = self._sanitize_inline(question, max_len=84)
                    if q_clean:
                        line.append(f" · {q_clean}", style="#94A3B8")
                else:
                    line.append("↳ ", style="bold #34D399")
                    line.append("User replied", style="#E2E8F0")
                    r_clean = self._sanitize_inline(reply, max_len=84)
                    if r_clean:
                        line.append(f" · {r_clean}", style="#94A3B8")
                    else:
                        line.append(" · (dismissed)", style="#64748B")
                self._emit(line)
            except Exception:
                pass

    def show_response(
        self,
        text: str,
        brain: str = "FAST",
        steps: Optional[int] = None,
        tokens: Optional[int] = None,
        elapsed_s: Optional[float] = None,
        tags: Optional[List[str]] = None,
    ) -> None:
        with self._lock:
            try:
                cleaned = self._clean_response_text(text) or "[silent execution]"
                clean_brain = self._sanitize_inline(brain or "FAST")
                is_agentic = "AGENTIC" in clean_brain.upper()
                accent = "bold #A78BFA" if is_agentic else "bold #38BDF8"

                header = Text()
                header.append("  └─ ", style="#475569")
                header.append("● ", style=accent)
                header.append("Jarvis", style="bold #F8FAFC")

                meta_parts = [clean_brain.lower()]
                if tags:
                    for tag in tags:
                        t_clean = self._sanitize_inline(tag)
                        if t_clean and t_clean not in meta_parts:
                            meta_parts.append(t_clean)
                if steps is not None:
                    meta_parts.append(f"{steps} step" if steps == 1 else f"{steps} steps")
                if tokens is not None and tokens > 0:
                    tok_str = f"{tokens / 1000:.1f}k tok" if tokens >= 1000 else f"{tokens} tok"
                    meta_parts.append(tok_str)
                if elapsed_s is not None:
                    meta_parts.append(f"{elapsed_s:.1f}s")

                header.append(f"  ({' · '.join(meta_parts)})", style="#94A3B8")
                _ensure_console_nonblocking()
                self.console.print(header)
                self.console.print(Padding(Markdown(cleaned), (0, 2, 1, 5)))
                self._flush_output()
            except Exception:
                pass

    def show_proactive(self, category: str, message: str) -> None:
        with self._lock:
            try:
                clean_cat = self._sanitize_inline(category or "Alert", max_len=36)
                clean_msg = self._sanitize_inline(self._clean_response_text(message), max_len=140)
                if not clean_msg:
                    return
                line = Text()
                line.append("  ◈ ", style="bold #C084FC")
                line.append(f"Proactive · {clean_cat}", style="bold #E9D5FF")
                line.append(f" · {clean_msg}", style="#CBD5E1")
                line.append(f"  [{self._timestamp()}]", style="#64748B")
                self._emit(line)
            except Exception:
                pass

    def show_verbose(self, title: str, message: str, level: str = "info") -> None:
        if not self._verbose or self._debug:
            return
        self.show_notice(title, message, level=level)

    def show_notice(self, title: str, message: str, level: str = "info") -> None:
        with self._lock:
            try:
                clean_title = self._sanitize_inline(title, max_len=40)
                clean_msg = self._sanitize_inline(message, max_len=140)
                line = Text()
                if level == "error":
                    line.append("  ✖ ", style="bold #F87171")
                    line.append(clean_title, style="bold #FCA5A5")
                    line.append(f" · {clean_msg}", style="#F87171")
                elif level == "warning":
                    line.append("  ▲ ", style="bold #FBBF24")
                    line.append(clean_title, style="bold #FDE68A")
                    line.append(f" · {clean_msg}", style="#CBD5E1")
                elif level == "success":
                    line.append("  ● ", style="bold #34D399")
                    line.append(clean_title, style="bold #A7F3D0")
                    line.append(f" · {clean_msg}", style="#CBD5E1")
                elif level == "proactive":
                    line.append("  ◈ ", style="bold #C084FC")
                    line.append(clean_title, style="bold #E9D5FF")
                    line.append(f" · {clean_msg}", style="#CBD5E1")
                else:
                    line.append("  · ", style="bold #38BDF8")
                    line.append(clean_title, style="bold #BAE6FD")
                    line.append(f" · {clean_msg}", style="#94A3B8")
                self._emit(line)
            except Exception:
                pass

    def show_shutdown(self, reason: str = "") -> None:
        with self._lock:
            try:
                clean_reason = self._sanitize_inline(reason, max_len=100)
                line = Text()
                line.append("\n  ● ", style="bold #FBBF24")
                line.append("Shutting down Jarvis", style="bold #F8FAFC")
                if clean_reason:
                    line.append(f" · {clean_reason}", style="#94A3B8")
                line.append("\n")
                self._emit(line)
            except Exception:
                pass


terminal_ui = TerminalUI(shared_console)