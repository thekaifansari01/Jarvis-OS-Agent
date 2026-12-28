import json
import threading
from datetime import datetime
import zmq

_pub_lock = threading.Lock()
context = zmq.Context.instance()
socket = context.socket(zmq.PUB)
socket.setsockopt(zmq.LINGER, 0)
socket.bind("tcp://127.0.0.1:5555")


def _publish(topic: str, payload: dict) -> bool:
    try:
        wire = f"{topic} {json.dumps(payload, ensure_ascii=False)}"
        with _pub_lock:
            socket.send_string(wire)
        return True
    except Exception:
        return False


def reset_agent_status():
    status = {
        "timestamp": datetime.now().isoformat(),
        "step": 0,
        "total_steps": 0,
        "tokens": 0,
        "thought": "System Initialized...",
        "action": "idle",
        "action_detail": "",
        "observation": "",
    }
    _publish("AGENT_UPDATE", status)
    hide_fast_hud(immediate=True)
    hide_gui_overlay(immediate=True)
    clear_screen_canvas_zmq(immediate=True)


def update_agent_status(
    step: int,
    total_steps: int,
    thought: str,
    action: str = "",
    action_detail: str = "",
    observation: str = "",
    tokens: int = 0,
):
    status = {
        "timestamp": datetime.now().isoformat(),
        "step": step,
        "total_steps": total_steps,
        "tokens": tokens,
        "thought": thought,
        "action": action,
        "action_detail": action_detail,
        "observation": observation[:200],
    }
    _publish("AGENT_UPDATE", status)


def emit_gui_aura(
    active: bool,
    mode: str = "gui",
    window_rect=None,
    screen_size=None,
    owner: str = "fast",
):
    payload = {
        "event": "aura",
        "timestamp": datetime.now().isoformat(),
        "active": bool(active),
        "mode": str(mode or "gui"),
        "owner": str(owner or ""),
    }
    if window_rect is not None and len(window_rect) == 4:
        try:
            payload["window_rect"] = [int(v) for v in window_rect]
        except (ValueError, TypeError):
            pass
    if screen_size is not None and len(screen_size) == 2:
        try:
            payload["screen_size"] = [int(screen_size[0]), int(screen_size[1])]
        except (ValueError, TypeError):
            pass
    _publish("GUI_OVERLAY", payload)


def emit_gui_effect(
    kind: str = "click",
    x=None,
    y=None,
    from_x=None,
    from_y=None,
    end_x=None,
    end_y=None,
    bbox=None,
    label: str = "",
    keys=None,
    direction: str = "",
    accent: str = "gui",
    duration_ms: int = 460,
    glide_ms: int = 0,
    screen_size=None,
):
    payload = {
        "event": "effect",
        "timestamp": datetime.now().isoformat(),
        "kind": str(kind or "click"),
        "label": str(label or "")[:54],
        "accent": str(accent or "gui"),
        "duration_ms": int(duration_ms or 460),
        "glide_ms": int(glide_ms or 0),
    }
    if x is not None and y is not None:
        try:
            payload["x"] = int(x)
            payload["y"] = int(y)
        except (ValueError, TypeError):
            pass
    if from_x is not None and from_y is not None:
        try:
            payload["from_x"] = int(from_x)
            payload["from_y"] = int(from_y)
        except (ValueError, TypeError):
            pass
    if end_x is not None and end_y is not None:
        try:
            payload["end_x"] = int(end_x)
            payload["end_y"] = int(end_y)
        except (ValueError, TypeError):
            pass
    if bbox is not None and len(bbox) == 4:
        try:
            payload["bbox"] = [int(v) for v in bbox]
        except (ValueError, TypeError):
            pass
    if keys:
        if isinstance(keys, (list, tuple)):
            clean_keys = [str(k).strip() for k in keys if str(k or "").strip()]
            if clean_keys:
                payload["keys"] = clean_keys[:6]
        elif isinstance(keys, str) and keys.strip():
            payload["keys"] = [keys.strip()]
    if direction:
        payload["direction"] = str(direction).strip().lower()
    if screen_size is not None and len(screen_size) == 2:
        try:
            payload["screen_size"] = [int(screen_size[0]), int(screen_size[1])]
        except (ValueError, TypeError):
            pass
    _publish("GUI_OVERLAY", payload)


def hide_gui_overlay(immediate: bool = False, owner: str = ""):
    payload = {
        "event": "hide",
        "timestamp": datetime.now().isoformat(),
        "immediate": bool(immediate),
        "owner": str(owner or ""),
    }
    _publish("GUI_OVERLAY", payload)


def update_fast_status(
    state: str,
    title: str = "",
    detail: str = "",
    step: int = 0,
    total_steps: int = 0,
    elapsed_s: float = 0.0,
    show_esc: bool = False,
    aura=None,
    auto_hide_ms: int = 0,
):
    state_str = str(state or "thinking")
    payload = {
        "event": "status",
        "timestamp": datetime.now().isoformat(),
        "state": state_str,
        "title": str(title or "")[:48],
        "detail": str(detail or "")[:120],
        "step": int(step or 0),
        "total_steps": int(total_steps or 0),
        "elapsed_s": round(float(elapsed_s or 0.0), 2),
        "show_esc": bool(show_esc),
        "auto_hide_ms": int(auto_hide_ms or 0),
    }
    if aura is not None:
        payload["aura"] = bool(aura)
    _publish("FAST_UPDATE", payload)

    state_l = state_str.lower()
    if aura is not None:
        aura_mode = "warning" if state_l == "warning" else "gui"
        emit_gui_aura(active=bool(aura), mode=aura_mode, owner="fast")
    elif state_l in ("done", "aborted", "error", "idle", "hide"):
        emit_gui_aura(active=False, owner="fast")
    elif state_l == "warning":
        emit_gui_aura(active=True, mode="warning", owner="fast")


def emit_fast_target(
    kind: str = "click",
    x=None,
    y=None,
    bbox=None,
    label: str = "",
    accent: str = "gui",
    duration_ms: int = 460,
    screen_size=None,
):
    emit_gui_effect(
        kind=kind,
        x=x,
        y=y,
        bbox=bbox,
        label=label,
        accent=accent,
        duration_ms=duration_ms,
        screen_size=screen_size,
    )


def update_fast_reply(
    text: str,
    streaming: bool = False,
    mood: str = "",
    elapsed_s: float = 0.0,
    auto_hide_ms: int = 0,
):
    payload = {
        "event": "reply",
        "timestamp": datetime.now().isoformat(),
        "state": "reply",
        "text": str(text or "")[:1400],
        "streaming": bool(streaming),
        "mood": str(mood or "")[:24],
        "elapsed_s": round(float(elapsed_s or 0.0), 2),
        "auto_hide_ms": int(auto_hide_ms or 0),
    }
    _publish("FAST_UPDATE", payload)
    if not streaming:
        emit_gui_aura(active=False, owner="fast")


def hide_fast_hud(immediate: bool = False):
    payload = {
        "event": "hide",
        "timestamp": datetime.now().isoformat(),
        "immediate": bool(immediate),
    }
    _publish("FAST_UPDATE", payload)
    hide_gui_overlay(immediate=immediate, owner="fast")


def update_typing_status_zmq(status: str, text: str = "", immediate: bool = False) -> bool:
    payload = {
        "event": "typing",
        "timestamp": datetime.now().isoformat(),
        "status": str(status or "idle"),
        "text": str(text or ""),
        "immediate": bool(immediate),
    }
    return _publish("TYPING_UPDATE", payload)


def hide_typing_popup_zmq(immediate: bool = False) -> bool:
    return update_typing_status_zmq("hide", "", immediate=immediate)


def emit_screen_canvas(payload: dict) -> bool:
    if not isinstance(payload, dict):
        return False
    data = dict(payload)
    data.setdefault("timestamp", datetime.now().isoformat())
    return _publish("SCREEN_CANVAS", data)


def clear_screen_canvas_zmq(group: str = "", immediate: bool = False) -> bool:
    return emit_screen_canvas({
        "action": "clear",
        "group": str(group or "").strip(),
        "immediate": bool(immediate),
    })


_CANVAS_FEEDBACK_ADDR = "tcp://127.0.0.1:5558"
_feedback_lock = threading.Lock()
_feedback_started = False
_feedback_handlers = []


def register_canvas_feedback_handler(handler) -> None:
    if not callable(handler):
        return
    with _feedback_lock:
        if handler not in _feedback_handlers:
            _feedback_handlers.append(handler)


def _dispatch_canvas_feedback(payload: dict) -> None:
    if not isinstance(payload, dict):
        return
    try:
        from tools.SystemTools.ScreenCanvasTool import handle_canvas_feedback
        handle_canvas_feedback(payload)
    except Exception:
        pass
    with _feedback_lock:
        handlers = list(_feedback_handlers)
    for fn in handlers:
        try:
            fn(payload)
        except Exception:
            pass


def _canvas_feedback_loop() -> None:
    pull_sock = None
    try:
        pull_sock = context.socket(zmq.PULL)
        pull_sock.setsockopt(zmq.LINGER, 0)
        pull_sock.bind(_CANVAS_FEEDBACK_ADDR)
    except Exception:
        if pull_sock is not None:
            try:
                pull_sock.close()
            except Exception:
                pass
        return

    poller = zmq.Poller()
    poller.register(pull_sock, zmq.POLLIN)

    try:
        while True:
            try:
                from core.utils.shutdown import is_shutdown
                if is_shutdown():
                    break
            except Exception:
                pass
            socks = dict(poller.poll(250))
            if pull_sock in socks and socks[pull_sock] == zmq.POLLIN:
                for _ in range(50):
                    try:
                        msg = pull_sock.recv_json(flags=zmq.NOBLOCK)
                        if isinstance(msg, dict):
                            _dispatch_canvas_feedback(msg)
                    except zmq.Again:
                        break
                    except Exception:
                        break
    finally:
        try:
            pull_sock.close()
        except Exception:
            pass


def start_canvas_feedback_listener() -> None:
    global _feedback_started
    with _feedback_lock:
        if _feedback_started:
            return
        _feedback_started = True
    t = threading.Thread(target=_canvas_feedback_loop, daemon=True, name="CanvasFeedbackListener")
    t.start()


start_canvas_feedback_listener()
