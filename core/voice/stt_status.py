import json
import logging
import socket
import threading

_udp_lock = threading.Lock()
udp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
UDP_IP = "127.0.0.1"
UDP_PORT = 5556


def _send_udp(payload: dict) -> None:
    try:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        with _udp_lock:
            udp_socket.sendto(raw, (UDP_IP, UDP_PORT))
    except Exception as e:
        logging.error(f"Failed to send STT UDP payload: {e}")


def update_stt_status(
    status: str,
    text: str = "",
    interim: str = "",
    energy=None,
    bands=None,
    ttl_ms: int = 0,
    queued: int = 0,
):
    data = {
        "event": "status",
        "status": str(status or "idle"),
        "text": str(text or ""),
    }
    if interim:
        data["interim"] = str(interim)
    if energy is not None:
        try:
            data["energy"] = round(max(0.0, min(1.0, float(energy))), 3)
        except (ValueError, TypeError):
            pass
    if bands is not None:
        try:
            data["bands"] = [round(max(0.0, min(1.0, float(v))), 3) for v in list(bands)[:5]]
        except (ValueError, TypeError):
            pass
    if ttl_ms and int(ttl_ms) > 0:
        data["ttl_ms"] = int(ttl_ms)
    if queued and int(queued) > 0:
        data["queued"] = int(queued)
    _send_udp(data)


def update_stt_audio(energy: float, bands=None):
    try:
        payload = {
            "event": "audio",
            "energy": round(max(0.0, min(1.0, float(energy))), 3),
        }
        if bands is not None:
            payload["bands"] = [round(max(0.0, min(1.0, float(v))), 3) for v in list(bands)[:5]]
        _send_udp(payload)
    except Exception:
        pass


def hide_stt_popup():
    update_stt_status("idle", "")


def exit_stt_popup():
    update_stt_status("exit", "")
