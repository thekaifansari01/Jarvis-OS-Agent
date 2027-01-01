import ctypes
import difflib
import json
import os
import platform
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from core.logger.logger import logger
except Exception:
    import logging
    logger = logging.getLogger("ScreenCanvasTool")

_STANDALONE_BIND_ADDR = "tcp://127.0.0.1:5560"

_DESKTOPHORZRES = 118
_DESKTOPVERTRES = 117

_FAST_ALLOWED_TYPES = frozenset({
    "circle",
    "box",
    "arrow",
    "highlight",
    "spotlight",
    "label",
    "ripple",
    "laser",
    "focus_dot",
})

_AGENTIC_ALLOWED_TYPES = frozenset({
    "circle",
    "ellipse",
    "box",
    "highlight",
    "spotlight",
    "arrow",
    "line",
    "freehand",
    "step_badge",
    "label",
    "card",
    "widget",
    "diagram",
    "ripple",
    "laser",
    "focus_dot",
    "svg",
    "image",
})

_ALLOWED_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"})

_WIDGET_VARIANTS = frozenset({
    "scoreboard",
    "checklist",
    "progress",
    "timer",
    "metric",
    "sparkline",
})

_ALLOWED_ANCHORS = frozenset({
    "top_left",
    "top_center",
    "top_right",
    "center_left",
    "center",
    "center_right",
    "bottom_left",
    "bottom_center",
    "bottom_right",
})

_COORD_ALIAS_MAP = {
    "x1": "from_x",
    "y1": "from_y",
    "x2": "to_x",
    "y2": "to_y",
}

_SVG_SCRIPT_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|audio|video)\b[^>]*>.*?<\s*/\s*(?:script|foreignObject|iframe|object|embed|audio|video)\s*>",
    re.IGNORECASE | re.DOTALL,
)
_SVG_SELFCLOSE_BAD_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|image)\b[^>]*/>",
    re.IGNORECASE,
)
_SVG_OPEN_BAD_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|image)\b[^>]*>",
    re.IGNORECASE,
)
_SVG_EVENT_ATTR_RE = re.compile(
    r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)",
    re.IGNORECASE,
)
_SVG_EXT_HREF_RE = re.compile(
    r"(?:xlink:)?href\s*=\s*([\"'])\s*(?:javascript:|https?:|file:|data:)[^\"']*\1",
    re.IGNORECASE,
)
_SVG_URL_EXT_RE = re.compile(
    r"url\(\s*[\"']?\s*(?:https?:|file:|javascript:)[^)]*\)",
    re.IGNORECASE,
)

_MAX_SVG_BYTES = 48000
_MAX_FAST_ITEMS = 5
_MAX_AGENTIC_ITEMS = 35
_MAX_SCENE_ITEMS = 80
_FAST_DEFAULT_TTL_S = 14.0
_FAST_MAX_TTL_S = 60.0
_LASER_DEFAULT_TTL_S = 3.5

_STATE_LOCK = threading.RLock()
_SCENE_ITEMS: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_SCENE_VISIBLE = True
_SCENE_EXCLUDE_CAPTURE = True
_ID_SEQ = 0

_TRANSPORT_LOCK = threading.Lock()
_TRANSPORT_MODE = "auto"
_STANDALONE_ADDR = _STANDALONE_BIND_ADDR
_CUSTOM_PUBLISHER: Optional[Callable[[dict], bool]] = None
_STANDALONE_ZMQ_CTX = None
_STANDALONE_ZMQ_PUB = None
_CUSTOM_ELEMENT_RESOLVER: Optional[Callable[[str], List[dict]]] = None


def _get_primary_screen_size() -> Tuple[int, int]:
    if platform.system() == "Windows":
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            hdc = user32.GetDC(None)
            if hdc:
                try:
                    pw = int(gdi32.GetDeviceCaps(hdc, _DESKTOPHORZRES))
                    ph = int(gdi32.GetDeviceCaps(hdc, _DESKTOPVERTRES))
                    if pw > 0 and ph > 0:
                        return pw, ph
                finally:
                    user32.ReleaseDC(None, hdc)
        except Exception:
            pass
        try:
            user32 = ctypes.windll.user32
            w = int(user32.GetSystemMetrics(0))
            h = int(user32.GetSystemMetrics(1))
            if w > 0 and h > 0:
                return w, h
        except Exception:
            pass
    try:
        import pyautogui
        sz = pyautogui.size()
        return int(sz.width), int(sz.height)
    except Exception:
        return 1920, 1080


def _clamp_f(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        return max(lo, min(hi, float(val)))
    except (ValueError, TypeError):
        return default


def _canonicalize_aliases(d: dict) -> dict:
    out = dict(d)
    for old_k, new_k in _COORD_ALIAS_MAP.items():
        if old_k in out:
            val = out.pop(old_k)
            if new_k not in out or out[new_k] is None:
                out[new_k] = val
    return out


def _bbox_for_coord_mode(bbox: Tuple[int, int, int, int], coord_mode: str, screen_size: Tuple[int, int]) -> List[Any]:
    if coord_mode == "norm":
        sw = max(1.0, float(screen_size[0]))
        sh = max(1.0, float(screen_size[1]))
        return [
            round((bbox[0] / sw) * 1000.0, 2),
            round((bbox[1] / sh) * 1000.0, 2),
            round((bbox[2] / sw) * 1000.0, 2),
            round((bbox[3] / sh) * 1000.0, 2),
        ]
    return [int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])]


def _pt_for_coord_mode(x: int, y: int, coord_mode: str, screen_size: Tuple[int, int]) -> Tuple[Any, Any]:
    if coord_mode == "norm":
        sw = max(1.0, float(screen_size[0]))
        sh = max(1.0, float(screen_size[1]))
        return round((x / sw) * 1000.0, 2), round((y / sh) * 1000.0, 2)
    return int(x), int(y)


def configure_canvas_transport(
    mode: str = "auto",
    bind_addr: str = _STANDALONE_BIND_ADDR,
    publisher: Optional[Callable[[dict], bool]] = None,
) -> None:
    global _TRANSPORT_MODE, _STANDALONE_ADDR, _CUSTOM_PUBLISHER
    with _TRANSPORT_LOCK:
        clean_mode = str(mode or "auto").strip().lower()
        if clean_mode not in ("auto", "jarvis", "standalone", "custom"):
            clean_mode = "auto"
        _TRANSPORT_MODE = clean_mode
        if bind_addr:
            _STANDALONE_ADDR = str(bind_addr).strip()
        _CUSTOM_PUBLISHER = publisher


def set_element_resolver(resolver: Optional[Callable[[str], List[dict]]]) -> None:
    global _CUSTOM_ELEMENT_RESOLVER
    with _STATE_LOCK:
        _CUSTOM_ELEMENT_RESOLVER = resolver


def ensure_standalone_transport(bind_addr: Optional[str] = None) -> bool:
    global _STANDALONE_ZMQ_CTX, _STANDALONE_ZMQ_PUB, _STANDALONE_ADDR
    with _TRANSPORT_LOCK:
        if bind_addr:
            _STANDALONE_ADDR = str(bind_addr).strip()
        if _STANDALONE_ZMQ_PUB is not None:
            return True
        try:
            import zmq
            _STANDALONE_ZMQ_CTX = zmq.Context.instance()
            sock = _STANDALONE_ZMQ_CTX.socket(zmq.PUB)
            sock.setsockopt(zmq.LINGER, 0)
            sock.bind(_STANDALONE_ADDR)
            _STANDALONE_ZMQ_PUB = sock
            return True
        except Exception as e:
            logger.error(f"ScreenCanvas standalone ZMQ bind failed ({_STANDALONE_ADDR}): {e}")
            return False


def close_standalone_transport() -> None:
    global _STANDALONE_ZMQ_PUB
    with _TRANSPORT_LOCK:
        if _STANDALONE_ZMQ_PUB is not None:
            try:
                _STANDALONE_ZMQ_PUB.close()
            except Exception:
                pass
            _STANDALONE_ZMQ_PUB = None


def _publish_canvas_payload(payload: dict) -> bool:
    wire_payload = dict(payload)
    wire_payload.setdefault("timestamp", datetime.now().isoformat())

    with _TRANSPORT_LOCK:
        mode = _TRANSPORT_MODE
        custom_pub = _CUSTOM_PUBLISHER

    if mode == "custom" and callable(custom_pub):
        try:
            return bool(custom_pub(wire_payload))
        except Exception as e:
            logger.error(f"ScreenCanvas custom publisher error: {e}")
            return False

    if mode in ("jarvis", "auto"):
        try:
            from core.ui import agent_status
            if hasattr(agent_status, "emit_screen_canvas"):
                return bool(agent_status.emit_screen_canvas(wire_payload))
            if mode == "jarvis" and hasattr(agent_status, "_publish"):
                return bool(agent_status._publish("SCREEN_CANVAS", wire_payload))
        except Exception:
            if mode == "jarvis":
                return False

    if not ensure_standalone_transport():
        return False

    with _TRANSPORT_LOCK:
        sock = _STANDALONE_ZMQ_PUB
        if sock is None:
            return False
        try:
            wire = f"SCREEN_CANVAS {json.dumps(wire_payload, ensure_ascii=False)}"
            sock.send_string(wire)
            return True
        except Exception as e:
            logger.error(f"ScreenCanvas standalone publish error: {e}")
            return False


def send_canvas_exit() -> bool:
    with _STATE_LOCK:
        _SCENE_ITEMS.clear()
    return _publish_canvas_payload({"action": "exit"})


def resync_screen_canvas() -> dict:
    now = time.monotonic()
    screen_size = _get_primary_screen_size()
    with _STATE_LOCK:
        _prune_expired_locked(now)
        vis = _SCENE_VISIBLE
        excl = _SCENE_EXCLUDE_CAPTURE
        replay_items = []
        for entry in _SCENE_ITEMS.values():
            p = dict(entry.get("payload") or {})
            if not p:
                continue
            exp = entry.get("expires_at")
            if exp is not None:
                rem = max(0.2, float(exp) - now)
                p["ttl_seconds"] = round(rem, 2)
            else:
                p["ttl_seconds"] = None
            p["animate"] = False
            p.pop("delay_ms", None)
            replay_items.append(p)

    ok_vis = _publish_canvas_payload({
        "action": "visibility",
        "visible": vis,
        "exclude_from_capture": excl,
    })
    if replay_items:
        ok_draw = _publish_canvas_payload({
            "action": "draw",
            "clear_first": True,
            "screen_size": [int(screen_size[0]), int(screen_size[1])],
            "items": replay_items,
        })
    else:
        ok_draw = _publish_canvas_payload({
            "action": "clear",
            "immediate": True,
        })
    ok = bool(ok_vis and ok_draw)
    summary = (
        f"Resynced {len(replay_items)} canvas item(s) (visible={vis}, exclude_from_capture={excl})."
        if ok
        else "Failed to publish resync to ScreenCanvas overlay."
    )
    return {
        "ok": ok,
        "status": "ok" if ok else "error",
        "active_count": len(replay_items),
        "item_ids": [it["id"] for it in replay_items if "id" in it],
        "summary": summary,
        "observation": f"Observation: {summary}" if ok else f"Observation: Error -> {summary}",
    }


def handle_canvas_feedback(payload: dict) -> bool:
    if not isinstance(payload, dict):
        return False
    event = str(payload.get("event") or "").strip().lower()
    now = time.monotonic()

    if event == "user_cleared":
        group = str(payload.get("group") or "").strip()
        with _STATE_LOCK:
            _prune_expired_locked(now)
            if group:
                for k in [k for k, v in _SCENE_ITEMS.items() if v.get("group") == group]:
                    _SCENE_ITEMS.pop(k, None)
            else:
                _SCENE_ITEMS.clear()
        logger.info(f"ScreenCanvas synced user clear from overlay (group='{group or 'all'}').")
        return True

    if event == "user_removed":
        raw_ids = payload.get("ids") or []
        if payload.get("id"):
            raw_ids = list(raw_ids) + [payload["id"]]
        targets = {str(rid).strip() for rid in raw_ids if rid}
        group = str(payload.get("group") or "").strip()
        with _STATE_LOCK:
            _prune_expired_locked(now)
            if group:
                for k, v in _SCENE_ITEMS.items():
                    if v.get("group") == group:
                        targets.add(k)
            for k in targets:
                _SCENE_ITEMS.pop(k, None)
        logger.info(f"ScreenCanvas synced user removal from overlay ({len(targets)} item(s)).")
        return True

    if event == "canvas_ready":
        with _STATE_LOCK:
            _prune_expired_locked(now)
            needs_sync = bool(_SCENE_ITEMS) or (not _SCENE_VISIBLE) or (not _SCENE_EXCLUDE_CAPTURE)
        if needs_sync:
            res = resync_screen_canvas()
            logger.info(f"ScreenCanvas auto-resynced on overlay ready: {res.get('summary', '')}")
        return True

    return False


def _next_item_id(prefix: str = "item") -> str:
    global _ID_SEQ
    with _STATE_LOCK:
        _ID_SEQ += 1
        return f"{prefix}_{_ID_SEQ}"


def _prune_expired_locked(now: Optional[float] = None) -> None:
    ts = now if now is not None else time.monotonic()
    expired = [
        k for k, v in _SCENE_ITEMS.items()
        if v.get("expires_at") is not None and ts >= float(v["expires_at"])
    ]
    for k in expired:
        _SCENE_ITEMS.pop(k, None)


def _normalize_label(text: Any) -> str:
    return " ".join(str(text or "").strip().lower().split())


def _get_grounded_elements(source: str = "fast") -> List[dict]:
    with _STATE_LOCK:
        custom = _CUSTOM_ELEMENT_RESOLVER
    if callable(custom):
        try:
            res = custom(source)
            return list(res) if isinstance(res, list) else []
        except Exception:
            return []

    try:
        from tools.SystemTools import GuiTools
        if hasattr(GuiTools, "get_cached_elements_snapshot"):
            return list(GuiTools.get_cached_elements_snapshot(source=source) or [])
        if source == "fast":
            with GuiTools._FAST_LOCK:
                if GuiTools._FAST_ELEMENTS:
                    return list(GuiTools._FAST_ELEMENTS)
            with GuiTools._CACHE_LOCK:
                return list(GuiTools._LAST_ELEMENTS)
        with GuiTools._CACHE_LOCK:
            if GuiTools._LAST_ELEMENTS:
                return list(GuiTools._LAST_ELEMENTS)
        with GuiTools._FAST_LOCK:
            return list(GuiTools._FAST_ELEMENTS)
    except Exception:
        return []


def _recover_element_by_label(expected_text: str, elements: List[dict]) -> Optional[Tuple[int, dict]]:
    exp = _normalize_label(expected_text)
    if len(exp) < 2 or not elements:
        return None
    scored = []
    for idx, el in enumerate(elements, start=1):
        actual = _normalize_label(el.get("text", ""))
        if not actual:
            continue
        score = 0.0
        if exp == actual:
            score = 1.0
        elif len(exp) >= 4 and exp in actual and (len(exp) / float(len(actual))) >= 0.55:
            score = 0.90
        else:
            ratio = difflib.SequenceMatcher(None, exp, actual).ratio()
            if ratio >= 0.80:
                score = ratio
        if score >= 0.80:
            scored.append((score, idx, el))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1], scored[0][2]


def _extract_hwnd(el: dict) -> Optional[int]:
    raw = el.get("hwnd")
    if raw is None:
        return None
    try:
        val = int(raw)
        return val if val > 0 else None
    except (ValueError, TypeError):
        return None


def _resolve_element_bbox(
    element_id: Any,
    expected_text: str = "",
    source: str = "fast",
) -> Tuple[Optional[Tuple[int, int, int, int]], Optional[str], Optional[int], Optional[str]]:
    elements = _get_grounded_elements(source=source)
    if not elements:
        return None, None, None, "No grounded screen elements cached; pass coordinates (x, y / norm) or observe screen first."

    exp_clean = str(expected_text or "").strip()
    if element_id is not None:
        try:
            eid = int(element_id)
        except (ValueError, TypeError):
            eid = None
        if eid is not None and 1 <= eid <= len(elements):
            el = elements[eid - 1]
            actual_text = str(el.get("text") or "")
            if exp_clean:
                exp_n = _normalize_label(exp_clean)
                act_n = _normalize_label(actual_text)
                matched = (
                    exp_n == act_n
                    or (len(exp_n) >= 3 and (exp_n in act_n or act_n in exp_n))
                    or difflib.SequenceMatcher(None, exp_n, act_n).ratio() >= 0.68
                )
                if not matched:
                    rec = _recover_element_by_label(exp_clean, elements)
                    if rec is not None:
                        el = rec[1]
                        actual_text = str(el.get("text") or "")
            bbox = el.get("bbox")
            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                return (int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])), actual_text, _extract_hwnd(el), None

    if exp_clean:
        rec = _recover_element_by_label(exp_clean, elements)
        if rec is not None:
            el = rec[1]
            bbox = el.get("bbox")
            if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                return (int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])), str(el.get("text") or ""), _extract_hwnd(el), None

    return None, None, None, f"Could not resolve element_id={element_id} expected_text='{exp_clean}' (cached={len(elements)})."


_SVG_RGBA_ATTR_RE = re.compile(
    r'\b(fill|stroke)\s*=\s*"rgba\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*([0-9]*\.?[0-9]+)\s*\)"',
    re.IGNORECASE,
)
_SVG_TINY_UNSUPPORTED_RE = re.compile(
    r"(<\s*(?:marker|filter|style|clippath)\b|\bmarker-(?:end|start|mid)\s*=)",
    re.IGNORECASE,
)


def _convert_svg_rgba_match(match: re.Match) -> str:
    prop = match.group(1).lower()
    r = max(0, min(255, int(match.group(2))))
    g = max(0, min(255, int(match.group(3))))
    b = max(0, min(255, int(match.group(4))))
    a = max(0.0, min(1.0, float(match.group(5))))
    return f'{prop}="#{r:02x}{g:02x}{b:02x}" {prop}-opacity="{a:.3f}"'


def sanitize_svg_markup(raw_svg: Any) -> Tuple[str, Optional[str]]:
    if not isinstance(raw_svg, str) or not raw_svg.strip():
        return "", "SVG item requires a non-empty 'svg' string."
    if len(raw_svg.encode("utf-8", errors="ignore")) > _MAX_SVG_BYTES:
        return "", f"SVG payload exceeds {_MAX_SVG_BYTES} bytes limit."
    s = raw_svg.strip()
    if "<svg" not in s.lower() or "</svg>" not in s.lower():
        return "", "SVG markup must contain a complete <svg>...</svg> root element."
    s = _SVG_SCRIPT_RE.sub("", s)
    s = _SVG_SELFCLOSE_BAD_RE.sub("", s)
    s = _SVG_OPEN_BAD_RE.sub("", s)
    s = _SVG_EVENT_ATTR_RE.sub("", s)
    s = _SVG_EXT_HREF_RE.sub("", s)
    s = _SVG_URL_EXT_RE.sub("none", s)
    s = _SVG_RGBA_ATTR_RE.sub(_convert_svg_rgba_match, s)
    if "<svg" not in s.lower():
        return "", "SVG markup became empty after security sanitization."
    bad_tiny = _SVG_TINY_UNSUPPORTED_RE.search(s)
    if bad_tiny:
        tok = bad_tiny.group(1).strip()
        return "", (
            f"Unsupported Qt SVG Tiny 1.2 feature '{tok}'. "
            "Remove <marker>/<filter>/<style>/<clipPath>; draw arrowheads with <polygon> and use inline hex attributes, "
            "or render a PNG via run_python_code and display with type='image'."
        )
    try:
        root = ET.fromstring(s)
        tag_local = root.tag.split("}")[-1].lower() if isinstance(root.tag, str) else ""
        if tag_local != "svg":
            return "", "SVG root element must be <svg>."
    except ET.ParseError as exc:
        return "", f"Invalid SVG XML ({exc}). Escape '&' as '&amp;' and verify all tags are properly closed."
    return s.strip(), None


def _compute_smart_arrow_origin(
    tx: int,
    ty: int,
    screen_size: Tuple[int, int],
    bbox: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[int, int, int, int]:
    sw, sh = screen_size
    dir_x = 1 if tx < (sw // 2) else -1
    dir_y = 1 if ty < (sh // 2) else -1
    if bbox is not None:
        bx1, by1, bx2, by2 = bbox
        end_x = (bx2 + 6) if dir_x > 0 else (bx1 - 6)
        end_y = (by2 + 6) if dir_y > 0 else (by1 - 6)
        end_x = max(8, min(sw - 8, end_x))
        end_y = max(8, min(sh - 8, end_y))
    else:
        end_x, end_y = tx, ty
    start_x = max(24, min(sw - 24, end_x + dir_x * 115))
    start_y = max(24, min(sh - 24, end_y + dir_y * 78))
    return start_x, start_y, end_x, end_y


def _prepare_item(
    raw_item: dict,
    allowed_types: frozenset,
    source: str,
    screen_size: Tuple[int, int],
    default_coord_mode: str,
    default_group: str,
    default_ttl: Optional[float],
    max_ttl: Optional[float] = None,
) -> Tuple[Optional[dict], Optional[str]]:
    if not isinstance(raw_item, dict):
        return None, "Each item in 'items' must be a JSON object."

    item = _canonicalize_aliases(raw_item)
    kind = str(item.get("type") or item.get("kind") or "").strip().lower()
    if kind not in allowed_types:
        return None, f"Unsupported item type '{kind}'. Allowed: {', '.join(sorted(allowed_types))}."

    item["type"] = kind
    item.pop("kind", None)
    item_id = str(item.get("id") or _next_item_id(kind)).strip()
    item["id"] = item_id
    item["group"] = str(item.get("group") or default_group or "default").strip()

    cm = str(item.get("coord_mode") or default_coord_mode or "px").strip().lower()
    if cm not in ("px", "norm"):
        cm = "px"
    item["coord_mode"] = cm
    item["screen_size"] = [int(screen_size[0]), int(screen_size[1])]

    if item.get("anchor"):
        anc = str(item["anchor"]).strip().lower()
        item["anchor"] = anc if anc in _ALLOWED_ANCHORS else "center"

    if item.get("delay_ms") is not None:
        item["delay_ms"] = _clamp_f(item["delay_ms"], 0.0, 5000.0, 0.0)

    bind_to_window = item.pop("bind_to_window", True)
    explicit_hwnd = item.get("bind_hwnd")
    if explicit_hwnd in (0, False, ""):
        item.pop("bind_hwnd", None)
        bind_to_window = False
    elif explicit_hwnd is not None:
        try:
            item["bind_hwnd"] = int(explicit_hwnd)
        except (ValueError, TypeError):
            item.pop("bind_hwnd", None)

    eff_default_ttl = default_ttl
    if kind in ("laser", "focus_dot") and "ttl_seconds" not in raw_item and eff_default_ttl is None:
        eff_default_ttl = _LASER_DEFAULT_TTL_S

    ttl_raw = item.get("ttl_seconds", eff_default_ttl)
    if ttl_raw is not None:
        try:
            ttl_f = float(ttl_raw)
            if ttl_f <= 0.0:
                item["ttl_seconds"] = None
            else:
                if max_ttl is not None:
                    ttl_f = min(ttl_f, float(max_ttl))
                item["ttl_seconds"] = ttl_f
        except (ValueError, TypeError):
            item["ttl_seconds"] = eff_default_ttl
    else:
        item["ttl_seconds"] = eff_default_ttl

    resolved_hwnd = None

    if kind in ("arrow", "line"):
        from_eid = item.pop("from_element_id", None)
        to_eid = item.pop("to_element_id", None)
        single_eid = item.pop("element_id", None)
        exp_txt = str(item.pop("expected_text", "") or "").strip()

        if from_eid is not None:
            fb, _, f_hwnd, err = _resolve_element_bbox(from_eid, "", source=source)
            if err:
                return None, err
            fx, fy = _pt_for_coord_mode((fb[0] + fb[2]) // 2, (fb[1] + fb[3]) // 2, item["coord_mode"], screen_size)
            item["from_x"], item["from_y"] = fx, fy
            if f_hwnd and resolved_hwnd is None:
                resolved_hwnd = f_hwnd

        if to_eid is not None:
            tb, _, t_hwnd, err = _resolve_element_bbox(to_eid, exp_txt, source=source)
            if err:
                return None, err
            tx, ty = _pt_for_coord_mode((tb[0] + tb[2]) // 2, (tb[1] + tb[3]) // 2, item["coord_mode"], screen_size)
            item["to_x"], item["to_y"] = tx, ty
            if t_hwnd and resolved_hwnd is None:
                resolved_hwnd = t_hwnd

        if single_eid is not None and item.get("to_x") is None:
            eb, _, e_hwnd, err = _resolve_element_bbox(single_eid, exp_txt, source=source)
            if err:
                return None, err
            cx, cy = (eb[0] + eb[2]) // 2, (eb[1] + eb[3]) // 2
            if item.get("from_x") is None:
                sx, sy, ex, ey = _compute_smart_arrow_origin(cx, cy, screen_size, bbox=eb)
                item["from_x"], item["from_y"] = _pt_for_coord_mode(sx, sy, item["coord_mode"], screen_size)
                item["to_x"], item["to_y"] = _pt_for_coord_mode(ex, ey, item["coord_mode"], screen_size)
            else:
                item["to_x"], item["to_y"] = _pt_for_coord_mode(cx, cy, item["coord_mode"], screen_size)
            if e_hwnd and resolved_hwnd is None:
                resolved_hwnd = e_hwnd

        has_from = item.get("from_x") is not None and item.get("from_y") is not None
        has_to = item.get("to_x") is not None and item.get("to_y") is not None
        if not (has_from and has_to):
            return None, f"Item '{item_id}' ({kind}) requires from_x, from_y, to_x, to_y (or element_id)."

    else:
        eid = item.pop("element_id", None)
        exp_txt = str(item.pop("expected_text", "") or "").strip()
        if eid is not None or (exp_txt and item.get("bbox") is None and item.get("x") is None and not item.get("anchor")):
            eb, _, e_hwnd, err = _resolve_element_bbox(eid, exp_txt, source=source)
            if err:
                return None, err
            item["bbox"] = _bbox_for_coord_mode(eb, item["coord_mode"], screen_size)
            if e_hwnd and resolved_hwnd is None:
                resolved_hwnd = e_hwnd

    if kind in ("card", "label", "image"):
        t_eid = item.pop("target_element_id", None)
        t_exp = str(item.pop("target_expected_text", "") or "").strip()
        if t_eid is not None or t_exp:
            tb, _, t_hwnd, err = _resolve_element_bbox(t_eid, t_exp, source=source)
            if err:
                return None, err
            item["target_bbox"] = _bbox_for_coord_mode(tb, item["coord_mode"], screen_size)
            if t_hwnd and resolved_hwnd is None:
                resolved_hwnd = t_hwnd

    if bind_to_window and resolved_hwnd and item.get("bind_hwnd") is None:
        item["bind_hwnd"] = int(resolved_hwnd)

    if kind == "freehand":
        pts = item.get("points")
        if not isinstance(pts, list) or len(pts) < 2:
            return None, f"Item '{item_id}' (freehand) requires 'points' array with at least 2 [x, y] pairs."

    elif kind == "svg":
        clean_svg, svg_err = sanitize_svg_markup(item.get("svg"))
        if svg_err:
            return None, f"Item '{item_id}' (svg): {svg_err}"
        item["svg"] = clean_svg

    elif kind == "image":
        raw_path = str(item.get("path") or item.get("file_path") or "").strip()
        if not raw_path:
            return None, f"Item '{item_id}' (image) requires a local file 'path'."
        abs_path = os.path.abspath(raw_path.replace("\\", "/"))
        if not os.path.isfile(abs_path):
            return None, f"Item '{item_id}' (image) file not found: '{abs_path}'."
        ext = os.path.splitext(abs_path)[1].lower()
        if ext not in _ALLOWED_IMAGE_EXTS:
            return None, f"Item '{item_id}' (image) unsupported extension '{ext}'. Use PNG/JPG/WEBP."
        item["path"] = abs_path
        item.pop("file_path", None)

    elif kind == "widget":
        variant = str(item.get("variant") or "scoreboard").strip().lower()
        if variant not in _WIDGET_VARIANTS:
            return None, (
                f"Item '{item_id}' (widget) invalid variant '{variant}'. "
                "Use: scoreboard, checklist, progress, timer, metric, sparkline."
            )
        item["variant"] = variant
        if variant == "timer":
            item["duration_s"] = _clamp_f(item.get("duration_s", 60.0), 1.0, 86400.0, 60.0)
            t_mode = str(item.get("mode") or "down").strip().lower()
            item["mode"] = t_mode if t_mode in ("down", "up") else "down"
            if "paused" in item:
                item["paused"] = bool(item["paused"])

    elif kind == "diagram":
        nodes = item.get("nodes")
        if not isinstance(nodes, list) or not any(isinstance(n, dict) for n in nodes):
            return None, f"Item '{item_id}' (diagram) requires a non-empty 'nodes' list of objects."
        item["nodes"] = [n for n in nodes if isinstance(n, dict)]
        if isinstance(item.get("edges"), list):
            item["edges"] = [e for e in item["edges"] if isinstance(e, dict)]
        if isinstance(item.get("groups"), list):
            item["groups"] = [g for g in item["groups"] if isinstance(g, dict)]
        direction = str(item.get("direction") or "lr").strip().lower()
        item["direction"] = direction if direction in ("lr", "tb") else "lr"

    elif kind == "label":
        if not str(item.get("text") or item.get("label") or "").strip():
            return None, f"Item '{item_id}' (label) requires non-empty 'text'."

    elif kind == "card":
        if not str(item.get("title") or item.get("text") or item.get("body") or "").strip():
            return None, f"Item '{item_id}' (card) requires 'title' or 'text'."

    elif kind in ("laser", "focus_dot"):
        pts = item.get("points")
        has_pts = isinstance(pts, list) and len(pts) >= 1
        has_geom = (
            has_pts
            or item.get("bbox") is not None
            or (item.get("x") is not None and item.get("y") is not None)
            or bool(item.get("anchor"))
        )
        if not has_geom:
            return None, f"Item '{item_id}' ({kind}) requires points, element_id, bbox, x/y, or anchor."

    elif kind in ("circle", "ellipse", "box", "highlight", "spotlight", "ripple"):
        has_geom = (
            item.get("bbox") is not None
            or (item.get("x") is not None and item.get("y") is not None)
            or bool(item.get("anchor"))
        )
        if not has_geom:
            return None, f"Item '{item_id}' ({kind}) requires element_id, bbox, x/y, or anchor."

    return item, None


def _summarize_item(item: dict) -> str:
    kind = str(item.get("type") or "")
    txt = str(item.get("title") or item.get("label") or item.get("text") or item.get("variant") or "").strip()
    if kind == "widget":
        variant = str(item.get("variant") or "").lower()
        rows = item.get("rows") if isinstance(item.get("rows"), list) else []
        if variant == "scoreboard" and rows:
            scores = ", ".join(
                f"{str(r.get('name') or r.get('label') or r.get('text') or '?')[:12]}={r.get('score', r.get('value', 0))}"
                for r in rows[:4]
                if isinstance(r, dict)
            )
            return f"{item['id']}:scoreboard({scores})"
        if variant == "checklist" and rows:
            valid_rows = [r for r in rows if isinstance(r, dict)]
            done_cnt = sum(1 for r in valid_rows if r.get("done"))
            return f"{item['id']}:checklist('{txt[:20]}' {done_cnt}/{len(valid_rows)} done)"
        if variant == "progress":
            val = _clamp_f(item.get("value", 0.0), 0.0, 1e9, 0.0)
            mx = max(0.0001, _clamp_f(item.get("max", 100.0), 0.0001, 1e9, 100.0))
            return f"{item['id']}:progress('{txt[:20]}' {int(round((val / mx) * 100.0))}%)"
        if variant == "timer":
            dur = int(round(_clamp_f(item.get("duration_s", 60.0), 1.0, 86400.0, 60.0)))
            p_tag = " PAUSED" if item.get("paused") else ""
            return f"{item['id']}:timer('{txt[:20]}' {dur}s{p_tag})"
    if kind == "image":
        fname = os.path.basename(str(item.get("path") or ""))[:26]
        return f"{item['id']}:image('{txt[:22] or fname}')"
    if txt:
        return f"{item['id']}:{kind}('{txt[:28]}')"
    return f"{item['id']}:{kind}"


def _record_drawn_items(items: List[dict], clear_first: bool = False, replace_group: str = "") -> int:
    now = time.monotonic()
    with _STATE_LOCK:
        _prune_expired_locked(now)
        if clear_first:
            _SCENE_ITEMS.clear()
        elif replace_group:
            for k in [k for k, v in _SCENE_ITEMS.items() if v.get("group") == replace_group]:
                _SCENE_ITEMS.pop(k, None)

        for it in items:
            ttl = it.get("ttl_seconds")
            delay_s = float(it.get("delay_ms") or 0.0) / 1000.0
            exp_at = (now + delay_s + float(ttl)) if (ttl is not None and float(ttl) > 0.0) else None
            _SCENE_ITEMS[it["id"]] = {
                "id": it["id"],
                "type": it["type"],
                "group": it["group"],
                "coord_mode": it.get("coord_mode", "px"),
                "summary": _summarize_item(it),
                "created_at": now,
                "expires_at": exp_at,
                "payload": dict(it),
            }

        while len(_SCENE_ITEMS) > _MAX_SCENE_ITEMS:
            _SCENE_ITEMS.popitem(last=False)

        return len(_SCENE_ITEMS)


def get_canvas_state_snapshot() -> dict:
    now = time.monotonic()
    with _STATE_LOCK:
        _prune_expired_locked(now)
        items = [
            {
                "id": v["id"],
                "type": v["type"],
                "group": v["group"],
                "summary": v["summary"],
                "ttl_remaining_s": round(max(0.0, float(v["expires_at"]) - now), 1) if v.get("expires_at") is not None else None,
            }
            for v in _SCENE_ITEMS.values()
        ]
        return {
            "visible": _SCENE_VISIBLE,
            "exclude_from_capture": _SCENE_EXCLUDE_CAPTURE,
            "count": len(items),
            "items": items,
            "screen_size": list(_get_primary_screen_size()),
        }


def clear_screen_canvas(group: str = "", immediate: bool = False) -> dict:
    clean_group = str(group or "").strip()
    now = time.monotonic()
    with _STATE_LOCK:
        _prune_expired_locked(now)
        if clean_group:
            removed = [k for k, v in _SCENE_ITEMS.items() if v.get("group") == clean_group]
            for k in removed:
                _SCENE_ITEMS.pop(k, None)
        else:
            removed = list(_SCENE_ITEMS.keys())
            _SCENE_ITEMS.clear()
        remaining = len(_SCENE_ITEMS)

    ok = _publish_canvas_payload({
        "action": "clear",
        "group": clean_group,
        "immediate": bool(immediate),
    })
    scope_lbl = f"group '{clean_group}'" if clean_group else "all items"
    summary = (
        f"Cleared {len(removed)} item(s) ({scope_lbl}); {remaining} remaining."
        if ok
        else "Failed to publish clear command to ScreenCanvas overlay."
    )
    return {
        "ok": ok,
        "status": "ok" if ok else "error",
        "removed_count": len(removed),
        "active_count": remaining,
        "summary": summary,
        "observation": f"Observation: {summary}" if ok else f"Observation: Error -> {summary}",
    }


def _execute_canvas_command(cmd: dict, mode: str = "agentic") -> dict:
    global _SCENE_VISIBLE, _SCENE_EXCLUDE_CAPTURE
    is_fast = (mode == "fast")
    screen_size = _get_primary_screen_size()

    if not isinstance(cmd, dict):
        return {
            "ok": False,
            "status": "error",
            "summary": "Canvas command must be a JSON object.",
            "observation": "Observation: Error -> Canvas command must be a JSON object.",
            "item_ids": [],
            "active_count": get_canvas_state_snapshot()["count"],
        }

    action = str(cmd.get("action") or "draw").strip().lower()

    if is_fast and action not in ("draw", "clear"):
        msg = f"Fast screen_draw only supports 'draw' and 'clear' (got '{action}'). Escalate to Agentic for advanced canvas operations."
        return {
            "ok": False,
            "status": "error",
            "summary": msg,
            "observation": f"Observation: Error -> {msg}",
            "item_ids": [],
            "active_count": get_canvas_state_snapshot()["count"],
        }

    if action == "clear":
        return clear_screen_canvas(
            group=str(cmd.get("group") or "").strip(),
            immediate=bool(cmd.get("immediate", False)),
        )

    if action == "resync":
        return resync_screen_canvas()

    if action == "verify":
        snap = get_canvas_state_snapshot()
        if not snap["visible"]:
            msg = "Canvas is currently hidden (visible=False); make it visible before verifying."
            return {
                "ok": False,
                "status": "error",
                "summary": msg,
                "observation": f"Observation: Error -> {msg}",
                "item_ids": [],
                "active_count": snap["count"],
            }
        try:
            from tools.SystemTools import GuiTools
            if not GuiTools.is_gui_vision_enabled():
                msg = f"Active model is text-only; visual verify skipped ({snap['count']} active item(s))."
                return {
                    "ok": True,
                    "status": "ok",
                    "summary": msg,
                    "observation": f"Observation: {msg}",
                    "item_ids": [it["id"] for it in snap["items"]],
                    "active_count": snap["count"],
                }
        except Exception as e:
            msg = f"Canvas verify unavailable: {e}"
            return {
                "ok": False,
                "status": "error",
                "summary": msg,
                "observation": f"Observation: Error -> {msg}",
                "item_ids": [],
                "active_count": snap["count"],
            }

        with _STATE_LOCK:
            was_excluded = bool(_SCENE_EXCLUDE_CAPTURE)

        frame = None
        try:
            if was_excluded:
                _publish_canvas_payload({
                    "action": "visibility",
                    "exclude_from_capture": False,
                })
                time.sleep(0.18)
            frame = GuiTools.capture_canvas_verify_frame(max_width=1280, quality=84)
        finally:
            if was_excluded:
                _publish_canvas_payload({
                    "action": "visibility",
                    "exclude_from_capture": True,
                })
                time.sleep(0.04)

        if not frame or not frame.get("img_b64"):
            msg = "Failed to capture screen for canvas verification."
            return {
                "ok": False,
                "status": "error",
                "summary": msg,
                "observation": f"Observation: Error -> {msg}",
                "item_ids": [],
                "active_count": snap["count"],
            }

        item_desc = ", ".join(it["summary"] for it in snap["items"][:8]) or "empty"
        sz = frame["screen_size"]
        obs = (
            f"Observation: Clean canvas verification screenshot attached (capture exclusion restored) | "
            f"Screen: {sz[0]}x{sz[1]} | Active ({snap['count']}): {item_desc}. "
            f"Inspect layout, legibility, and alignment; if anything overlaps or clips, fix via 'update' or 'draw'."
        )
        return {
            "ok": True,
            "status": "ok",
            "type": "image_payload",
            "data": [{"mime_type": "image/jpeg", "data": frame["img_b64"]}],
            "summary": f"Captured visual verification frame ({snap['count']} item(s)).",
            "observation": obs,
            "item_ids": [it["id"] for it in snap["items"]],
            "active_count": snap["count"],
        }

    if action == "list":
        snap = get_canvas_state_snapshot()
        if not snap["items"]:
            obs = (
                f"Observation: Screen canvas is empty | Screen: {snap['screen_size'][0]}x{snap['screen_size'][1]} | "
                f"Visible: {snap['visible']} | CaptureExcluded: {snap['exclude_from_capture']}"
            )
        else:
            lines = []
            for idx, it in enumerate(snap["items"], 1):
                ttl_part = f" ttl={it['ttl_remaining_s']}s" if it["ttl_remaining_s"] is not None else " sticky"
                lines.append(f"{idx}. {it['summary']} [group={it['group']}{ttl_part}]")
            obs = (
                f"Observation: Screen canvas has {snap['count']} item(s) | "
                f"Screen: {snap['screen_size'][0]}x{snap['screen_size'][1]} | "
                f"Visible: {snap['visible']} | CaptureExcluded: {snap['exclude_from_capture']}\n"
                + "\n".join(lines)
            )
        return {
            "ok": True,
            "status": "ok",
            "summary": f"Listed {snap['count']} active canvas item(s).",
            "observation": obs,
            "item_ids": [it["id"] for it in snap["items"]],
            "active_count": snap["count"],
        }

    if action == "visibility":
        payload: Dict[str, Any] = {"action": "visibility"}
        changes = []
        with _STATE_LOCK:
            if "visible" in cmd:
                _SCENE_VISIBLE = bool(cmd["visible"])
                payload["visible"] = _SCENE_VISIBLE
                changes.append(f"visible={_SCENE_VISIBLE}")
            if "exclude_from_capture" in cmd:
                _SCENE_EXCLUDE_CAPTURE = bool(cmd["exclude_from_capture"])
                payload["exclude_from_capture"] = _SCENE_EXCLUDE_CAPTURE
                changes.append(f"exclude_from_capture={_SCENE_EXCLUDE_CAPTURE}")
            elif "visible_to_capture" in cmd:
                _SCENE_EXCLUDE_CAPTURE = not bool(cmd["visible_to_capture"])
                payload["exclude_from_capture"] = _SCENE_EXCLUDE_CAPTURE
                changes.append(f"exclude_from_capture={_SCENE_EXCLUDE_CAPTURE}")
            active_cnt = len(_SCENE_ITEMS)

        if not changes:
            msg = "visibility action requires 'visible', 'exclude_from_capture', or 'visible_to_capture'."
            return {
                "ok": False,
                "status": "error",
                "summary": msg,
                "observation": f"Observation: Error -> {msg}",
                "item_ids": [],
                "active_count": active_cnt,
            }

        ok = _publish_canvas_payload(payload)
        summary = (
            f"Updated canvas visibility ({', '.join(changes)})."
            if ok
            else "Failed to publish visibility update to ScreenCanvas overlay."
        )
        return {
            "ok": ok,
            "status": "ok" if ok else "error",
            "summary": summary,
            "observation": f"Observation: {summary}" if ok else f"Observation: Error -> {summary}",
            "item_ids": [],
            "active_count": active_cnt,
        }

    if action == "remove":
        rem_ids = []
        if cmd.get("id"):
            rem_ids.append(str(cmd["id"]).strip())
        if isinstance(cmd.get("ids"), (list, tuple)):
            for rid in cmd["ids"]:
                if rid and str(rid).strip() not in rem_ids:
                    rem_ids.append(str(rid).strip())
        group = str(cmd.get("group") or "").strip()
        immediate = bool(cmd.get("immediate", False))

        if not rem_ids and not group:
            msg = "remove action requires 'id', 'ids', or 'group'."
            return {
                "ok": False,
                "status": "error",
                "summary": msg,
                "observation": f"Observation: Error -> {msg}",
                "item_ids": [],
                "active_count": get_canvas_state_snapshot()["count"],
            }

        removed_actual = []
        with _STATE_LOCK:
            _prune_expired_locked()
            targets = set(rem_ids)
            if group:
                for k, v in _SCENE_ITEMS.items():
                    if v.get("group") == group:
                        targets.add(k)
            for k in list(targets):
                if k in _SCENE_ITEMS:
                    _SCENE_ITEMS.pop(k, None)
                    removed_actual.append(k)
            remaining = len(_SCENE_ITEMS)

        ok = _publish_canvas_payload({
            "action": "remove",
            "ids": rem_ids,
            "group": group,
            "immediate": immediate,
        })
        summary = (
            f"Removed {len(removed_actual)} canvas item(s); {remaining} remaining."
            if ok
            else "Failed to publish remove command to ScreenCanvas overlay."
        )
        return {
            "ok": ok,
            "status": "ok" if ok else "error",
            "summary": summary,
            "observation": f"Observation: {summary}" if ok else f"Observation: Error -> {summary}",
            "item_ids": removed_actual,
            "active_count": remaining,
        }

    if action in ("update", "restyle"):
        raw_updates = cmd.get("updates")
        if isinstance(raw_updates, dict):
            patch_list = [raw_updates]
        elif isinstance(raw_updates, list):
            patch_list = [p for p in raw_updates if isinstance(p, dict)]
        elif isinstance(cmd.get("items"), list):
            patch_list = [p for p in cmd["items"] if isinstance(p, dict)]
        else:
            patch_list = [cmd]

        top_animate = cmd.get("animate")
        top_tween_ms = cmd.get("tween_ms")
        clean_patches = []
        errors = []
        touched_ids = []
        now = time.monotonic()

        with _STATE_LOCK:
            _prune_expired_locked(now)
            for patch in patch_list:
                p_out = _canonicalize_aliases(patch)
                p_out.pop("action", None)
                p_out.pop("updates", None)
                p_out.pop("items", None)

                if "animate" not in p_out and top_animate is not None:
                    p_out["animate"] = bool(top_animate)
                if "tween_ms" not in p_out and top_tween_ms is not None:
                    p_out["tween_ms"] = _clamp_f(top_tween_ms, 60.0, 2000.0, 280.0)
                elif "tween_ms" in p_out:
                    p_out["tween_ms"] = _clamp_f(p_out["tween_ms"], 60.0, 2000.0, 280.0)

                tid = str(p_out.get("id") or "").strip()
                grp = str(p_out.get("group") or "").strip()
                if not tid and not grp:
                    errors.append("Update entry missing 'id' or 'group'.")
                    continue

                matched_ids = []
                if tid:
                    if tid in _SCENE_ITEMS:
                        matched_ids.append(tid)
                    else:
                        errors.append(f"Canvas item '{tid}' not found.")
                        continue
                else:
                    matched_ids = [k for k, v in _SCENE_ITEMS.items() if v.get("group") == grp]
                    if not matched_ids:
                        errors.append(f"No canvas items found in group '{grp}'.")
                        continue

                if "svg" in p_out:
                    clean_svg, svg_err = sanitize_svg_markup(p_out["svg"])
                    if svg_err:
                        errors.append(svg_err)
                        continue
                    p_out["svg"] = clean_svg

                if "path" in p_out or "file_path" in p_out:
                    raw_p = str(p_out.pop("file_path", None) or p_out.get("path") or "").strip()
                    abs_p = os.path.abspath(raw_p.replace("\\", "/")) if raw_p else ""
                    ext = os.path.splitext(abs_p)[1].lower() if abs_p else ""
                    if not abs_p or not os.path.isfile(abs_p) or ext not in _ALLOWED_IMAGE_EXTS:
                        errors.append(f"Invalid image path '{raw_p}'.")
                        continue
                    p_out["path"] = abs_p

                ref_cm = str(p_out.get("coord_mode") or _SCENE_ITEMS[matched_ids[0]].get("coord_mode") or "px").strip().lower()
                if ref_cm not in ("px", "norm"):
                    ref_cm = "px"

                if p_out.get("element_id") is not None:
                    eb, _, e_hwnd, err = _resolve_element_bbox(
                        p_out.pop("element_id"),
                        str(p_out.pop("expected_text", "") or ""),
                        source=mode,
                    )
                    if err:
                        errors.append(err)
                        continue
                    p_out["bbox"] = _bbox_for_coord_mode(eb, ref_cm, screen_size)
                    p_out["coord_mode"] = ref_cm
                    p_out["screen_size"] = [int(screen_size[0]), int(screen_size[1])]
                    if e_hwnd and p_out.get("bind_hwnd") is None:
                        p_out["bind_hwnd"] = int(e_hwnd)
                elif any(k in p_out for k in ("x", "y", "w", "h", "from_x", "from_y", "to_x", "to_y", "bbox", "pointer_to", "target_bbox")):
                    p_out.setdefault("screen_size", [int(screen_size[0]), int(screen_size[1])])

                if p_out.get("target_element_id") is not None:
                    tb, _, _, err = _resolve_element_bbox(
                        p_out.pop("target_element_id"),
                        str(p_out.pop("target_expected_text", "") or ""),
                        source=mode,
                    )
                    if err:
                        errors.append(err)
                        continue
                    p_out["target_bbox"] = _bbox_for_coord_mode(tb, ref_cm, screen_size)
                    p_out["screen_size"] = [int(screen_size[0]), int(screen_size[1])]

                for mid in matched_ids:
                    entry = _SCENE_ITEMS[mid]
                    if "ttl_seconds" in p_out:
                        try:
                            tv = float(p_out["ttl_seconds"])
                            entry["expires_at"] = (now + tv) if tv > 0.0 else None
                        except (ValueError, TypeError):
                            entry["expires_at"] = None
                    if "coord_mode" in p_out:
                        entry["coord_mode"] = p_out["coord_mode"]
                    stored_p = entry.get("payload")
                    if isinstance(stored_p, dict):
                        if "anchor" in p_out and not any(k in p_out for k in ("x", "y", "bbox")):
                            stored_p.pop("x", None)
                            stored_p.pop("y", None)
                            stored_p.pop("bbox", None)
                        elif ("x" in p_out or "y" in p_out) and "bbox" not in p_out:
                            stored_p.pop("anchor", None)
                            stored_p.pop("bbox", None)
                        elif "bbox" in p_out:
                            stored_p.pop("anchor", None)
                            stored_p.pop("x", None)
                            stored_p.pop("y", None)
                        for pk, pv in p_out.items():
                            if pk not in ("id", "animate", "tween_ms", "reset_timer"):
                                stored_p[pk] = pv
                        entry["summary"] = _summarize_item(stored_p)
                    if mid not in touched_ids:
                        touched_ids.append(mid)

                clean_patches.append(p_out)

            active_cnt = len(_SCENE_ITEMS)

        if not clean_patches:
            err_str = "; ".join(errors) if errors else "No valid updates provided."
            return {
                "ok": False,
                "status": "error",
                "summary": err_str,
                "observation": f"Observation: Error -> {err_str}",
                "item_ids": [],
                "active_count": active_cnt,
            }

        ok = _publish_canvas_payload({
            "action": "update",
            "updates": clean_patches,
        })
        if not ok:
            err_msg = "Failed to publish update to ScreenCanvas overlay."
            return {
                "ok": False,
                "status": "error",
                "summary": err_msg,
                "observation": f"Observation: Error -> {err_msg}",
                "item_ids": [],
                "active_count": active_cnt,
            }
        with _STATE_LOCK:
            updated_desc = [
                _SCENE_ITEMS[mid]["summary"]
                for mid in touched_ids[:6]
                if mid in _SCENE_ITEMS
            ]
        warn_part = f" Warnings: {'; '.join(errors)}" if errors else ""
        detail_part = f" [{', '.join(updated_desc)}]" if updated_desc else f" ({', '.join(touched_ids[:8])})"
        summary = f"Updated {len(touched_ids)} item(s){detail_part}.{warn_part}"
        return {
            "ok": True,
            "status": "ok",
            "summary": summary,
            "observation": f"Observation: {summary}",
            "item_ids": touched_ids,
            "active_count": active_cnt,
        }

    if action == "draw":
        raw_items = cmd.get("items")
        if not isinstance(raw_items, list):
            raw_items = [cmd] if (cmd.get("type") or cmd.get("kind")) else []

        if not raw_items:
            msg = "draw action requires a non-empty 'items' array (or a single item with 'type')."
            return {
                "ok": False,
                "status": "error",
                "summary": msg,
                "observation": f"Observation: Error -> {msg}",
                "item_ids": [],
                "active_count": get_canvas_state_snapshot()["count"],
            }

        errors = []
        max_batch = _MAX_FAST_ITEMS if is_fast else _MAX_AGENTIC_ITEMS
        if len(raw_items) > max_batch:
            dropped = len(raw_items) - max_batch
            errors.append(f"Truncated {dropped} extra item(s) beyond {mode} limit ({max_batch}).")
            raw_items = raw_items[:max_batch]

        allowed_types = _FAST_ALLOWED_TYPES if is_fast else _AGENTIC_ALLOWED_TYPES
        def_cm = str(cmd.get("coord_mode") or "px").strip().lower()
        if def_cm not in ("px", "norm"):
            def_cm = "px"
        def_group = str(cmd.get("group") or ("fast_draw" if is_fast else "default")).strip()
        def_ttl = cmd.get("ttl_seconds", _FAST_DEFAULT_TTL_S if is_fast else None)
        max_ttl = _FAST_MAX_TTL_S if is_fast else None
        stagger_ms = _clamp_f(cmd.get("stagger_ms", 0.0), 0.0, 800.0, 0.0)
        top_bind_hwnd = cmd.get("bind_hwnd")

        prepared = []
        for idx, raw_it in enumerate(raw_items):
            item_out, err = _prepare_item(
                raw_it,
                allowed_types=allowed_types,
                source=mode,
                screen_size=screen_size,
                default_coord_mode=def_cm,
                default_group=def_group,
                default_ttl=def_ttl,
                max_ttl=max_ttl,
            )
            if err:
                errors.append(err)
            elif item_out is not None:
                if stagger_ms > 0.0 and "delay_ms" not in raw_it:
                    item_out["delay_ms"] = round(idx * stagger_ms, 1)
                if top_bind_hwnd and item_out.get("bind_hwnd") is None:
                    try:
                        item_out["bind_hwnd"] = int(top_bind_hwnd)
                    except (ValueError, TypeError):
                        pass
                prepared.append(item_out)

        if not prepared:
            err_str = "; ".join(errors) if errors else "No valid items to draw."
            return {
                "ok": False,
                "status": "error",
                "summary": err_str,
                "observation": f"Observation: Error -> {err_str}",
                "item_ids": [],
                "active_count": get_canvas_state_snapshot()["count"],
            }

        clear_first = bool(cmd.get("clear_first", False))
        keep_existing = bool(cmd.get("keep_existing", False))
        default_replace = "fast_draw" if (is_fast and not clear_first and not keep_existing) else ""
        replace_group = str(cmd.get("replace_group") or default_replace).strip()

        draw_payload = {
            "action": "draw",
            "clear_first": clear_first,
            "replace_group": replace_group,
            "coord_mode": def_cm,
            "group": def_group,
            "screen_size": [int(screen_size[0]), int(screen_size[1])],
            "stagger_ms": stagger_ms,
            "items": prepared,
        }
        if top_bind_hwnd:
            try:
                draw_payload["bind_hwnd"] = int(top_bind_hwnd)
            except (ValueError, TypeError):
                pass

        ok = _publish_canvas_payload(draw_payload)
        if not ok:
            err_msg = "Failed to publish draw command to ScreenCanvas overlay."
            return {
                "ok": False,
                "status": "error",
                "summary": err_msg,
                "observation": f"Observation: Error -> {err_msg}",
                "item_ids": [],
                "active_count": get_canvas_state_snapshot()["count"],
            }

        active_cnt = _record_drawn_items(prepared, clear_first=clear_first, replace_group=replace_group)
        ids = [it["id"] for it in prepared]
        desc = ", ".join(_summarize_item(it) for it in prepared[:6])
        if len(prepared) > 6:
            desc += f" (+{len(prepared) - 6} more)"
        warn_part = f" Warnings: {'; '.join(errors)}" if errors else ""
        summary = f"Drew {len(prepared)} item(s) on screen [{desc}]; {active_cnt} total active.{warn_part}"
        return {
            "ok": True,
            "status": "ok",
            "summary": summary,
            "observation": (
                f"Observation: {summary} | Screen: {screen_size[0]}x{screen_size[1]} | "
                f"IDs: {', '.join(ids)}"
            ),
            "item_ids": ids,
            "active_count": active_cnt,
        }

    msg = f"Unsupported canvas action '{action}'. Use: draw, update, remove, clear, list, visibility, verify, resync."
    return {
        "ok": False,
        "status": "error",
        "summary": msg,
        "observation": f"Observation: Error -> {msg}",
        "item_ids": [],
        "active_count": get_canvas_state_snapshot()["count"],
    }


def handle_screen_draw(cmd: dict) -> dict:
    return _execute_canvas_command(cmd, mode="fast")


def handle_screen_canvas(cmd: dict) -> dict:
    return _execute_canvas_command(cmd, mode="agentic")