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
from rich.live import Live
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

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

_SERVICE_ORDER: List[str] = list(_SERVICE_LABELS.keys())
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

_CYAN = "#00D4FF"
_SKY = "#38BDF8"
_COBALT = "#1D6BFF"
_VIOLET = "#7C6CF6"
_LAVENDER = "#C4B5FD"
_MINT = "#34D399"
_AMBER = "#F59E0B"
_AMBER_SOFT = "#FDE68A"
_CORAL = "#F87171"
_CORAL_SOFT = "#FCA5A5"
_BORDER = "#24324A"
_DIVIDER = "#1E293B"
_TEXT_BRIGHT = "#F8FAFC"
_TEXT_MAIN = "#E2E8F0"
_TEXT_SUB = "#94A3B8"
_TEXT_DIM = "#64748B"
_TEXT_FAINT = "#475569"

_JARVIS_UI_THEME = Theme({
    "markdown.h1": f"bold {_CYAN}",
    "markdown.h2": f"bold {_SKY}",
    "markdown.h3": f"bold {_LAVENDER}",
    "markdown.h4": f"bold {_TEXT_BRIGHT}",
    "markdown.paragraph": _TEXT_MAIN,
    "markdown.strong": f"bold {_TEXT_BRIGHT}",
    "markdown.em": f"italic {_LAVENDER}",
    "markdown.code": f"bold {_CYAN} on #0B192C",
    "markdown.code_block": f"{_TEXT_MAIN} on #0B1220",
    "markdown.link": f"underline {_SKY}",
    "markdown.link_url": _TEXT_SUB,
    "markdown.item.bullet": f"bold {_CYAN}",
    "markdown.item.number": f"bold {_VIOLET}",
    "markdown.block_quote": f"italic {_TEXT_SUB}",
    "markdown.hr": _BORDER,
    "info": _SKY,
    "warning": _AMBER,
    "error": f"bold {_CORAL}",
    "critical": "bold #FFFFFF on #DC2626",
    "success": f"bold {_MINT}",
})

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


def _ensure_console_nonblocking() -> bool:
    vt_enabled = platform.system() != "Windows"
    if _kernel32 is None:
        return vt_enabled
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
                    if _kernel32.SetConsoleMode(
                        h_out,
                        out_mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING,
                    ):
                        vt_enabled = True
                else:
                    vt_enabled = True
    except Exception:
        pass
    return vt_enabled


def _build_ui_console() -> Console:
    vt_ok = _ensure_console_nonblocking()
    is_tty = bool(getattr(sys.stdout, "isatty", lambda: False)())
    if is_tty and vt_ok:
        try:
            return Console(
                theme=_JARVIS_UI_THEME,
                color_system="truecolor",
                force_terminal=True,
                legacy_windows=False,
            )
        except Exception:
            pass
    try:
        return Console(theme=_JARVIS_UI_THEME)
    except Exception:
        return shared_console


def _lerp_rgb(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> str:
    t_c = max(0.0, min(1.0, float(t)))
    r = int(round(c1[0] + (c2[0] - c1[0]) * t_c))
    g = int(round(c1[1] + (c2[1] - c1[1]) * t_c))
    b = int(round(c1[2] + (c2[2] - c1[2]) * t_c))
    return f"#{r:02X}{g:02X}{b:02X}"


def _brand_hex(t: float) -> str:
    t_c = max(0.0, min(1.0, float(t)))
    if t_c <= 0.52:
        return _lerp_rgb((0, 212, 255), (29, 107, 255), t_c / 0.52)
    return _lerp_rgb((29, 107, 255), (124, 108, 246), (t_c - 0.52) / 0.48)


def _brand_shadow_hex(t: float) -> str:
    t_c = max(0.0, min(1.0, float(t)))
    if t_c <= 0.52:
        return _lerp_rgb((11, 82, 122), (24, 58, 138), t_c / 0.52)
    return _lerp_rgb((24, 58, 138), (58, 48, 136), (t_c - 0.52) / 0.48)


def _render_brand_logo() -> Text:
    text = Text()
    n_rows = max(1, len(_ASCII_LOGO) - 1)
    max_cols = max((len(ln) for ln in _ASCII_LOGO), default=1)
    n_cols = max(1, max_cols - 1)

    for r_idx, line in enumerate(_ASCII_LOGO):
        for c_idx, ch in enumerate(line):
            if ch == " ":
                text.append(" ")
                continue
            t = (c_idx / float(n_cols)) * 0.80 + (r_idx / float(n_rows)) * 0.20
            if ch == "█":
                text.append(ch, style=f"bold {_brand_hex(t)}")
            else:
                text.append(ch, style=_brand_shadow_hex(t))
        if r_idx < len(_ASCII_LOGO) - 1:
            text.append("\n")
    return text


def _build_gradient_bar(pct: int, width: int = 24) -> Text:
    bar = Text()
    clamped = max(0, min(100, int(pct)))
    filled = int(round((clamped / 100.0) * width))
    denom = float(max(1, width - 1))
    for i in range(width):
        t = i / denom
        if i < filled:
            bar.append("━", style=_brand_hex(t))
        elif i == filled and 0 < clamped < 100:
            bar.append("╸", style=_brand_hex(t))
        else:
            bar.append("─", style=_DIVIDER)
    return bar


def _build_gradient_rule(width: int) -> Text:
    rule = Text()
    w = max(24, int(width))
    accent_len = min(14, max(6, w // 6))
    for i in range(accent_len):
        rule.append("─", style=_brand_hex(i / float(max(1, accent_len - 1))))
    if w > accent_len:
        rule.append("─" * (w - accent_len), style=_DIVIDER)
    return rule


class TerminalUI:
    def __init__(self, console: Optional[Console] = None):
        self.console = console if console is not None else _build_ui_console()
        self._lock = threading.RLock()
        self._services: Dict[str, Tuple[str, str]] = {}
        self._boot_completed_keys: Set[str] = set()
        self._boot_start_ts: float = time.perf_counter()
        self._portal_url = "http://127.0.0.1:8000"
        self._header_state = "BOOTING"
        self._boot_header_printed = False
        self._core_boot_done = False
        self._boot_fully_done = False
        self._live: Optional[Live] = None
        self._active_rail_color = _COBALT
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

    def _term_width(self) -> int:
        try:
            return int(getattr(self.console, "width", 100) or 100)
        except Exception:
            return 100

    def _card_width(self) -> int:
        tw = self._term_width()
        return max(56, min(tw - 2, 92))

    def _can_use_live(self) -> bool:
        if self._debug:
            return False
        return bool(getattr(self.console, "is_terminal", False))

    def _flush_output(self) -> None:
        try:
            out_file = getattr(self.console, "file", None)
            if out_file is not None and hasattr(out_file, "flush"):
                out_file.flush()
            elif hasattr(sys.stdout, "flush"):
                sys.stdout.flush()
        except Exception:
            pass

    def _stop_live_locked(self) -> None:
        if self._live is not None:
            try:
                self._live.stop()
            except Exception:
                pass
            self._live = None

    def _emit(self, renderable) -> None:
        _ensure_console_nonblocking()
        if self._live is not None:
            try:
                self._live.console.print(renderable)
                self._flush_output()
                return
            except Exception:
                self._stop_live_locked()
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

    def _build_header_panel(self, state: str = "BOOTING") -> Panel:
        tw = self._term_width()
        state_up = self._sanitize_inline(state or "BOOTING").upper()
        is_online = state_up == "ONLINE"
        mode_label = "DEBUG" if self._debug else ("VERBOSE" if self._verbose else "")

        title_text = Text()
        title_text.append("◈ ", style=f"bold {_CYAN}")
        title_text.append("JARVIS", style=f"bold {_TEXT_BRIGHT}")
        title_text.append(" OS", style=f"bold {_VIOLET}")

        subtitle_text = Text()
        subtitle_text.append("Autonomous Dual-Brain Agent", style=_TEXT_DIM)

        if tw < 86:
            head = Text()
            word = "J A R V I S"
            for i, ch in enumerate(word):
                head.append(ch, style=f"bold {_brand_hex(i / float(max(1, len(word) - 1)))}")
            head.append("   ")
            if is_online:
                head.append("● ONLINE", style=f"bold {_CYAN}")
            else:
                head.append("◌ BOOTING", style=f"bold {_AMBER}")
            if mode_label:
                m_style = f"bold {_CORAL_SOFT} on #31151B" if self._debug else f"bold {_AMBER_SOFT} on #2B2110"
                head.append("  ")
                head.append(f" {mode_label} ", style=m_style)

            meta = Text()
            meta.append("Voice ", style=_TEXT_DIM)
            meta.append("Ctrl+Shift+Space", style=f"bold {_TEXT_MAIN}")
            meta.append("  ·  ", style=_TEXT_FAINT)
            meta.append("Input ", style=_TEXT_DIM)
            meta.append("Ctrl+Shift+J", style=f"bold {_TEXT_MAIN}")
            meta.append("\n")
            meta.append("Portal ", style=_TEXT_DIM)
            meta.append(self._portal_url, style=_SKY)
            meta.append("  ·  ", style=_TEXT_FAINT)
            meta.append("Exit ", style=_TEXT_DIM)
            meta.append("Ctrl+C", style=_TEXT_SUB)

            body = Group(Padding(head, (0, 1, 1, 1)), Padding(meta, (0, 1, 0, 1)))
            return Panel(
                body,
                title=title_text,
                title_align="left",
                subtitle=subtitle_text,
                subtitle_align="right",
                box=box.ROUNDED,
                border_style=_BORDER,
                padding=(0, 1),
                width=self._card_width(),
            )

        logo_block = _render_brand_logo()
        tagline = Text()
        tagline.append("AUTONOMOUS OS AGENT", style=f"bold {_TEXT_DIM}")
        tagline.append("  ·  ", style=_TEXT_FAINT)
        tagline.append("DUAL-BRAIN ENGINE", style=_VIOLET)
        left_col = Group(logo_block, Padding(tagline, (1, 0, 0, 1)))

        divider_lines = Text("\n".join(["│"] * 7), style=_DIVIDER)

        deck = Table.grid(padding=(0, 1))
        deck.add_column(style=_TEXT_DIM, width=7, no_wrap=True)
        deck.add_column(no_wrap=True)

        status_val = Text()
        if is_online:
            status_val.append("● ", style=f"bold {_CYAN}")
            status_val.append("ONLINE", style=f"bold {_TEXT_BRIGHT}")
        else:
            status_val.append("◌ ", style=f"bold {_AMBER}")
            status_val.append(state_up, style=f"bold {_AMBER_SOFT}")
        deck.add_row("State", status_val)

        voice_val = Text(" Ctrl+Shift+Space ", style=f"bold {_CYAN} on #0B2034")
        input_val = Text(" Ctrl+Shift+J ", style=f"bold {_TEXT_BRIGHT} on #14223B")
        portal_val = Text(self._portal_url, style=_SKY)
        exit_val = Text("Ctrl+C  ·  Minimize to tray", style=_TEXT_SUB)

        deck.add_row("Voice", voice_val)
        deck.add_row("Input", input_val)
        deck.add_row("Portal", portal_val)
        deck.add_row("Exit", exit_val)

        if mode_label:
            m_style = f"bold {_CORAL_SOFT} on #31151B" if self._debug else f"bold {_AMBER_SOFT} on #2B2110"
            deck.add_row("Mode", Text(f" {mode_label} ", style=m_style))

        layout = Table.grid(padding=(0, 2))
        layout.add_column()
        layout.add_column()
        layout.add_column(vertical="middle")
        layout.add_row(left_col, divider_lines, deck)

        return Panel(
            Padding(layout, (0, 1)),
            title=title_text,
            title_align="left",
            subtitle=subtitle_text,
            subtitle_align="right",
            box=box.ROUNDED,
            border_style=_BORDER,
            padding=(1, 1),
            width=self._card_width(),
        )

    def _format_service_cell(self, key: str) -> Text:
        label = _SERVICE_LABELS.get(key, key)
        status, detail = self._services.get(key, ("pending", ""))
        clean_det = self._sanitize_inline(detail, max_len=19)
        cell = Text(no_wrap=True)

        if status == "ready":
            cell.append("● ", style=f"bold {_CYAN}")
            cell.append(f"{label:<14}", style=_TEXT_MAIN)
            cell.append(clean_det or "ready", style=_TEXT_SUB)
        elif status == "skipped":
            cell.append("○ ", style=_TEXT_FAINT)
            cell.append(f"{label:<14}", style=_TEXT_DIM)
            cell.append(clean_det or "standby", style=_TEXT_FAINT)
        elif status == "failed":
            cell.append("✖ ", style=f"bold {_CORAL}")
            cell.append(f"{label:<14}", style=_CORAL_SOFT)
            cell.append(clean_det or "failed", style=_CORAL)
        elif status == "starting":
            cell.append("◌ ", style=f"bold {_SKY}")
            cell.append(f"{label:<14}", style=_TEXT_MAIN)
            cell.append(clean_det or "starting...", style=_TEXT_DIM)
        else:
            cell.append("· ", style=_TEXT_FAINT)
            cell.append(f"{label:<14}", style=_TEXT_FAINT)
            cell.append("queued", style=_TEXT_FAINT)
        return cell

    def _build_boot_panel(self, finalized: bool = False) -> Panel:
        pct = self._boot_percent()
        elapsed = max(0.0, time.perf_counter() - self._boot_start_ts)
        card_w = self._card_width()

        top = Text()
        if finalized:
            top.append("● ", style=f"bold {_CYAN}")
            top.append("Jarvis Online", style=f"bold {_TEXT_BRIGHT}")
            if pct >= 100:
                top.append(f"  ·  100%  ·  {elapsed:.1f}s", style=_TEXT_SUB)
            else:
                top.append(f"  ·  {pct}%  ·  {elapsed:.1f}s  ·  background sync active", style=_TEXT_SUB)
        else:
            top.append("◌ ", style=f"bold {_AMBER}")
            top.append("Initializing Services", style=f"bold {_TEXT_BRIGHT}")
            top.append(f"  ·  {elapsed:.1f}s", style=_TEXT_DIM)

        bar_width = 28 if card_w >= 80 else 18
        progress_row = Text()
        progress_row.append_text(_build_gradient_bar(pct, width=bar_width))
        pct_style = f"bold {_CYAN}" if pct >= 100 else f"bold {_SKY}"
        progress_row.append(f"  {pct:>3d}%", style=pct_style)

        ready_cnt = sum(1 for k, (st, _) in self._services.items() if k in _SERVICE_LABELS and st == "ready")
        fail_cnt = sum(1 for k, (st, _) in self._services.items() if k in _SERVICE_LABELS and st == "failed")
        progress_row.append(f"   ·   {ready_cnt} active", style=_TEXT_SUB)
        if fail_cnt > 0:
            progress_row.append(f"  ·  {fail_cnt} failed", style=f"bold {_CORAL}")

        if card_w >= 78:
            mid = (len(_SERVICE_ORDER) + 1) // 2
            left_keys = _SERVICE_ORDER[:mid]
            right_keys = _SERVICE_ORDER[mid:]
            grid = Table.grid(padding=(0, 3))
            grid.add_column(no_wrap=True)
            grid.add_column(no_wrap=True)
            for idx in range(mid):
                l_cell = self._format_service_cell(left_keys[idx])
                r_cell = self._format_service_cell(right_keys[idx]) if idx < len(right_keys) else Text("")
                grid.add_row(l_cell, r_cell)
        else:
            grid = Table.grid(padding=(0, 1))
            grid.add_column(no_wrap=True)
            for k in _SERVICE_ORDER:
                grid.add_row(self._format_service_cell(k))

        items = [top, progress_row, Padding(grid, (1, 0, 0, 0))]
        if finalized:
            foot = Text()
            foot.append("Ready for voice ", style=_TEXT_DIM)
            foot.append("“Jarvis”", style=f"bold {_CYAN}")
            foot.append("  ·  ", style=_TEXT_FAINT)
            foot.append("Ctrl+Shift+Space", style=_TEXT_SUB)
            foot.append("  ·  ", style=_TEXT_FAINT)
            foot.append("Ctrl+Shift+J", style=_TEXT_SUB)
            items.append(Padding(foot, (1, 0, 0, 0)))

        return Panel(
            Group(*items),
            box=box.ROUNDED,
            border_style=_CYAN if (finalized and pct >= 100) else _BORDER,
            padding=(0, 2),
            width=card_w,
        )

    def render_header(self, state: str = "BOOTING", clear: bool = True) -> None:
        with self._lock:
            try:
                self._stop_live_locked()
                self._header_state = state
                if clear:
                    self._clear_screen_in_process()
                self._emit(self._build_header_panel(state=state))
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

                if self._can_use_live():
                    _ensure_console_nonblocking()
                    self._live = Live(
                        self._build_boot_panel(finalized=False),
                        console=self.console,
                        auto_refresh=False,
                        transient=False,
                    )
                    self._live.start()
                    self._live.refresh()
                else:
                    title = Text()
                    title.append("  ◌ ", style=f"bold {_AMBER}")
                    title.append("Initializing Jarvis services...", style=f"bold {_TEXT_MAIN}")
                    self._emit(title)
            except Exception:
                self._stop_live_locked()

    def set_portal_url(self, url: str) -> None:
        with self._lock:
            if url:
                self._portal_url = str(url).strip()

    def set_service_status(self, key: str, status: str, detail: str = "") -> None:
        with self._lock:
            try:
                clean_detail = self._sanitize_inline(detail, max_len=64)
                prev = self._services.get(key)
                if prev == (status, clean_detail):
                    return
                self._services[key] = (status, clean_detail)

                is_first_boot_completion = (
                    not self._boot_fully_done
                    and key in _SERVICE_LABELS
                    and key not in self._boot_completed_keys
                    and status in ("ready", "skipped", "failed")
                )
                if is_first_boot_completion:
                    self._boot_completed_keys.add(key)

                if self._live is not None:
                    _ensure_console_nonblocking()
                    self._live.update(self._build_boot_panel(finalized=False), refresh=True)
                    return

                if status == "starting":
                    _ensure_console_nonblocking()
                    return

                label = _SERVICE_LABELS.get(key, str(key))
                pct = self._boot_percent() if is_first_boot_completion else None

                line = Text()
                if pct is not None:
                    pct_style = f"bold {_CYAN}" if pct >= 100 else f"bold {_SKY}"
                    line.append(f"  {pct:>3d}% ", style=pct_style)
                else:
                    line.append("  ")

                if status == "ready":
                    line.append("● ", style=f"bold {_CYAN}")
                    line.append(f"{label:<16}", style=_TEXT_MAIN)
                    line.append(clean_detail or "ready", style=_TEXT_SUB)
                elif status == "skipped":
                    line.append("○ ", style=_TEXT_FAINT)
                    line.append(f"{label:<16}", style=_TEXT_DIM)
                    line.append(clean_detail or "skipped", style=_TEXT_FAINT)
                elif status == "failed":
                    line.append("✖ ", style=f"bold {_CORAL}")
                    line.append(f"{label:<16}", style=_CORAL_SOFT)
                    line.append(clean_detail or "failed", style=_CORAL)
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
                    done_line.append("\n  ● ", style=f"bold {_CYAN}")
                    done_line.append("All Systems Ready", style=f"bold {_TEXT_BRIGHT}")
                    done_line.append(f"  ·  100%  ·  {elapsed:.1f}s\n", style=_TEXT_SUB)
                    self._emit(done_line)
            except Exception:
                pass

    def finish_boot_panel(self, state: str = "ONLINE") -> None:
        with self._lock:
            try:
                if self._core_boot_done:
                    return
                self._core_boot_done = True
                self._header_state = state
                pct = self._boot_percent()
                if pct >= 100:
                    self._boot_fully_done = True

                if self._live is not None:
                    _ensure_console_nonblocking()
                    self._live.update(self._build_boot_panel(finalized=True), refresh=True)
                    self._stop_live_locked()
                    self._flush_output()
                    return

                elapsed = time.perf_counter() - self._boot_start_ts
                ready_line = Text()
                ready_line.append("\n  ● ", style=f"bold {_CYAN}")
                ready_line.append("Jarvis Online", style=f"bold {_TEXT_BRIGHT}")
                if pct >= 100:
                    ready_line.append(f"  ·  100%  ·  {elapsed:.1f}s", style=_TEXT_SUB)
                else:
                    ready_line.append(f"  ·  {pct}%  ·  background sync active", style=_TEXT_SUB)
                ready_line.append("  ·  ", style=_TEXT_FAINT)
                ready_line.append("Minimize to hide in tray\n", style=_TEXT_DIM)
                self._emit(ready_line)
            except Exception:
                self._stop_live_locked()

    def show_user_command(self, command: str, source: str = "voice") -> None:
        with self._lock:
            try:
                self._stop_live_locked()
                self._active_rail_color = _COBALT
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

                if "TELEGRAM" in src:
                    src_pill_style = f"bold {_SKY} on #0D2238"
                elif "POPUP" in src:
                    src_pill_style = f"bold {_LAVENDER} on #1D1A3B"
                else:
                    src_pill_style = f"bold {_CYAN} on #0B2034"

                sep = Padding(_build_gradient_rule(min(self._card_width(), 78)), (1, 0, 0, 1))
                header = Text()
                header.append(" ❯ ", style=f"bold {_CYAN}")
                header.append(display_cmd, style=f"bold {_TEXT_BRIGHT}")
                if extra_lines > 0:
                    header.append(f"  (+{extra_lines} lines)", style=_TEXT_SUB)
                header.append("   ")
                header.append(f" {src} ", style=src_pill_style)
                header.append(f" {self._timestamp()}", style=_TEXT_DIM)

                self._emit(Group(sep, header))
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
                self._active_rail_color = _VIOLET if is_agentic else _CYAN
                pill_style = (
                    f"bold {_LAVENDER} on #211842"
                    if is_agentic
                    else f"bold {_CYAN} on #0A2238"
                )
                line = Text()
                line.append("  ┌─ ", style=self._active_rail_color)
                line.append(f" {route_upper} ", style=pill_style)
                if latency_ms is not None:
                    line.append(f"  {latency_ms:.0f}ms", style=_TEXT_DIM)
                if domains:
                    clean_domains = [
                        self._sanitize_inline(d)
                        for d in domains
                        if d and d != "general_none"
                    ]
                    if clean_domains:
                        line.append(f"  ·  {', '.join(clean_domains)}", style=_TEXT_SUB)
                clean_src = self._sanitize_inline(source)
                if clean_src and clean_src not in ("tier1",):
                    line.append(f"  ·  {clean_src}", style=_TEXT_DIM)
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
                line.append("  │  ", style=self._active_rail_color)
                line.append("◇ ", style=_VIOLET)
                if step is not None and total_steps is not None:
                    line.append(f"[{step}/{total_steps}] ", style=_TEXT_DIM)
                line.append(clean, style=f"italic {_TEXT_SUB}")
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
                if status == "escalate":
                    self._active_rail_color = _VIOLET

                line = Text()
                line.append("  ├─ ", style=self._active_rail_color)
                if status == "ok":
                    line.append("✓ ", style=f"bold {_MINT}")
                elif status == "error":
                    line.append("✖ ", style=f"bold {_CORAL}")
                elif status == "cancelled":
                    line.append("⊘ ", style=f"bold {_AMBER}")
                elif status == "escalate":
                    line.append("↳ ", style=f"bold {_VIOLET}")
                else:
                    line.append("◌ ", style=f"bold {_CYAN}")

                line.append(self._sanitize_inline(tool_name), style=f"bold {_TEXT_MAIN}")
                clipped = self._sanitize_inline(detail, max_len=84)
                if clipped:
                    line.append(f"  ·  {clipped}", style=_TEXT_SUB)
                dur_str = self._format_duration(duration_s)
                if dur_str:
                    line.append(f"  ·  {dur_str}", style=_TEXT_DIM)
                if step is not None and total_steps is not None:
                    line.append(f"  ({step}/{total_steps})", style=_TEXT_DIM)
                self._emit(line)

                if status == "error" and error_detail:
                    clean_err = self._sanitize_inline(error_detail, max_len=140)
                    if clean_err:
                        err_line = Text()
                        err_line.append("  │    ↳ ", style=_CORAL)
                        err_line.append(clean_err, style=_CORAL_SOFT)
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
                line.append("  ├─ ", style=self._active_rail_color)
                if state == "waiting":
                    line.append("⏸ ", style=f"bold {_AMBER}")
                    line.append("Waiting approval", style=_AMBER_SOFT)
                elif state == "approved":
                    line.append("✓ ", style=f"bold {_MINT}")
                    line.append("Approved", style="#A7F3D0")
                elif state == "timeout":
                    line.append("✖ ", style=f"bold {_CORAL}")
                    line.append("Approval timed out", style=_CORAL_SOFT)
                else:
                    line.append("⊘ ", style=f"bold {_CORAL}")
                    line.append("Cancelled", style=_CORAL_SOFT)

                target_part = f" -> {target}" if target else ""
                line.append(f"  ·  {plat}{target_part}", style=_TEXT_SUB)
                if extra:
                    line.append(f" ({extra})", style=_TEXT_DIM)
                self._emit(line)
            except Exception:
                pass

    def show_ask_user(self, question: str, reply: Optional[str] = None) -> None:
        with self._lock:
            try:
                line = Text()
                line.append("  ├─ ", style=self._active_rail_color)
                if reply is None:
                    line.append("? ", style=f"bold {_AMBER}")
                    line.append("Waiting for reply", style=_AMBER_SOFT)
                    q_clean = self._sanitize_inline(question, max_len=84)
                    if q_clean:
                        line.append(f"  ·  {q_clean}", style=_TEXT_SUB)
                else:
                    line.append("↳ ", style=f"bold {_CYAN}")
                    line.append("User replied", style=_TEXT_MAIN)
                    r_clean = self._sanitize_inline(reply, max_len=84)
                    if r_clean:
                        line.append(f"  ·  {r_clean}", style=_TEXT_SUB)
                    else:
                        line.append("  ·  (dismissed)", style=_TEXT_DIM)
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
                rail_col = _VIOLET if is_agentic else _CYAN
                badge_style = (
                    f"bold {_LAVENDER} on #211842"
                    if is_agentic
                    else f"bold {_CYAN} on #0A2238"
                )

                header = Text()
                header.append("  └─ ", style=rail_col)
                header.append("◈ ", style=f"bold {rail_col}")
                header.append("Jarvis", style=f"bold {_TEXT_BRIGHT}")
                header.append("  ")
                header.append(f" {clean_brain.upper()} ", style=badge_style)

                meta_parts = []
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

                if meta_parts:
                    header.append(f"  {' · '.join(meta_parts)}", style=_TEXT_DIM)

                self._emit(Group(header, Padding(Markdown(cleaned), (0, 2, 1, 5))))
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
                line.append("  ◈ ", style=f"bold {_VIOLET}")
                line.append(f" PROACTIVE · {clean_cat.upper()} ", style=f"bold {_LAVENDER} on #211842")
                line.append(f"  {clean_msg}", style=_TEXT_MAIN)
                line.append(f"  [{self._timestamp()}]", style=_TEXT_DIM)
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
                    line.append("  ✖ ", style=f"bold {_CORAL}")
                    line.append(clean_title, style=f"bold {_CORAL_SOFT}")
                    line.append(f"  ·  {clean_msg}", style=_CORAL)
                elif level == "warning":
                    line.append("  ▲ ", style=f"bold {_AMBER}")
                    line.append(clean_title, style=f"bold {_AMBER_SOFT}")
                    line.append(f"  ·  {clean_msg}", style=_TEXT_MAIN)
                elif level == "success":
                    line.append("  ● ", style=f"bold {_MINT}")
                    line.append(clean_title, style="bold #A7F3D0")
                    line.append(f"  ·  {clean_msg}", style=_TEXT_MAIN)
                elif level == "proactive":
                    line.append("  ◈ ", style=f"bold {_VIOLET}")
                    line.append(clean_title, style=f"bold {_LAVENDER}")
                    line.append(f"  ·  {clean_msg}", style=_TEXT_MAIN)
                else:
                    line.append("  · ", style=f"bold {_CYAN}")
                    line.append(clean_title, style=f"bold {_SKY}")
                    line.append(f"  ·  {clean_msg}", style=_TEXT_SUB)
                self._emit(line)
            except Exception:
                pass

    def show_shutdown(self, reason: str = "") -> None:
        with self._lock:
            try:
                self._stop_live_locked()
                clean_reason = self._sanitize_inline(reason, max_len=100)
                line = Text()
                line.append("\n  ● ", style=f"bold {_AMBER}")
                line.append("Shutting down Jarvis", style=f"bold {_TEXT_BRIGHT}")
                if clean_reason:
                    line.append(f"  ·  {clean_reason}", style=_TEXT_SUB)
                line.append("\n")
                self._emit(line)
            except Exception:
                pass


terminal_ui = TerminalUI(_build_ui_console())
