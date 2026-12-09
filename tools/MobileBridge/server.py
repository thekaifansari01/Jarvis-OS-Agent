import os
import re
import sys
import io
import time
import asyncio
import uuid
import json
import socket
import secrets
import hashlib
import shutil
import ipaddress
import threading
import subprocess
import urllib.parse
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request, UploadFile, File, Query
from fastapi.responses import PlainTextResponse, Response, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel
from typing import Any, Dict, List, Optional

try:
    import qrcode
    from qrcode.image.pil import PilImage
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "qrcode[pil]"])
    import qrcode
    from qrcode.image.pil import PilImage

try:
    import multipart
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "python-multipart"])
    import multipart

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.logger.logger import logger

BIND_HOST = "0.0.0.0"
PORT = int(os.getenv("JARVIS_MOBILE_PORT", "8090"))
DISCOVERY_PORT = PORT + 1
ASYNC_THRESHOLD_BYTES = 50 * 1024 * 1024
FILE_REGISTRY_TTL = 7200
IP_CACHE_TTL = 30.0
TRANSFER_INACTIVITY_TIMEOUT = 60.0

SESSION_DIR = os.path.join(PROJECT_ROOT, "Data", "SessionCookies")
os.makedirs(SESSION_DIR, exist_ok=True)
STATE_FILE = os.path.join(SESSION_DIR, "connected_devices.json")
META_STATE_FILE = os.path.join(SESSION_DIR, "connected_devices_meta.json")
TOKEN_FILE = os.path.join(SESSION_DIR, "mobile_bridge_token.json")
SETTINGS_FILE = os.path.join(SESSION_DIR, "mobile_bridge_settings.json")

USER_HOME = os.path.expanduser("~")
PC_SHARE_DIR = os.path.join(USER_HOME, "Documents", "Jarvis", "JarvisShare")
os.makedirs(PC_SHARE_DIR, exist_ok=True)

STAGING_DIR = os.path.join(PROJECT_ROOT, "Data", "Staging")
os.makedirs(STAGING_DIR, exist_ok=True)

DEFAULT_IGNORE_PACKAGES = [
    "com.whatsapp",
    "com.whatsapp.w4b",
    "com.google.android.gm",
    "org.telegram.messenger",
    "org.telegram.messenger.web",
    "org.thunderdog.challegram",
    "com.termux",
    "com.termux.api",
    "android",
    "com.android.systemui",
]

OTP_CONTEXT_RE = re.compile(
    r"\b(?:otp|one[\s\-]?time[\s\-]?password|verification\s+code|verify|security\s+code|"
    r"passcode|login\s+code|2fa|auth\s+code|pin\s+is|code\s+is|txn|transaction|upi|mpin)\b",
    re.IGNORECASE,
)
OTP_CODE_RE = re.compile(r"(?<![A-Za-z0-9.,/₹$])(\d{4,8})(?![A-Za-z0-9.,/])")
CURRENCY_PREFIX_RE = re.compile(r"(?:rs\.?|inr|₹|\$)\s*$", re.IGNORECASE)

devices: Dict[str, WebSocket] = {}
device_meta: Dict[str, Dict[str, Any]] = {}
device_battery_alerts: Dict[str, Dict[str, bool]] = {}
device_notifications: Dict[str, List[Dict[str, Any]]] = {}
recent_notifications: List[Dict[str, Any]] = []
recent_activity: List[Dict[str, Any]] = []
ui_clients: List[WebSocket] = []
event_clients: List[WebSocket] = []
pending_requests: Dict[str, asyncio.Future] = {}
pending_device_map: Dict[str, str] = {}
registered_files: Dict[str, Dict[str, Any]] = {}
transfer_jobs: Dict[str, Dict[str, Any]] = {}
_discovery_transport = None

_ip_cache_lock = threading.Lock()
_cached_ips = ["127.0.0.1"]
_cached_ips_ts = 0.0


def _atomic_write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.{uuid.uuid4().hex}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _load_or_create_token() -> str:
    try:
        if os.path.isfile(TOKEN_FILE):
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            tok = str(data.get("token") or "").strip()
            if len(tok) >= 16:
                return tok
    except Exception:
        pass
    tok = secrets.token_urlsafe(24)
    try:
        _atomic_write_json(TOKEN_FILE, {"token": tok, "created_at": time.time()})
    except Exception as e:
        logger.error(f"Mobile Bridge: Failed to persist auth token -> {e}")
    return tok


def _load_settings() -> Dict[str, Any]:
    defaults = {
        "otp_auto_clipboard": True,
        "ignore_packages": list(DEFAULT_IGNORE_PACKAGES),
    }
    try:
        if os.path.isfile(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                defaults["otp_auto_clipboard"] = bool(saved.get("otp_auto_clipboard", True))
                pkgs = saved.get("ignore_packages")
                if isinstance(pkgs, list):
                    defaults["ignore_packages"] = [str(p).strip().lower() for p in pkgs if str(p).strip()]
    except Exception:
        pass
    return defaults


def _save_settings(settings_dict: Dict[str, Any]) -> None:
    try:
        _atomic_write_json(SETTINGS_FILE, settings_dict)
    except Exception as e:
        logger.error(f"Mobile Bridge: Failed to save settings -> {e}")


BRIDGE_TOKEN = _load_or_create_token()
BRIDGE_TOKEN_HASH = hashlib.sha256(BRIDGE_TOKEN.encode("utf-8")).hexdigest()[:16]
bridge_settings = _load_settings()


def _token_matches(candidate: Optional[str]) -> bool:
    if not candidate:
        return False
    return secrets.compare_digest(str(candidate).strip(), BRIDGE_TOKEN)


def _extract_http_token(request: Request) -> str:
    header_tok = (request.headers.get("x-jarvis-token") or "").strip()
    if header_tok:
        return header_tok
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (request.query_params.get("token") or "").strip()


def _is_loopback_client(host: Optional[str]) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def _verify_http_auth(request: Request) -> None:
    candidate = _extract_http_token(request)
    if candidate:
        if _token_matches(candidate):
            return
        raise HTTPException(status_code=401, detail="Invalid Jarvis Mobile Bridge token.")
    client_host = request.client.host if request.client else ""
    has_origin = bool(request.headers.get("origin"))
    if _is_loopback_client(client_host) and not has_origin:
        return
    raise HTTPException(status_code=401, detail="Missing Jarvis Mobile Bridge token.")


def _verify_ws_auth(websocket: WebSocket) -> bool:
    candidate = (
        (websocket.headers.get("x-jarvis-token") or "").strip()
        or (websocket.query_params.get("token") or "").strip()
    )
    if candidate:
        return _token_matches(candidate)
    client_host = websocket.client.host if websocket.client else ""
    has_origin = bool(websocket.headers.get("origin"))
    return _is_loopback_client(client_host) and not has_origin


def _is_valid_ipv4(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
        return True
    except Exception:
        return False


def _is_usable_network_ip(ip: str) -> bool:
    if not ip or not _is_valid_ipv4(ip):
        return False
    addr = ipaddress.IPv4Address(ip)
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        return False
    return True


def _ip_priority(ip: str) -> int:
    if ip.startswith("192.168.56."):
        return 4
    if ip.startswith("192.168."):
        return 0
    if ip.startswith("10."):
        return 1
    try:
        addr = ipaddress.IPv4Address(ip)
        if addr in ipaddress.IPv4Network("100.64.0.0/10"):
            return 2
        if addr in ipaddress.IPv4Network("172.16.0.0/12"):
            return 3
    except Exception:
        pass
    return 5


def _discover_candidate_ips() -> List[str]:
    discovered = []
    seen = set()

    def _add(ip: str):
        if _is_usable_network_ip(ip) and ip not in seen:
            seen.add(ip)
            discovered.append(ip)

    probe_targets = [
        ("8.8.8.8", 80),
        ("1.1.1.1", 80),
        ("192.168.43.1", 80),
        ("192.168.137.1", 80),
        ("192.168.1.1", 80),
        ("192.168.0.1", 80),
    ]
    probe_primary = None
    for host, port in probe_targets:
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.6)
            s.connect((host, port))
            ip = s.getsockname()[0]
            if _is_usable_network_ip(ip):
                if probe_primary is None:
                    probe_primary = ip
                _add(ip)
        except Exception:
            pass
        finally:
            if s is not None:
                try:
                    s.close()
                except Exception:
                    pass

    try:
        hostname = socket.gethostname()
        _, _, ips = socket.gethostbyname_ex(hostname)
        for ip in ips:
            _add(ip)
    except Exception:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            _add(info[4][0])
    except Exception:
        pass

    if not discovered:
        return ["127.0.0.1"]

    discovered.sort(key=lambda ip: (_ip_priority(ip), 0 if ip == probe_primary else 1, ip))
    return discovered


def get_candidate_ips(force_refresh: bool = False) -> List[str]:
    global _cached_ips, _cached_ips_ts
    now = time.time()
    with _ip_cache_lock:
        if (
            not force_refresh
            and _cached_ips_ts > 0
            and (now - _cached_ips_ts) < IP_CACHE_TTL
            and _cached_ips
            and not _cached_ips[0].startswith("127.")
        ):
            return list(_cached_ips)
    fresh = _discover_candidate_ips()
    with _ip_cache_lock:
        _cached_ips = list(fresh)
        _cached_ips_ts = time.time()
        return list(_cached_ips)


def get_cached_ips_fast() -> List[str]:
    with _ip_cache_lock:
        return list(_cached_ips) if _cached_ips else ["127.0.0.1"]


def get_local_ip() -> str:
    return get_candidate_ips()[0]


def _resolve_target_ip(requested_ip: Optional[str] = None) -> str:
    if requested_ip:
        cleaned = requested_ip.strip()
        if _is_valid_ipv4(cleaned):
            return cleaned
    return get_local_ip()


def _extract_request_host_ip(request: Request) -> str:
    host_header = (request.headers.get("host") or "").strip()
    if host_header:
        host_only = host_header.split(":")[0].strip("[]")
        if _is_usable_network_ip(host_only):
            return host_only
    return get_local_ip()


def build_pairing_command(ip: str, port: int = PORT) -> str:
    q_token = urllib.parse.quote(BRIDGE_TOKEN, safe="")
    return (
        f'curl -fsSL --connect-timeout 8 --max-time 25 '
        f'"http://{ip}:{port}/api/setup?token={q_token}" -o ~/.jarvis_bridge.py && '
        f"python ~/.jarvis_bridge.py"
    )


def update_state_file() -> None:
    try:
        _atomic_write_json(STATE_FILE, list(devices.keys()))
        meta_snapshot = {}
        for did in list(devices.keys()):
            m = device_meta.get(did, {})
            meta_snapshot[did] = {
                "battery": m.get("battery"),
                "storage": m.get("storage"),
                "network": m.get("network"),
                "capabilities": m.get("capabilities") or {},
                "connected_at": m.get("connected_at"),
            }
        _atomic_write_json(META_STATE_FILE, meta_snapshot)
    except Exception as e:
        logger.error(f"Mobile Bridge: Failed to update state file -> {e}")


def fail_pending_requests_for_device(device_id: str, reason: str = "Device disconnected") -> None:
    stale_ids = [req_id for req_id, dev_id in list(pending_device_map.items()) if dev_id == device_id]
    for req_id in stale_ids:
        pending_device_map.pop(req_id, None)
        fut = pending_requests.pop(req_id, None)
        if fut is not None and not fut.done():
            fut.set_result({
                "error": f"{reason} ({device_id})",
                "error_code": "device_disconnected",
                "returncode": -1,
            })


def get_pc_clipboard_text() -> str:
    if sys.platform == "win32":
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"],
                timeout=5,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            return out.decode("utf-8", errors="replace").rstrip("\r\n")
        except Exception:
            pass
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            text = root.clipboard_get()
        except Exception:
            text = ""
        root.destroy()
        return text
    except Exception:
        return ""


def set_pc_clipboard_text(text: str) -> bool:
    if sys.platform == "win32":
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                ["clip"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            proc.communicate(input=text.encode("utf-16le"), timeout=5)
            return proc.returncode == 0
        except Exception:
            pass
    try:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()
        return True
    except Exception:
        return False


def extract_otp_code(title: str, content: str) -> str:
    combined = f"{title or ''} {content or ''}".strip()
    if not combined or not OTP_CONTEXT_RE.search(combined):
        return ""
    for match in OTP_CODE_RE.finditer(combined):
        code = match.group(1)
        start = match.start(1)
        prefix = combined[max(0, start - 10):start]
        if CURRENCY_PREFIX_RE.search(prefix):
            continue
        if len(code) == 4 and code.startswith(("19", "20")):
            continue
        return code
    return ""


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data: bytes, addr):
        try:
            msg = json.loads(data.decode("utf-8", errors="ignore"))
            if not isinstance(msg, dict):
                return
            if msg.get("magic") != "JARVIS_DISCOVER_V1":
                return
            if not secrets.compare_digest(str(msg.get("token_hash") or ""), BRIDGE_TOKEN_HASH):
                return
            reply = json.dumps({
                "magic": "JARVIS_HERE_V1",
                "port": PORT,
                "ips": get_cached_ips_fast(),
            }).encode("utf-8")
            self.transport.sendto(reply, addr)
        except Exception:
            pass


async def _start_udp_discovery():
    global _discovery_transport
    try:
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _DiscoveryProtocol(),
            local_addr=("0.0.0.0", DISCOVERY_PORT),
            allow_broadcast=True,
        )
        _discovery_transport = transport
        logger.info(f"Mobile Bridge: UDP LAN discovery listening on port {DISCOVERY_PORT}")
    except Exception as e:
        logger.warning(f"Mobile Bridge: UDP discovery disabled -> {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _discovery_transport
    if sys.platform == "win32":
        loop = asyncio.get_running_loop()
        default_handler = loop.get_exception_handler()

        def _quiet_win_reset(loop_obj, context):
            exc = context.get("exception")
            if isinstance(exc, ConnectionResetError) and getattr(exc, "winerror", None) == 10054:
                return
            if default_handler is not None:
                default_handler(loop_obj, context)
            else:
                loop_obj.default_exception_handler(context)

        loop.set_exception_handler(_quiet_win_reset)

    candidates = await run_in_threadpool(get_candidate_ips, True)
    await _start_udp_discovery()
    update_state_file()
    logger.info(
        f"Mobile Bridge Service Started on {BIND_HOST}:{PORT} "
        f"(LAN IP: {candidates[0]}). Connected devices: {list(devices.keys())}"
    )
    try:
        yield
    finally:
        if _discovery_transport is not None:
            try:
                _discovery_transport.close()
            except Exception:
                pass
            _discovery_transport = None
        for dev_id in list(devices.keys()):
            fail_pending_requests_for_device(dev_id, "Server shutting down")
        devices.clear()
        device_meta.clear()
        device_notifications.clear()
        update_state_file()


app = FastAPI(title="Jarvis Mobile Bridge", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=False,
)


class CommandRequest(BaseModel):
    target_device: str
    command: str
    timeout: Optional[float] = 90.0


class StructuredActionRequest(BaseModel):
    device_id: Optional[str] = None
    action: str
    params: Optional[Dict[str, Any]] = None
    timeout: Optional[float] = 65.0


class RegisterFilesRequest(BaseModel):
    file_paths: List[str]


class TransferRequest(BaseModel):
    direction: str
    device_id: Optional[str] = None
    file_paths: List[str]
    background: Optional[bool] = False


class QuickActionRequest(BaseModel):
    action: str
    payload: Optional[str] = None


class SettingsUpdateRequest(BaseModel):
    otp_auto_clipboard: Optional[bool] = None
    ignore_packages: Optional[List[str]] = None


def serialize_devices() -> List[Dict[str, Any]]:
    out = []
    for did in list(devices.keys()):
        meta = device_meta.get(did, {})
        out.append({
            "id": did,
            "battery": meta.get("battery"),
            "storage": meta.get("storage"),
            "network": meta.get("network"),
            "capabilities": meta.get("capabilities") or {},
        })
    return out


async def broadcast_ui(message: dict) -> None:
    dead = []
    for c in list(ui_clients):
        try:
            await c.send_json(message)
        except Exception:
            dead.append(c)
    for c in dead:
        if c in ui_clients:
            ui_clients.remove(c)


async def broadcast_event(message: dict) -> None:
    dead = []
    for c in list(event_clients):
        try:
            await c.send_json(message)
        except Exception:
            dead.append(c)
    for c in dead:
        if c in event_clients:
            event_clients.remove(c)


def _record_activity(entry: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(entry)
    item.setdefault("id", uuid.uuid4().hex[:8])
    item.setdefault("ts", time.strftime("%H:%M:%S"))
    recent_activity.insert(0, item)
    if len(recent_activity) > 40:
        del recent_activity[40:]
    return item


def _cleanup_job_resources(job: Dict[str, Any]) -> None:
    for t in job.get("tokens") or []:
        registered_files.pop(t, None)
    for p in job.get("temp_paths") or []:
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass
    job["tokens"] = []
    job["temp_paths"] = []


def cleanup_registered_files() -> None:
    now = time.time()
    active_job_tokens = set()
    for job in list(transfer_jobs.values()):
        if job.get("status") == "running":
            for t in job.get("tokens") or []:
                active_job_tokens.add(t)
    expired = [
        token for token, info in list(registered_files.items())
        if token not in active_job_tokens and (now - info.get("created_at", 0)) > FILE_REGISTRY_TTL
    ]
    for token in expired:
        info = registered_files.pop(token, None)
        if info:
            path = info.get("path", "")
            if path.startswith(STAGING_DIR) and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass
    stale_jobs = [
        jid for jid, job in list(transfer_jobs.items())
        if job.get("status") != "running" and (now - job.get("updated_at", job.get("created_at", 0))) > 3600
    ]
    for jid in stale_jobs:
        transfer_jobs.pop(jid, None)


def resolve_unique_save_path(directory: str, filename: str) -> str:
    safe_name = os.path.basename(filename.strip()) or f"file_{int(time.time())}"
    candidate = os.path.join(directory, safe_name)
    if not os.path.exists(candidate):
        return candidate
    name, ext = os.path.splitext(safe_name)
    counter = 1
    while True:
        candidate = os.path.join(directory, f"{name}_{counter}{ext}")
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _format_mobile_error_detail(resp: dict, fallback: str) -> str:
    raw = str(resp.get("error") or resp.get("result") or fallback).strip()
    lower = raw.lower()
    if resp.get("returncode") == 127 or ("not found" in lower and "termux-" in lower):
        return f"Termux:API missing on phone ({raw}). Install 'pkg install termux-api' and the Termux:API Android app."
    return raw or fallback


async def send_device_request(device_id: str, payload: dict, timeout: float = 90.0):
    if device_id not in devices:
        raise HTTPException(status_code=404, detail=f"Device '{device_id}' is offline.")
    ws = devices[device_id]
    req_id = str(uuid.uuid4())
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    pending_requests[req_id] = future
    pending_device_map[req_id] = device_id
    payload["req_id"] = req_id

    try:
        await ws.send_json(payload)
    except Exception as e:
        pending_requests.pop(req_id, None)
        pending_device_map.pop(req_id, None)
        if not future.done():
            future.cancel()
        raise HTTPException(status_code=502, detail=f"Failed to send request to device '{device_id}': {e}")

    try:
        return await asyncio.wait_for(future, timeout=timeout)
    except asyncio.TimeoutError:
        if not future.done():
            future.cancel()
        return {
            "error": f"Timeout: Device '{device_id}' did not respond within {int(timeout)} seconds.",
            "error_code": "timeout",
            "returncode": -1,
        }
    finally:
        pending_requests.pop(req_id, None)
        pending_device_map.pop(req_id, None)


async def send_transfer_request_with_activity(
    job_id: str,
    device_id: str,
    payload: dict,
    inactivity_timeout: float = TRANSFER_INACTIVITY_TIMEOUT,
):
    if device_id not in devices:
        return {"error": f"Device '{device_id}' is offline.", "error_code": "device_disconnected", "returncode": -1}
    ws = devices[device_id]
    req_id = str(uuid.uuid4())
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    pending_requests[req_id] = future
    pending_device_map[req_id] = device_id
    payload["req_id"] = req_id
    payload["job_id"] = job_id

    try:
        await ws.send_json(payload)
    except Exception as e:
        pending_requests.pop(req_id, None)
        pending_device_map.pop(req_id, None)
        if not future.done():
            future.cancel()
        return {"error": f"Failed to send transfer request: {e}", "error_code": "send_failed", "returncode": -1}

    try:
        while not future.done():
            job = transfer_jobs.get(job_id)
            if job and job.get("cancel_requested"):
                return {"error": "Transfer cancelled by user.", "error_code": "cancelled", "returncode": -1}
            last_act = (job.get("last_activity") if job else None) or time.time()
            if (time.time() - last_act) > inactivity_timeout:
                if not future.done():
                    future.cancel()
                return {
                    "error": f"Transfer stalled for {int(inactivity_timeout)}s with no data movement.",
                    "error_code": "timeout",
                    "returncode": -1,
                }
            try:
                return await asyncio.wait_for(asyncio.shield(future), timeout=2.0)
            except asyncio.TimeoutError:
                continue
        return future.result()
    finally:
        pending_requests.pop(req_id, None)
        pending_device_map.pop(req_id, None)


def _device_server_ip(device_id: str) -> str:
    meta = device_meta.get(device_id, {})
    srv_ip = meta.get("server_ip")
    if srv_ip and _is_usable_network_ip(srv_ip):
        return srv_ip
    return get_local_ip()


def _parse_range_header(range_header: str, total_size: int):
    if not range_header:
        return None
    m = re.match(r"^\s*bytes=(\d+)-(\d*)\s*$", range_header, re.IGNORECASE)
    if not m:
        return None
    start = int(m.group(1))
    end_str = m.group(2)
    if start >= total_size:
        raise HTTPException(
            status_code=416,
            detail="Requested range not satisfiable",
            headers={"Content-Range": f"bytes */{total_size}"},
        )
    end = int(end_str) if end_str else (total_size - 1)
    end = min(end, total_size - 1)
    if end < start:
        raise HTTPException(
            status_code=416,
            detail="Invalid byte range",
            headers={"Content-Range": f"bytes */{total_size}"},
        )
    return start, end


@app.get("/api/health")
async def health_check(request: Request):
    candidates = get_cached_ips_fast()
    return {
        "status": "online",
        "host": BIND_HOST,
        "port": PORT,
        "local_ip": candidates[0],
        "candidate_ips": candidates,
        "connected_devices": list(devices.keys()),
        "device_count": len(devices),
    }


@app.get("/api/settings")
async def get_settings_endpoint(request: Request):
    _verify_http_auth(request)
    return dict(bridge_settings)


@app.post("/api/settings")
async def update_settings_endpoint(request: Request, req: SettingsUpdateRequest):
    _verify_http_auth(request)
    if req.otp_auto_clipboard is not None:
        bridge_settings["otp_auto_clipboard"] = bool(req.otp_auto_clipboard)
    if req.ignore_packages is not None:
        bridge_settings["ignore_packages"] = [str(p).strip().lower() for p in req.ignore_packages if str(p).strip()]
    _save_settings(bridge_settings)
    await broadcast_ui({"type": "settings_updated", "settings": dict(bridge_settings)})
    return {"status": "success", "settings": dict(bridge_settings)}


@app.get("/api/local_ip")
async def local_ip_endpoint(
    request: Request,
    ip: Optional[str] = Query(default=None),
    refresh: bool = Query(default=False),
):
    _verify_http_auth(request)
    candidates = await run_in_threadpool(get_candidate_ips, refresh)
    selected = _resolve_target_ip(ip)
    return {
        "ip": selected,
        "port": PORT,
        "candidates": candidates,
        "command": build_pairing_command(selected, PORT),
        "is_loopback": selected.startswith("127."),
    }


@app.post("/api/register_files")
async def register_files_for_download(request: Request, req: RegisterFilesRequest):
    _verify_http_auth(request)
    cleanup_registered_files()
    items = []
    missing = []
    for p in req.file_paths:
        abs_p = os.path.abspath(p)
        if not os.path.isfile(abs_p):
            missing.append(p)
            continue
        token = uuid.uuid4().hex
        name = os.path.basename(abs_p)
        size = os.path.getsize(abs_p)
        registered_files[token] = {
            "path": abs_p,
            "filename": name,
            "size": size,
            "created_at": time.time(),
            "job_id": None,
        }
        items.append({
            "token": token,
            "filename": name,
            "size": size,
            "url_path": f"/api/download/{token}",
        })
    if missing:
        raise HTTPException(status_code=400, detail=f"Files not found on PC: {missing}")
    return {"status": "success", "files": items}


@app.get("/api/download/{identifier:path}")
async def download_file(
    identifier: str,
    request: Request,
    job_id: Optional[str] = Query(default=None),
):
    _verify_http_auth(request)
    cleanup_registered_files()
    decoded_id = urllib.parse.unquote(identifier)
    target_path = None
    display_name = None
    cleanup_token = None
    linked_job_id = job_id

    if decoded_id in registered_files:
        info = registered_files[decoded_id]
        target_path = info["path"]
        display_name = info["filename"]
        cleanup_token = decoded_id
        if not linked_job_id:
            linked_job_id = info.get("job_id")
    else:
        staged_path = os.path.join(STAGING_DIR, os.path.basename(decoded_id))
        if os.path.isfile(staged_path):
            target_path = staged_path
            display_name = os.path.basename(staged_path)

    if not target_path or not os.path.isfile(target_path):
        raise HTTPException(status_code=404, detail="File not found")

    total_size = os.path.getsize(target_path)
    byte_range = _parse_range_header(request.headers.get("range", ""), total_size)
    if byte_range is not None:
        start_byte, end_byte = byte_range
        status_code = 206
    else:
        start_byte, end_byte = 0, max(0, total_size - 1)
        status_code = 200

    content_length = (end_byte - start_byte + 1) if total_size > 0 else 0

    async def file_streamer():
        streamed = 0
        completed = False
        cancelled = False
        chunk_size = 256 * 1024
        job = transfer_jobs.get(linked_job_id) if linked_job_id else None
        if job:
            job["current_file"] = display_name
            job["last_activity"] = time.time()
        await broadcast_ui({
            "type": "transfer_start",
            "job_id": linked_job_id,
            "direction": "pc_to_mobile",
            "filename": display_name,
            "total": total_size,
        })
        last_emit = 0.0
        try:
            with open(target_path, "rb") as f:
                if start_byte > 0:
                    f.seek(start_byte)
                remaining = content_length
                while remaining > 0:
                    if job and job.get("cancel_requested"):
                        cancelled = True
                        break
                    to_read = min(chunk_size, remaining)
                    chunk = await run_in_threadpool(f.read, to_read)
                    if not chunk:
                        break
                    streamed += len(chunk)
                    remaining -= len(chunk)
                    now = time.time()
                    overall_sent = start_byte + streamed
                    if job:
                        job["last_activity"] = now
                        job["transferred_bytes"] = overall_sent
                        if total_size > 0:
                            job["percent"] = min(100, int((overall_sent / total_size) * 100))
                    if total_size > 0 and (now - last_emit > 0.25 or overall_sent >= total_size):
                        last_emit = now
                        pct = min(100, int((overall_sent / total_size) * 100))
                        await broadcast_ui({
                            "type": "transfer_progress",
                            "job_id": linked_job_id,
                            "direction": "pc_to_mobile",
                            "filename": display_name,
                            "percent": pct,
                            "transferred": overall_sent,
                            "total": total_size,
                        })
                    yield chunk
            completed = (not cancelled) and (streamed == content_length)
        finally:
            if completed and (start_byte + streamed) >= total_size:
                if not linked_job_id and cleanup_token:
                    registered_files.pop(cleanup_token, None)
                    if target_path.startswith(STAGING_DIR) and os.path.exists(target_path):
                        try:
                            os.remove(target_path)
                        except Exception:
                            pass
                await broadcast_ui({
                    "type": "transfer_complete",
                    "job_id": linked_job_id,
                    "direction": "pc_to_mobile",
                    "filename": display_name,
                    "total": total_size,
                })
            elif cancelled:
                await broadcast_ui({
                    "type": "transfer_cancelled",
                    "job_id": linked_job_id,
                    "direction": "pc_to_mobile",
                    "filename": display_name,
                })

    encoded_name = urllib.parse.quote(display_name)
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
        "Content-Length": str(content_length),
        "Accept-Ranges": "bytes",
    }
    if status_code == 206:
        headers["Content-Range"] = f"bytes {start_byte}-{end_byte}/{total_size}"
    return StreamingResponse(
        file_streamer(),
        status_code=status_code,
        media_type="application/octet-stream",
        headers=headers,
    )


async def _save_uploaded_stream(
    upload: UploadFile,
    expected_size: int = 0,
    job_id: Optional[str] = None,
) -> str:
    save_path = resolve_unique_save_path(PC_SHARE_DIR, upload.filename or "shared_file")
    filename = os.path.basename(save_path)
    total_size = expected_size if expected_size > 0 else (upload.size if upload.size else 0)
    job = transfer_jobs.get(job_id) if job_id else None

    if job:
        job["current_file"] = filename
        job["last_activity"] = time.time()

    try:
        disk_free = shutil.disk_usage(PC_SHARE_DIR).free
        needed = (total_size + 50 * 1024 * 1024) if total_size > 0 else (100 * 1024 * 1024)
        if disk_free < needed:
            raise HTTPException(
                status_code=507,
                detail=f"Not enough free space on PC ({round(disk_free / (1024 ** 3), 2)} GB free).",
            )
    except HTTPException:
        raise
    except Exception:
        pass

    await broadcast_ui({
        "type": "transfer_start",
        "job_id": job_id,
        "direction": "mobile_to_pc",
        "filename": filename,
        "total": total_size,
    })

    written = 0
    last_emit = 0.0
    chunk_size = 256 * 1024

    try:
        with open(save_path, "wb") as buffer:
            while True:
                if job and job.get("cancel_requested"):
                    raise RuntimeError("Transfer cancelled by user")
                chunk = await upload.read(chunk_size)
                if not chunk:
                    break
                await run_in_threadpool(buffer.write, chunk)
                written += len(chunk)
                now = time.time()
                if job:
                    job["last_activity"] = now
                    job["transferred_bytes"] = written
                    if total_size > 0:
                        job["percent"] = min(99, int((written / total_size) * 100))
                if now - last_emit > 0.25:
                    last_emit = now
                    pct = min(99, int((written / total_size) * 100)) if total_size > 0 else 50
                    await broadcast_ui({
                        "type": "transfer_progress",
                        "job_id": job_id,
                        "direction": "mobile_to_pc",
                        "filename": filename,
                        "percent": pct,
                        "transferred": written,
                        "total": total_size or written,
                    })
    except Exception as e:
        if os.path.exists(save_path):
            try:
                os.remove(save_path)
            except Exception:
                pass
        evt_type = "transfer_cancelled" if (job and job.get("cancel_requested")) else "transfer_error"
        await broadcast_ui({
            "type": evt_type,
            "job_id": job_id,
            "direction": "mobile_to_pc",
            "filename": filename,
            "error": str(e),
        })
        raise

    if job:
        job["last_activity"] = time.time()
        job["percent"] = 100
    await broadcast_ui({
        "type": "transfer_complete",
        "job_id": job_id,
        "direction": "mobile_to_pc",
        "filename": filename,
        "path": save_path,
        "total": written,
    })
    logger.info(f"Mobile Bridge: Received file from mobile -> {save_path} ({written} bytes)")
    return save_path


@app.post("/api/upload")
async def upload_file(
    request: Request,
    file: UploadFile = File(...),
    job_id: Optional[str] = Query(default=None),
):
    _verify_http_auth(request)
    expected_size = 0
    raw_size = request.headers.get("x-file-size") or request.headers.get("content-length") or "0"
    try:
        expected_size = int(raw_size)
    except Exception:
        expected_size = 0
    save_path = await _save_uploaded_stream(file, expected_size=expected_size, job_id=job_id)
    return {"status": "success", "path": save_path, "filename": os.path.basename(save_path)}


@app.post("/api/upload_batch")
async def upload_batch(request: Request, files: List[UploadFile] = File(...)):
    _verify_http_auth(request)
    saved = []
    errors = []
    for file in files:
        try:
            save_path = await _save_uploaded_stream(file)
            saved.append(save_path)
        except Exception as e:
            logger.error(f"Mobile Bridge: Failed saving {file.filename} -> {e}")
            errors.append({"file": file.filename, "error": str(e)})
    return {
        "status": "success" if not errors else ("partial" if saved else "error"),
        "count": len(saved),
        "saved": saved,
        "errors": errors,
    }


async def _execute_transfer_job(job_id: str, payload: dict, notify_proactive: bool = False):
    job = transfer_jobs.get(job_id)
    if not job:
        return {"status": "error", "error": "Transfer job not found."}
    device_id = job["device_id"]
    direction = job["direction"]
    try:
        resp = await send_transfer_request_with_activity(
            job_id=job_id,
            device_id=device_id,
            payload=payload,
            inactivity_timeout=TRANSFER_INACTIVITY_TIMEOUT,
        )
        job["updated_at"] = time.time()
        if job.get("cancel_requested") or resp.get("error_code") == "cancelled":
            job["status"] = "cancelled"
            job["error"] = "Cancelled by user"
            await broadcast_ui({
                "type": "transfer_cancelled",
                "job_id": job_id,
                "direction": direction,
                "filename": job.get("current_file") or ", ".join(job.get("files") or []),
            })
            return {"status": "cancelled", "job_id": job_id, "error": "Transfer cancelled by user."}

        if resp.get("returncode", 0) != 0 or resp.get("error"):
            err_detail = _format_mobile_error_detail(resp, "Transfer failed on mobile device")
            job["status"] = "failed"
            job["error"] = err_detail
            await broadcast_ui({
                "type": "transfer_error",
                "job_id": job_id,
                "direction": direction,
                "filename": job.get("current_file") or ", ".join(job.get("files") or []),
                "error": err_detail,
            })
            if notify_proactive:
                await broadcast_event({
                    "type": "system_alert",
                    "source": "Mobile Bridge",
                    "device_id": device_id,
                    "alert_kind": "transfer_failed",
                    "title": "File transfer failed",
                    "message": f"{direction} transfer failed on {device_id}: {err_detail}",
                    "raw_id": f"xfer_fail:{job_id}",
                })
            return {
                "status": "error",
                "job_id": job_id,
                "error_code": resp.get("error_code", "transfer_failed"),
                "error": err_detail,
            }

        saved_files = resp.get("saved_files") or job.get("files") or []
        job["status"] = "completed"
        job["percent"] = 100
        job["saved_files"] = saved_files
        job["detail"] = resp.get("result")
        if notify_proactive:
            names_preview = ", ".join(os.path.basename(str(f)) for f in saved_files[:3])
            if len(saved_files) > 3:
                names_preview += f" (+{len(saved_files) - 3} more)"
            await broadcast_event({
                "type": "system_alert",
                "source": "Mobile Bridge",
                "device_id": device_id,
                "alert_kind": "transfer_complete",
                "title": "File transfer complete",
                "message": f"Transfer complete ({direction}) for {names_preview} -> {job.get('destination')}",
                "raw_id": f"xfer_done:{job_id}",
            })
        return {
            "status": "success",
            "job_id": job_id,
            "device_id": device_id,
            "destination": job.get("destination"),
            "files": saved_files,
            "detail": resp.get("result"),
        }
    finally:
        _cleanup_job_resources(job)


@app.get("/api/transfer/status/{job_id}")
async def get_transfer_status(request: Request, job_id: str):
    _verify_http_auth(request)
    job = transfer_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Transfer job not found.")
    return {
        "job_id": job["job_id"],
        "device_id": job["device_id"],
        "direction": job["direction"],
        "status": job["status"],
        "percent": job.get("percent", 0),
        "transferred_bytes": job.get("transferred_bytes", 0),
        "total_bytes": job.get("total_bytes", 0),
        "current_file": job.get("current_file", ""),
        "files": job.get("saved_files") or job.get("files") or [],
        "destination": job.get("destination", ""),
        "error": job.get("error"),
    }


@app.post("/api/transfer/cancel/{job_id}")
async def cancel_transfer_job(request: Request, job_id: str):
    _verify_http_auth(request)
    job = transfer_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Transfer job not found.")
    job["cancel_requested"] = True
    job["updated_at"] = time.time()
    device_id = job.get("device_id")
    ws = devices.get(device_id)
    if ws is not None:
        try:
            await ws.send_json({"type": "cancel_transfer", "job_id": job_id})
        except Exception:
            pass
    return {"status": "success", "job_id": job_id, "message": "Cancel requested."}


@app.post("/api/send_to_device/{device_id}")
async def send_files_from_ui_to_device(
    request: Request,
    device_id: str,
    files: List[UploadFile] = File(...),
):
    _verify_http_auth(request)
    if device_id not in devices:
        raise HTTPException(status_code=404, detail=f"Device '{device_id}' is offline.")
    if not files:
        raise HTTPException(status_code=400, detail="No files selected for transfer.")
    cleanup_registered_files()
    pc_ip = _device_server_ip(device_id)
    job_id = uuid.uuid4().hex[:12]
    download_items = []
    temp_paths = []
    tokens = []
    total_bytes = 0

    try:
        for upload in files:
            safe_name = os.path.basename(upload.filename or f"file_{int(time.time())}")
            temp_path = os.path.join(STAGING_DIR, f"{uuid.uuid4().hex}_{safe_name}")
            written = 0
            with open(temp_path, "wb") as buffer:
                while True:
                    chunk = await upload.read(256 * 1024)
                    if not chunk:
                        break
                    await run_in_threadpool(buffer.write, chunk)
                    written += len(chunk)
            total_bytes += written
            temp_paths.append(temp_path)
            token = uuid.uuid4().hex
            tokens.append(token)
            registered_files[token] = {
                "path": temp_path,
                "filename": safe_name,
                "size": written,
                "created_at": time.time(),
                "job_id": job_id,
            }
            download_items.append({
                "url": f"http://{pc_ip}:{PORT}/api/download/{token}?job_id={job_id}",
                "filename": safe_name,
                "size": written,
            })
    except Exception:
        for t in tokens:
            registered_files.pop(t, None)
        for p in temp_paths:
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        raise

    storage_meta = (device_meta.get(device_id) or {}).get("storage") or {}
    free_gb = storage_meta.get("free_gb")
    if isinstance(free_gb, (int, float)):
        free_bytes = free_gb * (1024 ** 3)
        if total_bytes + (50 * 1024 * 1024) > free_bytes:
            for t in tokens:
                registered_files.pop(t, None)
            for p in temp_paths:
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except Exception:
                        pass
            raise HTTPException(
                status_code=507,
                detail=f"Not enough free space on {device_id} ({free_gb} GB free, need {round(total_bytes / (1024 ** 3), 2)} GB).",
            )

    transfer_jobs[job_id] = {
        "job_id": job_id,
        "device_id": device_id,
        "direction": "pc_to_mobile",
        "status": "running",
        "files": [i["filename"] for i in download_items],
        "total_bytes": total_bytes,
        "transferred_bytes": 0,
        "percent": 0,
        "current_file": download_items[0]["filename"] if download_items else "",
        "destination": "/sdcard/JarvisShare",
        "created_at": time.time(),
        "updated_at": time.time(),
        "last_activity": time.time(),
        "error": None,
        "cancel_requested": False,
        "tokens": tokens,
        "temp_paths": temp_paths,
    }

    payload = {"type": "pull_files", "files": download_items}
    if total_bytes > ASYNC_THRESHOLD_BYTES:
        asyncio.create_task(_execute_transfer_job(job_id, payload, notify_proactive=True))
        return {
            "status": "started",
            "background": True,
            "job_id": job_id,
            "total_bytes": total_bytes,
            "files": [i["filename"] for i in download_items],
            "result": f"Large transfer ({round(total_bytes / (1024 ** 2), 1)} MB) started in background.",
        }

    result = await _execute_transfer_job(job_id, payload, notify_proactive=False)
    if result.get("status") != "success":
        raise HTTPException(status_code=500, detail=result.get("error") or "Transfer failed")
    return {"status": "success", "job_id": job_id, "result": result.get("detail"), "files": result.get("files")}


@app.post("/api/transfer")
async def handle_structured_transfer(request: Request, req: TransferRequest):
    _verify_http_auth(request)
    if not devices:
        raise HTTPException(status_code=404, detail="No mobile device connected.")
    if req.device_id and req.device_id not in devices:
        raise HTTPException(status_code=404, detail=f"Device '{req.device_id}' is offline.")
    if not req.file_paths:
        raise HTTPException(status_code=400, detail="No file paths provided.")
    target_device = req.device_id if req.device_id else next(iter(devices.keys()))
    pc_ip = _device_server_ip(target_device)
    cleanup_registered_files()
    job_id = uuid.uuid4().hex[:12]

    if req.direction == "pc_to_mobile":
        missing = [p for p in req.file_paths if not os.path.isfile(p)]
        if missing:
            raise HTTPException(status_code=400, detail=f"Files not found on PC: {missing}")

        download_items = []
        tokens = []
        total_bytes = 0
        for p in req.file_paths:
            abs_p = os.path.abspath(p)
            fsize = os.path.getsize(abs_p)
            total_bytes += fsize
            token = uuid.uuid4().hex
            tokens.append(token)
            name = os.path.basename(abs_p)
            registered_files[token] = {
                "path": abs_p,
                "filename": name,
                "size": fsize,
                "created_at": time.time(),
                "job_id": job_id,
            }
            download_items.append({
                "url": f"http://{pc_ip}:{PORT}/api/download/{token}?job_id={job_id}",
                "filename": name,
                "size": fsize,
            })

        storage_meta = (device_meta.get(target_device) or {}).get("storage") or {}
        free_gb = storage_meta.get("free_gb")
        if isinstance(free_gb, (int, float)):
            if total_bytes + (50 * 1024 * 1024) > free_gb * (1024 ** 3):
                for t in tokens:
                    registered_files.pop(t, None)
                return {
                    "status": "error",
                    "error_code": "insufficient_storage",
                    "error": f"Not enough free space on {target_device} ({free_gb} GB free, need {round(total_bytes / (1024 ** 3), 2)} GB).",
                }

        transfer_jobs[job_id] = {
            "job_id": job_id,
            "device_id": target_device,
            "direction": "pc_to_mobile",
            "status": "running",
            "files": [i["filename"] for i in download_items],
            "total_bytes": total_bytes,
            "transferred_bytes": 0,
            "percent": 0,
            "current_file": download_items[0]["filename"] if download_items else "",
            "destination": "/sdcard/JarvisShare",
            "created_at": time.time(),
            "updated_at": time.time(),
            "last_activity": time.time(),
            "error": None,
            "cancel_requested": False,
            "tokens": tokens,
            "temp_paths": [],
        }

        payload = {"type": "pull_files", "files": download_items}
        if req.background or total_bytes > ASYNC_THRESHOLD_BYTES:
            asyncio.create_task(_execute_transfer_job(job_id, payload, notify_proactive=True))
            return {
                "status": "started",
                "background": True,
                "job_id": job_id,
                "device_id": target_device,
                "destination": "/sdcard/JarvisShare",
                "total_bytes": total_bytes,
                "files": [i["filename"] for i in download_items],
            }

        return await _execute_transfer_job(job_id, payload, notify_proactive=False)

    elif req.direction == "mobile_to_pc":
        stat_resp = await send_device_request(
            target_device,
            {"type": "stat_files", "file_paths": req.file_paths},
            timeout=20.0,
        )
        if stat_resp.get("returncode", 0) != 0 or stat_resp.get("error"):
            return {
                "status": "error",
                "error_code": stat_resp.get("error_code", "stat_failed"),
                "error": _format_mobile_error_detail(stat_resp, "Failed to inspect files on phone"),
            }

        stat_items = stat_resp.get("files") or []
        total_bytes = sum(int(item.get("size") or 0) for item in stat_items)
        resolved_paths = [item.get("resolved") for item in stat_items if item.get("resolved")] or req.file_paths
        display_names = [item.get("filename") for item in stat_items if item.get("filename")] or [
            os.path.basename(p) for p in req.file_paths
        ]

        try:
            pc_free = shutil.disk_usage(PC_SHARE_DIR).free
            if total_bytes > 0 and (total_bytes + 50 * 1024 * 1024) > pc_free:
                return {
                    "status": "error",
                    "error_code": "insufficient_storage",
                    "error": f"Not enough free space on PC ({round(pc_free / (1024 ** 3), 2)} GB free, need {round(total_bytes / (1024 ** 3), 2)} GB).",
                }
        except Exception:
            pass

        transfer_jobs[job_id] = {
            "job_id": job_id,
            "device_id": target_device,
            "direction": "mobile_to_pc",
            "status": "running",
            "files": display_names,
            "total_bytes": total_bytes,
            "transferred_bytes": 0,
            "percent": 0,
            "current_file": display_names[0] if display_names else "",
            "destination": PC_SHARE_DIR,
            "created_at": time.time(),
            "updated_at": time.time(),
            "last_activity": time.time(),
            "error": None,
            "cancel_requested": False,
            "tokens": [],
            "temp_paths": [],
        }

        payload = {
            "type": "push_files",
            "file_paths": resolved_paths,
            "upload_url": f"http://{pc_ip}:{PORT}/api/upload?job_id={job_id}",
        }
        if req.background or total_bytes > ASYNC_THRESHOLD_BYTES:
            asyncio.create_task(_execute_transfer_job(job_id, payload, notify_proactive=True))
            return {
                "status": "started",
                "background": True,
                "job_id": job_id,
                "device_id": target_device,
                "destination": PC_SHARE_DIR,
                "total_bytes": total_bytes,
                "files": display_names,
            }

        return await _execute_transfer_job(job_id, payload, notify_proactive=False)

    raise HTTPException(status_code=400, detail=f"Unsupported direction: {req.direction}")


@app.post("/api/structured_action")
async def execute_structured_action(request: Request, req: StructuredActionRequest):
    _verify_http_auth(request)
    if not devices:
        raise HTTPException(status_code=404, detail="No mobile device connected.")
    if req.device_id and req.device_id not in devices:
        raise HTTPException(status_code=404, detail=f"Device '{req.device_id}' is offline.")
    target_device = req.device_id if req.device_id else next(iter(devices.keys()))
    action = str(req.action or "").strip().lower()
    params = req.params if isinstance(req.params, dict) else {}
    timeout = float(req.timeout or 65.0)

    if not action:
        raise HTTPException(status_code=400, detail="Missing 'action' parameter.")

    label = f"{action}" + (f" ({params.get('query') or params.get('phone_number') or params.get('url') or params.get('path') or ''})" if params else "")
    act_entry = _record_activity({
        "device_id": target_device,
        "command": label[:100],
        "status": "running",
    })
    await broadcast_ui({
        "type": "command_start",
        "id": act_entry["id"],
        "device_id": target_device,
        "command": act_entry["command"],
        "ts": act_entry["ts"],
    })

    resp = await send_device_request(
        target_device,
        {"type": "structured_action", "action": action, "params": params, "timeout": max(10.0, timeout - 3.0)},
        timeout=timeout,
    )

    returncode = resp.get("returncode", 0 if not resp.get("error") else -1)
    act_entry["status"] = "ok" if (returncode == 0 and not resp.get("error")) else "error"
    await broadcast_ui({
        "type": "command_complete",
        "id": act_entry["id"],
        "device_id": target_device,
        "command": act_entry["command"],
        "returncode": returncode,
        "ts": act_entry["ts"],
    })

    if resp.get("error"):
        return {
            "status": "error",
            "error": resp["error"],
            "error_code": resp.get("error_code", "action_error"),
            "returncode": returncode,
        }

    if action == "dismiss_notification" and returncode == 0:
        nid = str(params.get("notification_id") or "")
        if nid:
            _remove_cached_notification(target_device, nid)
            await broadcast_ui({
                "type": "notification_dismissed",
                "device_id": target_device,
                "notification_id": nid,
            })

    return {
        "status": "success" if returncode == 0 else "error",
        "result": resp.get("result", ""),
        "data": resp.get("data"),
        "returncode": returncode,
    }


def _remove_cached_notification(device_id: str, notification_id: str) -> None:
    global recent_notifications
    if device_id in device_notifications:
        device_notifications[device_id] = [
            n for n in device_notifications[device_id]
            if str(n.get("id")) != str(notification_id)
        ]
    recent_notifications = [
        n for n in recent_notifications
        if not (n.get("device_id") == device_id and str(n.get("id")) == str(notification_id))
    ]


@app.post("/api/action/{device_id}")
async def trigger_quick_action(request: Request, device_id: str, req: QuickActionRequest):
    _verify_http_auth(request)
    if device_id not in devices:
        raise HTTPException(status_code=404, detail=f"Device '{device_id}' is offline.")
    pc_ip = _device_server_ip(device_id)
    action = req.action.lower().strip()

    if action in ("ring", "find_phone"):
        resp = await send_device_request(
            device_id,
            {"type": "structured_action", "action": "find_phone", "params": {"message": req.payload or "Jarvis is ringing your phone."}},
            timeout=25.0,
        )
        if resp.get("returncode", 0) != 0 or resp.get("error"):
            raise HTTPException(status_code=500, detail=_format_mobile_error_detail(resp, "Failed to ring phone"))
        return {"status": "success", "result": resp.get("result") or "Phone alerted loudly."}

    elif action == "clipboard_get":
        resp = await send_device_request(
            device_id,
            {"type": "command", "command": "termux-clipboard-get"},
            timeout=15.0,
        )
        if resp.get("returncode", 0) != 0 or resp.get("error"):
            raise HTTPException(status_code=500, detail=_format_mobile_error_detail(resp, "Failed to read phone clipboard"))
        clip_text = resp.get("result", "")
        if clip_text:
            await run_in_threadpool(set_pc_clipboard_text, clip_text)
        return {
            "status": "success",
            "clipboard": clip_text,
            "result": "Phone clipboard copied to PC!" if clip_text else "Phone clipboard is empty.",
        }

    elif action == "clipboard_set":
        text = req.payload
        if not text:
            text = await run_in_threadpool(get_pc_clipboard_text)
        if not text:
            raise HTTPException(status_code=400, detail="PC clipboard is empty.")
        resp = await send_device_request(
            device_id,
            {"type": "clipboard_set", "text": text},
            timeout=15.0,
        )
        if resp.get("returncode", 0) != 0 or resp.get("error"):
            raise HTTPException(status_code=500, detail=_format_mobile_error_detail(resp, "Failed to set phone clipboard"))
        return {"status": "success", "result": resp.get("result") or "Clipboard updated on phone."}

    elif action == "screenshot":
        resp = await send_device_request(
            device_id,
            {"type": "push_files", "file_paths": ["__latest_screenshot__"], "upload_url": f"http://{pc_ip}:{PORT}/api/upload"},
            timeout=45.0,
        )
        if resp.get("returncode", 0) != 0 or resp.get("error"):
            raise HTTPException(status_code=500, detail=_format_mobile_error_detail(resp, "Could not fetch latest screenshot"))
        return {"status": "success", "result": resp.get("result")}

    elif action == "latest_photo":
        resp = await send_device_request(
            device_id,
            {"type": "push_files", "file_paths": ["__latest_photo__"], "upload_url": f"http://{pc_ip}:{PORT}/api/upload"},
            timeout=45.0,
        )
        if resp.get("returncode", 0) != 0 or resp.get("error"):
            raise HTTPException(status_code=500, detail=_format_mobile_error_detail(resp, "Could not fetch latest photo"))
        return {"status": "success", "result": resp.get("result")}

    elif action == "dismiss_notification":
        nid = str(req.payload or "").strip()
        if not nid:
            raise HTTPException(status_code=400, detail="Missing notification ID.")
        resp = await send_device_request(
            device_id,
            {"type": "structured_action", "action": "dismiss_notification", "params": {"notification_id": nid}},
            timeout=15.0,
        )
        if resp.get("returncode", 0) != 0 or resp.get("error"):
            raise HTTPException(status_code=500, detail=_format_mobile_error_detail(resp, "Failed to dismiss notification"))
        _remove_cached_notification(device_id, nid)
        await broadcast_ui({
            "type": "notification_dismissed",
            "device_id": device_id,
            "notification_id": nid,
        })
        return {"status": "success", "result": "Notification dismissed."}

    elif action == "copy_text":
        text = str(req.payload or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Missing text to copy.")
        ok = await run_in_threadpool(set_pc_clipboard_text, text)
        if not ok:
            raise HTTPException(status_code=500, detail="Failed to copy to PC clipboard.")
        return {"status": "success", "result": "Copied to PC clipboard."}

    raise HTTPException(status_code=400, detail=f"Unknown quick action: {action}")


@app.get("/api/qr")
async def get_qr(request: Request, ip: Optional[str] = Query(default=None)):
    _verify_http_auth(request)
    selected_ip = _resolve_target_ip(ip)
    data = build_pairing_command(selected_ip, PORT)
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color=(5, 8, 20), back_color=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


SETUP_SCRIPT_TEMPLATE = r'''import asyncio
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

SERVER_IP = "__SERVER_IP__"
SERVER_PORT = __SERVER_PORT__
AUTH_TOKEN = "__AUTH_TOKEN__"
DISCOVERY_PORT = SERVER_PORT + 1
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif"}
TRANSFER_CANCELS = {}
TRANSFER_LOCK = threading.Lock()


def _log(msg: str):
    print(f"[Jarvis Bridge] {msg}", flush=True)


_log(f"Starting client for http://{SERVER_IP}:{SERVER_PORT}...")

try:
    import websockets
except ImportError:
    _log("Package 'websockets' not found. Installing via pip...")
    install_res = subprocess.run(
        [sys.executable, "-m", "pip", "install", "websockets", "--quiet"]
    )
    if install_res.returncode != 0:
        _log("Failed to install 'websockets'. Run 'pip install websockets' manually and retry.")
        sys.exit(1)
    try:
        import websockets
    except ImportError as exc:
        _log(f"Could not import 'websockets' after install: {exc}")
        sys.exit(1)


def _run_sync(cmd, timeout=4):
    try:
        return subprocess.check_output(
            cmd, timeout=timeout, stderr=subprocess.DEVNULL
        ).decode("utf-8", errors="replace").strip()
    except Exception:
        return ""


def _toast_sync(message: str):
    if not shutil.which("termux-toast"):
        return
    try:
        subprocess.Popen(
            ["termux-toast", str(message)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def _save_bridge_config(ip: str, port: int, token: str):
    cfg_path = os.path.join(os.path.expanduser("~"), ".jarvis_bridge_config.json")
    try:
        with open(cfg_path, "w", encoding="utf-8") as cf:
            json.dump({"server_ip": ip, "server_port": port, "auth_token": token}, cf)
    except Exception:
        pass


def setup_environment():
    if shutil.which("termux-wake-lock"):
        try:
            subprocess.Popen(["termux-wake-lock"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    try:
        os.makedirs("/sdcard/JarvisShare", exist_ok=True)
    except PermissionError:
        _log("Warning: Cannot access /sdcard/JarvisShare. Run 'termux-setup-storage' for file transfers.")
    except Exception:
        pass

    home = os.path.expanduser("~")
    bin_dir = os.path.join(home, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    _save_bridge_config(SERVER_IP, SERVER_PORT, AUTH_TOKEN)

    share_uploader = os.path.join(home, ".jarvis_share_upload.py")
    uploader_code = r"""import http.client
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
import uuid

DEFAULT_SERVER = "http://__SERVER_IP__:__SERVER_PORT__"
DEFAULT_TOKEN = "__AUTH_TOKEN__"

def get_bridge_cfg():
    cfg = os.path.expanduser("~/.jarvis_bridge_config.json")
    try:
        with open(cfg, "r", encoding="utf-8") as f:
            data = json.load(f)
            ip = data.get("server_ip")
            port = data.get("server_port")
            tok = data.get("auth_token") or DEFAULT_TOKEN
            if ip and port:
                return f"http://{ip}:{port}", tok
    except Exception:
        pass
    return DEFAULT_SERVER, DEFAULT_TOKEN

def toast(msg):
    if not shutil.which("termux-toast"):
        return
    try:
        subprocess.Popen(["termux-toast", str(msg)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

def upload_file(filepath):
    if not os.path.isfile(filepath):
        toast("Jarvis: File not found")
        return
    filename = os.path.basename(filepath)
    safe_filename = filename.replace('"', '_').replace('\r', '').replace('\n', '')
    file_size = os.path.getsize(filepath)
    boundary = uuid.uuid4().hex
    toast(f"Sending {filename} to Jarvis PC...")

    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    total_length = len(header) + file_size + len(footer)

    server_url, token = get_bridge_cfg()
    parsed = urllib.parse.urlsplit(f"{server_url}/api/upload")
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=60)
    try:
        conn.putrequest("POST", parsed.path or "/api/upload")
        conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        conn.putheader("Content-Length", str(total_length))
        conn.putheader("X-File-Size", str(file_size))
        conn.putheader("X-Jarvis-Token", token)
        conn.endheaders()
        conn.send(header)
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(262144)
                if not chunk:
                    break
                conn.send(chunk)
        conn.send(footer)
        resp = conn.getresponse()
        resp.read()
        if resp.status == 200:
            toast(f"Sent {filename} to Jarvis PC!")
        else:
            toast(f"Upload failed: HTTP {resp.status}")
    except Exception as e:
        toast(f"Jarvis Upload Error: {e}")
    finally:
        conn.close()

if __name__ == "__main__":
    for arg in sys.argv[1:]:
        upload_file(arg)
"""
    try:
        with open(share_uploader, "w", encoding="utf-8") as f:
            f.write(uploader_code)
        editor_hook = os.path.join(bin_dir, "termux-file-editor")
        with open(editor_hook, "w", encoding="utf-8") as f:
            f.write("#!/data/data/com.termux/files/usr/bin/sh\n")
            f.write(f'exec "{sys.executable}" "{share_uploader}" "$@"\n')
        os.chmod(editor_hook, 0o755)
    except Exception:
        pass


def discover_server_ip() -> str:
    token_hash = hashlib.sha256(AUTH_TOKEN.encode("utf-8")).hexdigest()[:16]
    payload = json.dumps({"magic": "JARVIS_DISCOVER_V1", "token_hash": token_hash}).encode("utf-8")
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(2.5)
        sock.sendto(payload, ("255.255.255.255", DISCOVERY_PORT))
        deadline = time.time() + 2.5
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(2048)
                msg = json.loads(data.decode("utf-8", errors="ignore"))
                if isinstance(msg, dict) and msg.get("magic") == "JARVIS_HERE_V1":
                    return addr[0]
            except socket.timeout:
                break
            except Exception:
                continue
    except Exception:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return ""


def probe_capabilities() -> dict:
    def _has(cmd):
        return bool(shutil.which(cmd))

    storage_ok = False
    try:
        os.makedirs("/sdcard/JarvisShare", exist_ok=True)
        storage_ok = os.access("/sdcard/JarvisShare", os.W_OK)
    except Exception:
        storage_ok = False

    has_api = _has("termux-battery-status") or _has("termux-toast")
    return {
        "termux_api": has_api,
        "storage": storage_ok,
        "contacts": _has("termux-contact-list"),
        "sms": _has("termux-sms-list") and _has("termux-sms-send"),
        "calls": _has("termux-call-log") and _has("termux-telephony-call"),
        "notifications": _has("termux-notification-list"),
        "wallpaper": _has("termux-wallpaper"),
        "open_files": _has("termux-open") or _has("termux-open-url"),
        "camera": _has("termux-camera-photo"),
        "location": _has("termux-location"),
        "clipboard": _has("termux-clipboard-get") and _has("termux-clipboard-set"),
        "audio_record": _has("termux-microphone-record"),
        "dialog": _has("termux-dialog"),
        "wifi_info": _has("termux-wifi-connectioninfo"),
    }


def get_device_name():
    model = _run_sync(["getprop", "ro.product.model"])
    brand = _run_sync(["getprop", "ro.product.brand"])
    market = _run_sync(["getprop", "ro.product.marketname"])

    if market and market.lower() not in ("", "unknown"):
        base = market
    elif model and model.lower() not in ("", "unknown"):
        base = model
        if brand and brand.lower() not in ("", "unknown") and not model.lower().startswith(brand.lower()):
            base = f"{brand} {model}"
    else:
        hn = ""
        try:
            hn = socket.gethostname()
        except Exception:
            pass
        base = hn if (hn and hn.lower() != "localhost") else "android_device"

    base = base.strip().replace(" ", "_") or "android_device"

    try:
        aid = _run_sync(["settings", "get", "secure", "android_id"], timeout=2)
        if aid and len(aid) >= 4 and "Failure" not in aid:
            base = f"{base}_{aid[:4]}"
    except Exception:
        pass

    return base


def get_battery():
    if not shutil.which("termux-battery-status"):
        return None
    try:
        out = subprocess.check_output(["termux-battery-status"], timeout=4, stderr=subprocess.DEVNULL)
        data = json.loads(out.decode("utf-8", errors="replace"))
        level = int(data.get("percentage", -1))
        if level < 0:
            return None
        return {
            "level": level,
            "charging": data.get("status") in ("CHARGING", "FULL"),
            "status": data.get("status"),
            "temperature": data.get("temperature"),
        }
    except Exception:
        return None


def get_storage():
    try:
        target = "/sdcard" if os.path.exists("/sdcard") else os.path.expanduser("~")
        usage = shutil.disk_usage(target)
        free_gb = round(usage.free / (1024 ** 3), 1)
        total_gb = round(usage.total / (1024 ** 3), 1)
        return {"free_gb": free_gb, "total_gb": total_gb}
    except Exception:
        return None


def get_network_info():
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((SERVER_IP, SERVER_PORT))
        ip = s.getsockname()[0]
        return {"ip": ip}
    except Exception:
        return None
    finally:
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


def get_wifi_info():
    if not shutil.which("termux-wifi-connectioninfo"):
        return None
    try:
        out = subprocess.check_output(["termux-wifi-connectioninfo"], timeout=4, stderr=subprocess.DEVNULL)
        data = json.loads(out.decode("utf-8", errors="replace"))
        if isinstance(data, dict):
            return {
                "ssid": data.get("ssid"),
                "ip": data.get("ip"),
                "rssi": data.get("rssi"),
                "link_speed_mbps": data.get("link_speed_mbps"),
            }
    except Exception:
        pass
    return None


async def run_exec_command(args: list, timeout: float = 45.0, stdin_bytes: bytes = None):
    if not args or not shutil.which(args[0]):
        return f"{args[0] if args else 'command'} not found. Install 'pkg install termux-api' and the Termux:API app.", 127
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE if stdin_bytes is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(input=stdin_bytes), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await proc.wait()
            except Exception:
                pass
            return f"Command '{args[0]}' timed out after {int(timeout)}s on phone.", -1
        out_str = stdout.decode("utf-8", errors="replace").strip() if stdout else ""
        err_str = stderr.decode("utf-8", errors="replace").strip() if stderr else ""
        if out_str and err_str:
            combined = f"{out_str}\n{err_str}" if proc.returncode != 0 else out_str
        else:
            combined = out_str if out_str else err_str
        return combined, (proc.returncode if proc.returncode is not None else 0)
    except Exception as e:
        return str(e), -1


async def run_shell_command(cmd: str, timeout: float = 85.0):
    proc = None
    try:
        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            try:
                await proc.wait()
            except Exception:
                pass
            return "Command timed out on mobile device.", -1

        out_str = stdout.decode("utf-8", errors="replace").strip() if stdout else ""
        err_str = stderr.decode("utf-8", errors="replace").strip() if stderr else ""
        if out_str and err_str:
            combined = f"{out_str}\n{err_str}" if proc.returncode != 0 else out_str
        else:
            combined = out_str if out_str else err_str
        return combined, (proc.returncode if proc.returncode is not None else 0)
    except Exception as e:
        return str(e), -1


async def handle_structured_action(action: str, params: dict, timeout: float = 60.0):
    act = str(action or "").strip().lower()
    p = params if isinstance(params, dict) else {}

    if act == "search_contacts":
        query = str(p.get("query") or "").strip().lower()
        limit = max(1, min(int(p.get("limit") or 8), 25))
        out, code = await run_exec_command(["termux-contact-list"], timeout=min(timeout, 25.0))
        if code != 0:
            return out, None, code
        try:
            items = json.loads(out) if out else []
        except Exception as e:
            return f"Failed to parse contacts JSON: {e}", None, 1
        matches = []
        for c in items:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            number = str(c.get("number") or "").strip()
            if not query or query in name.lower() or query in number.lower():
                matches.append({"name": name, "number": number})
        matches = matches[:limit]
        if not matches:
            return f"No contacts found matching '{p.get('query', '')}'.", [], 0
        lines = [f"- {m['name']}: {m['number']}" for m in matches]
        return f"Matching contacts ({len(matches)}):\n" + "\n".join(lines), matches, 0

    if act == "read_sms":
        limit = max(1, min(int(p.get("limit") or 10), 40))
        query = str(p.get("query") or "").strip().lower()
        sender = str(p.get("sender") or "").strip().lower()
        box = str(p.get("box") or "inbox").strip().lower()
        if box not in ("all", "inbox", "sent", "draft", "outbox"):
            box = "inbox"
        fetch_n = min(100, limit * 4) if (query or sender) else limit
        out, code = await run_exec_command(
            ["termux-sms-list", "-l", str(fetch_n), "-t", box],
            timeout=min(timeout, 25.0),
        )
        if code != 0:
            return out, None, code
        try:
            msgs = json.loads(out) if out else []
        except Exception as e:
            return f"Failed to parse SMS JSON: {e}", None, 1
        filtered = []
        for m in reversed(msgs):
            if not isinstance(m, dict):
                continue
            snd = str(m.get("sender") or m.get("number") or "Unknown")
            num = str(m.get("number") or "")
            body = str(m.get("body") or "").strip()
            rcvd = str(m.get("received") or "")
            if sender and sender not in snd.lower() and sender not in num.lower():
                continue
            if query and query not in body.lower() and query not in snd.lower():
                continue
            filtered.append({"sender": snd, "number": num, "received": rcvd, "body": body})
            if len(filtered) >= limit:
                break
        if not filtered:
            return "No matching SMS messages found.", [], 0
        lines = [f"- [{m['received']}] {m['sender']} ({m['number']}): {m['body'][:240]}" for m in filtered]
        return f"SMS Messages ({len(filtered)}):\n" + "\n".join(lines), filtered, 0

    if act == "send_sms":
        phone_number = str(p.get("phone_number") or "").strip()
        message = str(p.get("message") or "").strip()
        if not phone_number or not message:
            return "send_sms requires both 'phone_number' and 'message'.", None, 1
        out, code = await run_exec_command(["termux-sms-send", "-n", phone_number, message], timeout=min(timeout, 25.0))
        if code != 0:
            return out or "Failed to send SMS.", None, code
        return f"SMS sent successfully to {phone_number}.", {"phone_number": phone_number}, 0

    if act == "call_logs":
        limit = max(1, min(int(p.get("limit") or 10), 40))
        call_type = str(p.get("call_type") or "").strip().upper()
        fetch_n = min(100, limit * 3) if call_type else limit
        out, code = await run_exec_command(["termux-call-log", "-l", str(fetch_n)], timeout=min(timeout, 25.0))
        if code != 0:
            return out, None, code
        try:
            logs = json.loads(out) if out else []
        except Exception as e:
            return f"Failed to parse call log JSON: {e}", None, 1
        filtered = []
        for entry in logs:
            if not isinstance(entry, dict):
                continue
            etype = str(entry.get("type") or "").upper()
            if call_type and call_type not in etype:
                continue
            filtered.append({
                "name": str(entry.get("name") or "Unknown"),
                "number": str(entry.get("phone_number") or ""),
                "type": etype,
                "date": str(entry.get("date") or ""),
                "duration": str(entry.get("duration") or ""),
            })
            if len(filtered) >= limit:
                break
        if not filtered:
            return "No matching call logs found.", [], 0
        lines = [f"- [{c['date']}] {c['type']} | {c['name']} ({c['number']}) | {c['duration']}" for c in filtered]
        return f"Call Logs ({len(filtered)}):\n" + "\n".join(lines), filtered, 0

    if act == "make_call":
        phone_number = str(p.get("phone_number") or "").strip()
        if not phone_number:
            return "make_call requires 'phone_number'.", None, 1
        out, code = await run_exec_command(["termux-telephony-call", phone_number], timeout=min(timeout, 20.0))
        if code != 0:
            return out or "Failed to initiate call.", None, code
        return f"Call initiated to {phone_number}.", {"phone_number": phone_number}, 0

    if act == "get_notifications":
        limit = max(1, min(int(p.get("limit") or 20), 50))
        include_ongoing = bool(p.get("include_ongoing", False))
        out, code = await run_exec_command(["termux-notification-list"], timeout=min(timeout, 20.0))
        if code != 0:
            return out, None, code
        try:
            raw_list = json.loads(out) if out else []
        except Exception as e:
            return f"Failed to parse notifications JSON: {e}", None, 1
        items = []
        for n in raw_list:
            if not isinstance(n, dict):
                continue
            if not include_ongoing and (n.get("ongoing") or n.get("isOngoing")):
                continue
            items.append({
                "id": str(n.get("id", "")),
                "package": str(n.get("packageName") or ""),
                "title": str(n.get("title") or "").strip(),
                "content": str(n.get("content") or "").strip(),
                "when": str(n.get("when") or ""),
            })
            if len(items) >= limit:
                break
        if not items:
            return "No active notifications on phone.", [], 0
        lines = [f"- [ID:{n['id']}] ({n['package']}) {n['title']}: {n['content'][:180]}" for n in items]
        return f"Active Notifications ({len(items)}):\n" + "\n".join(lines), items, 0

    if act == "dismiss_notification":
        nid = str(p.get("notification_id") or "").strip()
        if not nid:
            return "dismiss_notification requires 'notification_id'.", None, 1
        out, code = await run_exec_command(["termux-notification-remove", nid], timeout=min(timeout, 15.0))
        if code != 0:
            return out or "Failed to dismiss notification.", None, code
        return f"Dismissed notification ID {nid}.", {"notification_id": nid}, 0

    if act == "set_wallpaper":
        path = str(p.get("path") or "").strip()
        target = str(p.get("target") or "homescreen").strip().lower()
        if not path or not os.path.isfile(path):
            return f"Wallpaper file not found on phone: {path}", None, 1
        if target == "lockscreen":
            out, code = await run_exec_command(["termux-wallpaper", "-l", "-f", path], timeout=min(timeout, 25.0))
        elif target == "both":
            out1, code1 = await run_exec_command(["termux-wallpaper", "-f", path], timeout=min(timeout, 25.0))
            out2, code2 = await run_exec_command(["termux-wallpaper", "-l", "-f", path], timeout=min(timeout, 25.0))
            out = (out1 + "\n" + out2).strip()
            code = 0 if (code1 == 0 and code2 == 0) else (code1 or code2)
        else:
            out, code = await run_exec_command(["termux-wallpaper", "-f", path], timeout=min(timeout, 25.0))
        if code != 0:
            return out or "Failed to set wallpaper.", None, code
        return f"Wallpaper applied ({target}) from {path}.", {"path": path, "target": target}, 0

    if act == "open_on_phone":
        url = str(p.get("url") or "").strip()
        path = str(p.get("path") or "").strip()
        if url:
            if shutil.which("termux-open-url"):
                out, code = await run_exec_command(["termux-open-url", url], timeout=min(timeout, 15.0))
            else:
                out, code = await run_exec_command(["am", "start", "-a", "android.intent.action.VIEW", "-d", url], timeout=min(timeout, 15.0))
            if code != 0:
                return out or "Failed to open URL on phone.", None, code
            return f"Opened URL on phone: {url}", {"url": url}, 0
        if path:
            if not os.path.exists(path):
                return f"File not found on phone: {path}", None, 1
            out, code = await run_exec_command(["termux-open", path], timeout=min(timeout, 15.0))
            if code != 0:
                return out or "Failed to open file on phone.", None, code
            return f"Opened file on phone: {path}", {"path": path}, 0
        return "open_on_phone requires 'url' or 'path'.", None, 1

    if act == "find_phone":
        msg = str(p.get("message") or "Jarvis is ringing your phone. I am right here.").strip()
        if shutil.which("termux-volume"):
            vol_out, vol_code = await run_exec_command(["termux-volume"], timeout=6.0)
            if vol_code == 0 and vol_out:
                try:
                    streams = json.loads(vol_out)
                    for st in streams:
                        sname = st.get("stream")
                        smax = int(st.get("max_volume") or 0)
                        if sname in ("music", "alarm", "ring") and smax > 0:
                            target_v = max(1, int(round(smax * 0.9)))
                            await run_exec_command(["termux-volume", sname, str(target_v)], timeout=5.0)
                except Exception:
                    pass
        if shutil.which("termux-vibrate"):
            await run_exec_command(["termux-vibrate", "-f", "-d", "2000"], timeout=6.0)
        if shutil.which("termux-notification"):
            await run_exec_command(
                ["termux-notification", "--id", "jarvis_find_phone", "--title", "J.A.R.V.I.S Alert", "--content", msg, "--priority", "max", "--sound"],
                timeout=6.0,
            )
        _toast_sync(msg)
        if shutil.which("termux-tts-speak"):
            await run_exec_command(["termux-tts-speak", "-s", "ALARM", msg], timeout=12.0)
        return "Phone alerted with boosted volume, forced vibration, and voice.", {"alerted": True}, 0

    if act == "location":
        provider = str(p.get("provider") or "network").strip().lower()
        if provider not in ("network", "gps", "passive"):
            provider = "network"
        out, code = await run_exec_command(
            ["termux-location", "-p", provider, "-r", "once"],
            timeout=min(timeout, 15.0 if provider == "network" else 35.0),
        )
        if code != 0 or not out:
            out, code = await run_exec_command(["termux-location", "-p", provider, "-r", "last"], timeout=10.0)
        if code != 0 or not out:
            return out or "Could not obtain phone location.", None, code if code != 0 else 1
        try:
            loc = json.loads(out)
            lat = loc.get("latitude")
            lon = loc.get("longitude")
            acc = loc.get("accuracy")
            return f"Phone Location ({provider}): lat={lat}, lon={lon}, accuracy={acc}m | https://maps.google.com/?q={lat},{lon}", loc, 0
        except Exception:
            return out, None, 0

    if act == "device_status":
        bat = await asyncio.to_thread(get_battery)
        sto = await asyncio.to_thread(get_storage)
        wifi = await asyncio.to_thread(get_wifi_info)
        caps = await asyncio.to_thread(probe_capabilities)
        status_obj = {"battery": bat, "storage": sto, "wifi": wifi, "capabilities": caps}
        parts = []
        if bat:
            parts.append(f"Battery: {bat.get('level')}% ({'charging' if bat.get('charging') else 'discharging'}, {bat.get('temperature')}C)")
        if sto:
            parts.append(f"Storage: {sto.get('free_gb')} GB free / {sto.get('total_gb')} GB")
        if wifi and wifi.get("ssid"):
            parts.append(f"WiFi: {wifi.get('ssid')} (IP {wifi.get('ip')}, {wifi.get('link_speed_mbps')} Mbps)")
        return " | ".join(parts) if parts else json.dumps(status_obj), status_obj, 0

    if act == "record_audio":
        duration = max(1, min(int(p.get("duration") or 10), 120))
        fname = os.path.basename(str(p.get("filename") or f"jarvis_rec_{int(time.time())}.m4a").strip())
        if not os.path.splitext(fname)[1]:
            fname += ".m4a"
        os.makedirs("/sdcard/JarvisShare", exist_ok=True)
        out_path = os.path.join("/sdcard/JarvisShare", fname)
        out, code = await run_exec_command(
            ["termux-microphone-record", "-f", out_path, "-l", str(duration)],
            timeout=15.0,
        )
        if code != 0:
            return out or "Failed to start audio recording.", None, code
        await asyncio.sleep(duration + 1.5)
        await run_exec_command(["termux-microphone-record", "-q"], timeout=8.0)
        if os.path.isfile(out_path) and os.path.getsize(out_path) > 0:
            return f"Recorded {duration}s audio at {out_path} ({os.path.getsize(out_path)} bytes).", {"path": out_path, "duration": duration}, 0
        return f"Recording finished but output file not found at {out_path}.", None, 1

    if act == "dialog_prompt":
        widget = str(p.get("widget") or "confirm").strip().lower()
        title = str(p.get("title") or "Jarvis").strip()
        hint = str(p.get("hint") or "").strip()
        if widget not in ("confirm", "text", "radio", "sheet"):
            widget = "confirm"
        cmd = ["termux-dialog", widget, "-t", title]
        if hint and widget in ("confirm", "text"):
            cmd.extend(["-i", hint])
        values = p.get("values")
        if widget in ("radio", "sheet") and isinstance(values, list) and values:
            cmd.extend(["-v", ",".join(str(v) for v in values)])
        out, code = await run_exec_command(cmd, timeout=min(timeout, 60.0))
        if code != 0:
            return out or "Dialog prompt failed.", None, code
        try:
            parsed = json.loads(out)
            return f"Phone dialog response: {parsed.get('text', '')} (code={parsed.get('code')})", parsed, 0
        except Exception:
            return out, None, 0

    if act == "raw_command":
        raw_cmd = str(p.get("command") or "").strip()
        if not raw_cmd:
            return "raw_command requires 'command'.", None, 1
        out, code = await run_shell_command(raw_cmd, timeout=timeout)
        return out, None, code

    return f"Unsupported structured action: {act}", None, 1


def _resolve_unique_mobile_path(directory: str, filename: str) -> str:
    os.makedirs(directory, exist_ok=True)
    safe_name = os.path.basename(filename.strip()) or f"file_{int(time.time())}"
    candidate = os.path.join(directory, safe_name)
    if not os.path.exists(candidate):
        return candidate
    name, ext = os.path.splitext(safe_name)
    counter = 1
    while True:
        candidate = os.path.join(directory, f"{name}_{counter}{ext}")
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _download_single_file(url: str, dest_dir: str, filename: str, cancel_event: threading.Event = None) -> str:
    try:
        dest_path = _resolve_unique_mobile_path(dest_dir, filename)
    except PermissionError as exc:
        raise PermissionError(f"Storage permission denied for {dest_dir}. Run 'termux-setup-storage' in Termux.") from exc

    part_path = os.path.join(dest_dir, f".part_{uuid.uuid4().hex[:8]}_{os.path.basename(dest_path)}")
    max_attempts = 5
    try:
        for attempt in range(max_attempts):
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("Transfer cancelled by user")
            existing_bytes = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            headers = {"X-Jarvis-Token": AUTH_TOKEN}
            if existing_bytes > 0:
                headers["Range"] = f"bytes={existing_bytes}-"
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    status = getattr(resp, "status", 200)
                    mode = "ab" if (status == 206 and existing_bytes > 0) else "wb"
                    with open(part_path, mode) as out:
                        while True:
                            if cancel_event and cancel_event.is_set():
                                raise RuntimeError("Transfer cancelled by user")
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                os.replace(part_path, dest_path)
                return dest_path
            except RuntimeError:
                raise
            except Exception as err:
                if attempt >= max_attempts - 1:
                    raise err
                time.sleep(min(2.0 * (attempt + 1), 6.0))
        raise RuntimeError("Download failed after resume retries.")
    except Exception:
        if os.path.exists(part_path):
            try:
                os.remove(part_path)
            except Exception:
                pass
        raise


def _resolve_special_mobile_path(token_or_path: str) -> str:
    if token_or_path == "__latest_photo__":
        search_dirs = ["/sdcard/DCIM/Camera", "/sdcard/DCIM", "/sdcard/Pictures"]
        label = "camera photo"
    elif token_or_path == "__latest_screenshot__":
        search_dirs = ["/sdcard/Pictures/Screenshots", "/sdcard/DCIM/Screenshots"]
        label = "screenshot"
    else:
        return token_or_path

    candidates = []
    for d in search_dirs:
        if os.path.isdir(d):
            try:
                for entry in os.scandir(d):
                    if entry.is_file() and not entry.name.startswith("."):
                        ext = os.path.splitext(entry.name)[1].lower()
                        if ext in IMAGE_EXTENSIONS:
                            try:
                                candidates.append((entry.stat().st_mtime, entry.path))
                            except Exception:
                                pass
            except Exception:
                pass
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]
    raise FileNotFoundError(f"No recent {label} found on phone (check Termux storage permission via 'termux-setup-storage').")


def _stat_mobile_files(paths: list) -> list:
    results = []
    for p in paths:
        real_path = _resolve_special_mobile_path(p)
        if not os.path.isfile(real_path):
            raise FileNotFoundError(f"File not found on phone: {real_path}")
        results.append({
            "requested": p,
            "resolved": real_path,
            "filename": os.path.basename(real_path),
            "size": os.path.getsize(real_path),
        })
    return results


def _upload_single_file(filepath: str, upload_url: str, cancel_event: threading.Event = None):
    real_path = _resolve_special_mobile_path(filepath)
    if not os.path.isfile(real_path):
        raise FileNotFoundError(f"File not found on phone: {real_path}")
    filename = os.path.basename(real_path)
    safe_filename = filename.replace('"', '_').replace('\r', '').replace('\n', '')
    file_size = os.path.getsize(real_path)
    boundary = uuid.uuid4().hex

    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_filename}"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    total_length = len(header) + file_size + len(footer)

    parsed = urllib.parse.urlsplit(upload_url)
    path_with_query = parsed.path or "/api/upload"
    if parsed.query:
        path_with_query = f"{path_with_query}?{parsed.query}"

    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=45)
    try:
        conn.putrequest("POST", path_with_query)
        conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
        conn.putheader("Content-Length", str(total_length))
        conn.putheader("X-File-Size", str(file_size))
        conn.putheader("X-Jarvis-Token", AUTH_TOKEN)
        conn.endheaders()
        conn.send(header)
        with open(real_path, "rb") as f:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("Transfer cancelled by user")
                chunk = f.read(262144)
                if not chunk:
                    break
                conn.send(chunk)
        conn.send(footer)
        resp = conn.getresponse()
        resp_body = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise RuntimeError(f"Upload failed with HTTP {resp.status}: {resp_body}")
        return json.loads(resp_body), filename
    finally:
        conn.close()


async def telemetry_loop(ws):
    delay = 2.0
    while True:
        await asyncio.sleep(delay)
        delay = 25.0
        b = await asyncio.to_thread(get_battery)
        s = await asyncio.to_thread(get_storage)
        try:
            await ws.send(json.dumps({
                "type": "battery_update",
                "battery": b,
                "storage": s,
            }))
        except Exception:
            return


async def notification_watcher_loop(ws):
    if not shutil.which("termux-notification-list"):
        return
    seen_keys = set()
    initialized = False
    while True:
        try:
            out, code = await run_exec_command(["termux-notification-list"], timeout=10.0)
            if code == 0 and out:
                raw_list = json.loads(out)
                if isinstance(raw_list, list):
                    active_items = []
                    new_items = []
                    current_keys = set()
                    for n in raw_list:
                        if not isinstance(n, dict):
                            continue
                        if n.get("ongoing") or n.get("isOngoing"):
                            continue
                        nid = str(n.get("id", ""))
                        pkg = str(n.get("packageName") or "").strip()
                        title = str(n.get("title") or "").strip()
                        content = str(n.get("content") or "").strip()
                        when = str(n.get("when") or "")
                        if not title and not content:
                            continue
                        sig = hashlib.md5(f"{pkg}|{nid}|{title}|{content}".encode("utf-8", errors="ignore")).hexdigest()
                        current_keys.add(sig)
                        item = {
                            "id": nid,
                            "sig": sig,
                            "package": pkg,
                            "title": title,
                            "content": content,
                            "when": when,
                        }
                        active_items.append(item)
                        if initialized and sig not in seen_keys:
                            new_items.append(item)
                    if not initialized:
                        seen_keys = current_keys
                        initialized = True
                        await ws.send(json.dumps({
                            "type": "notifications_sync",
                            "active": active_items[:30],
                            "new": [],
                        }))
                    else:
                        seen_keys.update(current_keys)
                        if len(seen_keys) > 1000:
                            seen_keys = set(current_keys)
                        if new_items:
                            await ws.send(json.dumps({
                                "type": "notifications_sync",
                                "active": active_items[:30],
                                "new": new_items[:15],
                            }))
        except asyncio.CancelledError:
            return
        except Exception:
            pass
        await asyncio.sleep(8.0)


async def handle_ws_message(ws, data: dict):
    msg_type = data.get("type")
    req_id = data.get("req_id")
    job_id = data.get("job_id")

    try:
        if msg_type == "cancel_transfer":
            if job_id:
                with TRANSFER_LOCK:
                    ev = TRANSFER_CANCELS.get(job_id)
                if ev:
                    ev.set()
            return

        if msg_type == "command":
            cmd = data.get("command", "")
            timeout = float(data.get("timeout") or 85.0)
            result, code = await run_shell_command(cmd, timeout=timeout)
            await ws.send(json.dumps({
                "type": "response",
                "req_id": req_id,
                "result": result,
                "returncode": code,
            }))

        elif msg_type == "structured_action":
            action = data.get("action", "")
            params = data.get("params") or {}
            timeout = float(data.get("timeout") or 60.0)
            result, payload_data, code = await handle_structured_action(action, params, timeout=timeout)
            await ws.send(json.dumps({
                "type": "response",
                "req_id": req_id,
                "result": result,
                "data": payload_data,
                "returncode": code,
            }))

        elif msg_type == "stat_files":
            paths = data.get("file_paths", [])
            try:
                files_info = await asyncio.to_thread(_stat_mobile_files, paths)
                await ws.send(json.dumps({
                    "type": "response",
                    "req_id": req_id,
                    "files": files_info,
                    "returncode": 0,
                }))
            except Exception as e:
                await ws.send(json.dumps({
                    "type": "response",
                    "req_id": req_id,
                    "result": str(e),
                    "returncode": 1,
                }))

        elif msg_type == "pull_files":
            files = data.get("files", [])
            cancel_ev = threading.Event()
            if job_id:
                with TRANSFER_LOCK:
                    TRANSFER_CANCELS[job_id] = cancel_ev
            saved = []
            errors = []
            try:
                for item in files:
                    if cancel_ev.is_set():
                        errors.append("Transfer cancelled by user")
                        break
                    url = item.get("url")
                    name = os.path.basename(item.get("filename") or "file")
                    try:
                        dest = await asyncio.to_thread(_download_single_file, url, "/sdcard/JarvisShare", name, cancel_ev)
                        saved.append(dest)
                    except Exception as e:
                        errors.append(f"{name}: {e}")
            finally:
                if job_id:
                    with TRANSFER_LOCK:
                        TRANSFER_CANCELS.pop(job_id, None)
            if saved and not cancel_ev.is_set():
                _toast_sync(f"Jarvis: Received {len(saved)} file(s)")
            await ws.send(json.dumps({
                "type": "response",
                "req_id": req_id,
                "result": f"Saved {len(saved)} files to /sdcard/JarvisShare" if not errors else "; ".join(errors),
                "saved_files": saved,
                "error_code": "cancelled" if cancel_ev.is_set() else "",
                "returncode": 0 if not errors else 1,
            }))

        elif msg_type == "push_files":
            paths = data.get("file_paths", [])
            upload_url = data.get("upload_url")
            cancel_ev = threading.Event()
            if job_id:
                with TRANSFER_LOCK:
                    TRANSFER_CANCELS[job_id] = cancel_ev
            uploaded = []
            errors = []
            try:
                for p in paths:
                    if cancel_ev.is_set():
                        errors.append("Transfer cancelled by user")
                        break
                    try:
                        _, fname = await asyncio.to_thread(_upload_single_file, p, upload_url, cancel_ev)
                        uploaded.append(fname)
                    except Exception as e:
                        errors.append(str(e))
            finally:
                if job_id:
                    with TRANSFER_LOCK:
                        TRANSFER_CANCELS.pop(job_id, None)
            if uploaded and not cancel_ev.is_set():
                _toast_sync(f"Jarvis: Sent {len(uploaded)} file(s) to PC")
            await ws.send(json.dumps({
                "type": "response",
                "req_id": req_id,
                "result": f"Uploaded {len(uploaded)} files: {', '.join(uploaded)}" if not errors else "; ".join(errors),
                "saved_files": uploaded,
                "error_code": "cancelled" if cancel_ev.is_set() else "",
                "returncode": 0 if not errors else 1,
            }))

        elif msg_type == "clipboard_set":
            text = data.get("text", "")
            out, code = await run_exec_command(["termux-clipboard-set"], timeout=10.0, stdin_bytes=text.encode("utf-8"))
            if code == 0:
                _toast_sync("Clipboard synced from Jarvis PC")
                await ws.send(json.dumps({
                    "type": "response",
                    "req_id": req_id,
                    "result": "Clipboard set on mobile device.",
                    "returncode": 0,
                }))
            else:
                await ws.send(json.dumps({
                    "type": "response",
                    "req_id": req_id,
                    "result": out or "termux-clipboard-set failed",
                    "returncode": code,
                }))
    except Exception as e:
        try:
            await ws.send(json.dumps({
                "type": "response",
                "req_id": req_id,
                "result": str(e),
                "returncode": -1,
            }))
        except Exception:
            pass


async def connect_jarvis():
    q_token = urllib.parse.quote(AUTH_TOKEN, safe="")
    uri = f"ws://{SERVER_IP}:{SERVER_PORT}/ws?token={q_token}"
    device_id = await asyncio.to_thread(get_device_name)
    caps = await asyncio.to_thread(probe_capabilities)
    _log(f"Connecting to ws://{SERVER_IP}:{SERVER_PORT}/ws as {device_id}...")
    async with websockets.connect(
        uri,
        ping_interval=30,
        ping_timeout=60,
        open_timeout=10,
        max_size=None,
    ) as websocket:
        _log(f"Connected as: {device_id} (API={caps.get('termux_api')}, Storage={caps.get('storage')})")
        await websocket.send(json.dumps({
            "type": "handshake",
            "device_id": device_id,
            "server_ip": SERVER_IP,
            "battery": await asyncio.to_thread(get_battery),
            "storage": await asyncio.to_thread(get_storage),
            "network": await asyncio.to_thread(get_network_info),
            "capabilities": caps,
        }))
        t_task = asyncio.create_task(telemetry_loop(websocket))
        n_task = asyncio.create_task(notification_watcher_loop(websocket))
        try:
            while True:
                msg = await websocket.recv()
                data = json.loads(msg)
                if data.get("type") == "system" and data.get("command") == "shutdown_bridge":
                    return False
                asyncio.create_task(handle_ws_message(websocket, data))
        finally:
            t_task.cancel()
            n_task.cancel()
    return True


async def main_loop():
    global SERVER_IP
    await asyncio.to_thread(setup_environment)
    consecutive_failures = 0
    while True:
        try:
            should_reconnect = await connect_jarvis()
            consecutive_failures = 0
            if should_reconnect is False:
                _log("Bridge explicitly shut down by Jarvis PC.")
                break
        except (TimeoutError, asyncio.TimeoutError):
            consecutive_failures += 1
            _log(
                f"Connection timed out to {SERVER_IP}:{SERVER_PORT}. "
                f"Check same Wi-Fi and Windows Firewall port {SERVER_PORT}. Retrying..."
            )
        except ConnectionRefusedError:
            consecutive_failures += 1
            _log(f"Connection refused by {SERVER_IP}:{SERVER_PORT}. Is Jarvis running? Retrying...")
        except OSError as exc:
            consecutive_failures += 1
            _log(f"Network error ({exc}). Check Wi-Fi/LAN reachability to {SERVER_IP}. Retrying...")
        except Exception as exc:
            consecutive_failures += 1
            _log(f"Disconnected ({type(exc).__name__}: {exc}). Retrying...")

        if consecutive_failures >= 2:
            discovered = await asyncio.to_thread(discover_server_ip)
            if discovered and discovered != SERVER_IP:
                _log(f"Auto-discovered Jarvis PC at new LAN IP: {discovered}")
                SERVER_IP = discovered
                _save_bridge_config(SERVER_IP, SERVER_PORT, AUTH_TOKEN)
                consecutive_failures = 0
        await asyncio.sleep(3)


if __name__ == "__main__":
    try:
        asyncio.run(main_loop())
    except KeyboardInterrupt:
        _log("Mobile Bridge stopped by user.")
'''


@app.get("/api/setup", response_class=PlainTextResponse)
async def get_setup_script(request: Request):
    _verify_http_auth(request)
    ip_address = _extract_request_host_ip(request)
    script = (
        SETUP_SCRIPT_TEMPLATE
        .replace("__SERVER_IP__", ip_address)
        .replace("__SERVER_PORT__", str(PORT))
        .replace("__AUTH_TOKEN__", BRIDGE_TOKEN)
    )
    return script


@app.websocket("/ws/ui")
async def ui_websocket(websocket: WebSocket):
    if not _verify_ws_auth(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    await websocket.accept()
    ui_clients.append(websocket)
    try:
        await websocket.send_json({
            "type": "init",
            "devices": serialize_devices(),
            "notifications": recent_notifications[:30],
            "activity": recent_activity[:25],
            "settings": dict(bridge_settings),
        })
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in ui_clients:
            ui_clients.remove(websocket)
    except Exception as e:
        logger.error(f"UI WebSocket Error -> {e}")
        if websocket in ui_clients:
            ui_clients.remove(websocket)


@app.websocket("/ws/events")
async def events_websocket(websocket: WebSocket):
    if not _verify_ws_auth(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    await websocket.accept()
    event_clients.append(websocket)
    try:
        await websocket.send_json({"type": "events_ready", "devices": list(devices.keys())})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in event_clients:
            event_clients.remove(websocket)
    except Exception as e:
        logger.error(f"Events WebSocket Error -> {e}")
        if websocket in event_clients:
            event_clients.remove(websocket)


async def _check_battery_milestones(device_id: str, battery: Optional[dict]) -> None:
    if not isinstance(battery, dict):
        return
    level = battery.get("level")
    charging = bool(battery.get("charging", False))
    if not isinstance(level, int) or level < 0:
        return
    state = device_battery_alerts.setdefault(device_id, {"low_alerted": False, "full_alerted": False})

    if level <= 15 and not charging and not state["low_alerted"]:
        state["low_alerted"] = True
        await broadcast_event({
            "type": "system_alert",
            "source": "Mobile Bridge",
            "device_id": device_id,
            "alert_kind": "battery_low",
            "title": "Phone Battery Low",
            "message": f"{device_id} battery is down to {level}%. Charge par laga do.",
            "raw_id": f"bat_low:{device_id}:{int(time.time() // 1800)}",
        })
    elif level >= 22 or charging:
        state["low_alerted"] = False

    if level >= 100 and charging and not state["full_alerted"]:
        state["full_alerted"] = True
        await broadcast_event({
            "type": "system_alert",
            "source": "Mobile Bridge",
            "device_id": device_id,
            "alert_kind": "battery_full",
            "title": "Phone Fully Charged",
            "message": f"{device_id} 100% full charge ho gaya hai.",
            "raw_id": f"bat_full:{device_id}:{int(time.time() // 1800)}",
        })
    elif level <= 95 or not charging:
        state["full_alerted"] = False


async def _process_phone_notifications(device_id: str, active_list: list, new_list: list) -> None:
    global recent_notifications
    ignore_pkgs = set(bridge_settings.get("ignore_packages") or DEFAULT_IGNORE_PACKAGES)
    now_str = time.strftime("%I:%M %p")

    normalized_active = []
    for raw in active_list:
        if not isinstance(raw, dict):
            continue
        pkg = str(raw.get("package") or "").strip()
        title = str(raw.get("title") or "").strip()
        content = str(raw.get("content") or "").strip()
        otp = extract_otp_code(title, content)
        normalized_active.append({
            "id": str(raw.get("id") or ""),
            "sig": str(raw.get("sig") or ""),
            "device_id": device_id,
            "package": pkg,
            "title": title,
            "content": content,
            "otp": otp,
            "received_at": now_str,
        })

    device_notifications[device_id] = normalized_active

    for raw in new_list:
        if not isinstance(raw, dict):
            continue
        pkg = str(raw.get("package") or "").strip()
        pkg_low = pkg.lower()
        title = str(raw.get("title") or "").strip()
        content = str(raw.get("content") or "").strip()
        otp = extract_otp_code(title, content)
        entry = {
            "id": str(raw.get("id") or ""),
            "sig": str(raw.get("sig") or ""),
            "device_id": device_id,
            "package": pkg,
            "title": title,
            "content": content,
            "otp": otp,
            "received_at": now_str,
        }

        if otp and bridge_settings.get("otp_auto_clipboard", True):
            copied = await run_in_threadpool(set_pc_clipboard_text, otp)
            if copied:
                await broadcast_ui({
                    "type": "otp_detected",
                    "device_id": device_id,
                    "otp": otp,
                    "sender": title or pkg,
                    "auto_copied": True,
                })

        if pkg_low not in ignore_pkgs:
            recent_notifications.insert(0, entry)
            if len(recent_notifications) > 40:
                recent_notifications = recent_notifications[:40]
            await broadcast_ui({"type": "notification_new", "notification": entry})
            await broadcast_event({
                "type": "phone_notification",
                "device_id": device_id,
                "notification": entry,
            })

    if not new_list and normalized_active and not recent_notifications:
        seeded = [n for n in normalized_active if n["package"].lower() not in ignore_pkgs][:20]
        if seeded:
            recent_notifications = seeded
            await broadcast_ui({"type": "notifications_sync", "notifications": recent_notifications[:30]})


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    if not _verify_ws_auth(websocket):
        await websocket.close(code=4401, reason="Unauthorized")
        return
    await websocket.accept()
    device_id = None
    try:
        handshake = await asyncio.wait_for(websocket.receive_json(), timeout=15.0)
        if handshake.get("type") == "handshake" and handshake.get("device_id"):
            device_id = str(handshake.get("device_id")).strip()

            old_ws = devices.get(device_id)
            if old_ws is not None and old_ws is not websocket:
                fail_pending_requests_for_device(device_id, "Device reconnected")
                try:
                    await old_ws.close(code=1000, reason="Replaced by new connection")
                except Exception:
                    pass

            devices[device_id] = websocket
            device_meta[device_id] = {
                "battery": handshake.get("battery"),
                "storage": handshake.get("storage"),
                "network": handshake.get("network"),
                "capabilities": handshake.get("capabilities") or {},
                "server_ip": handshake.get("server_ip"),
                "connected_at": time.time(),
            }
            update_state_file()
            logger.info(f"Mobile Bridge: Device Connected -> {device_id}")
            await broadcast_ui({
                "type": "device_connected",
                "device_id": device_id,
                "battery": handshake.get("battery"),
                "storage": handshake.get("storage"),
                "network": handshake.get("network"),
                "capabilities": handshake.get("capabilities") or {},
            })
            await websocket.send_json({"type": "welcome", "msg": "Connected to Jarvis PC"})
        else:
            logger.warning("Mobile Bridge: Invalid handshake.")
            await websocket.close()
            return

        while True:
            data = await websocket.receive_json()
            msg_type = data.get("type")

            if msg_type == "response":
                req_id = data.get("req_id")
                fut = pending_requests.get(req_id)
                if fut is not None and not fut.done():
                    fut.set_result(data)

            elif msg_type == "battery_update":
                battery = data.get("battery")
                storage = data.get("storage")
                meta = device_meta.setdefault(device_id, {})
                meta["battery"] = battery
                if storage:
                    meta["storage"] = storage
                update_state_file()
                await broadcast_ui({
                    "type": "battery_update",
                    "device_id": device_id,
                    "battery": battery,
                    "storage": storage,
                    "capabilities": meta.get("capabilities") or {},
                })
                await _check_battery_milestones(device_id, battery)

            elif msg_type == "notifications_sync":
                await _process_phone_notifications(
                    device_id,
                    data.get("active") or [],
                    data.get("new") or [],
                )

            elif msg_type == "error":
                logger.error(f"Mobile Bridge: Phone error ({device_id}) -> {data.get('message')}")

    except WebSocketDisconnect:
        if device_id:
            logger.warning(f"Mobile Bridge: Device Disconnected -> {device_id}")
            fail_pending_requests_for_device(device_id, "Device disconnected")
            if devices.get(device_id) is websocket:
                del devices[device_id]
                device_meta.pop(device_id, None)
                device_notifications.pop(device_id, None)
                update_state_file()
                await broadcast_ui({"type": "device_disconnected", "device_id": device_id})
    except Exception as e:
        logger.error(f"Mobile Bridge: WebSocket Error -> {e}")
        if device_id:
            fail_pending_requests_for_device(device_id, f"WebSocket error: {e}")
            if devices.get(device_id) is websocket:
                del devices[device_id]
                device_meta.pop(device_id, None)
                device_notifications.pop(device_id, None)
                update_state_file()
                await broadcast_ui({"type": "device_disconnected", "device_id": device_id})


@app.post("/api/disconnect/{device_id}")
async def disconnect_device(request: Request, device_id: str):
    _verify_http_auth(request)
    if device_id not in devices:
        raise HTTPException(status_code=404, detail="Device not found")

    ws = devices.pop(device_id, None)
    device_meta.pop(device_id, None)
    device_notifications.pop(device_id, None)
    fail_pending_requests_for_device(device_id, "Device manually disconnected")
    update_state_file()
    await broadcast_ui({"type": "device_disconnected", "device_id": device_id})

    if ws is not None:
        try:
            await asyncio.wait_for(
                ws.send_json({"type": "system", "command": "shutdown_bridge"}),
                timeout=2.0,
            )
        except Exception:
            pass
        try:
            await asyncio.wait_for(ws.close(code=1000, reason="Disconnected by user"), timeout=2.0)
        except Exception:
            pass

    logger.info(f"Mobile Bridge: Disconnected device -> {device_id}")
    return {"status": "success", "msg": "Device disconnected"}


@app.post("/api/execute")
async def execute_command(request: Request, req: CommandRequest):
    _verify_http_auth(request)
    if req.target_device not in devices:
        logger.warning(f"Mobile Bridge: Execution failed, '{req.target_device}' is offline.")
        raise HTTPException(status_code=404, detail=f"Device '{req.target_device}' is offline.")

    logger.info(f"Mobile Bridge: Sending command to {req.target_device}: {req.command}")
    act_entry = _record_activity({
        "device_id": req.target_device,
        "command": req.command[:100],
        "status": "running",
    })
    await broadcast_ui({
        "type": "command_start",
        "id": act_entry["id"],
        "device_id": req.target_device,
        "command": act_entry["command"],
        "ts": act_entry["ts"],
    })

    resp = await send_device_request(
        req.target_device,
        {"type": "command", "command": req.command, "timeout": max(10.0, float(req.timeout or 90.0) - 3.0)},
        timeout=req.timeout or 90.0,
    )

    if "error" in resp:
        logger.error(f"Mobile Bridge: Command error on {req.target_device} -> {resp['error']}")
        act_entry["status"] = "error"
        await broadcast_ui({
            "type": "command_complete",
            "id": act_entry["id"],
            "device_id": req.target_device,
            "command": act_entry["command"],
            "returncode": resp.get("returncode", -1),
            "ts": act_entry["ts"],
        })
        return {
            "error": resp["error"],
            "error_code": resp.get("error_code", "command_error"),
            "returncode": resp.get("returncode", -1),
            "status": "error",
        }

    result_text = resp.get("result", "")
    returncode = resp.get("returncode", 0)
    logger.info(f"Mobile Bridge: Response from {req.target_device} (exit={returncode})")
    act_entry["status"] = "ok" if returncode == 0 else "error"

    await broadcast_ui({
        "type": "command_complete",
        "id": act_entry["id"],
        "device_id": req.target_device,
        "command": act_entry["command"],
        "returncode": returncode,
        "ts": act_entry["ts"],
    })

    return {
        "result": result_text,
        "returncode": returncode,
        "status": "success" if returncode == 0 else "error",
    }


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=BIND_HOST,
        port=PORT,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )