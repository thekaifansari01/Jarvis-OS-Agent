import os
import re
import sys
import json
import asyncio
import argparse
from collections import deque

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import requests
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from fastapi.concurrency import run_in_threadpool

from core.logger.logger import logger

DEFAULT_RAG_PORT = 8080
DEFAULT_MOBILE_PORT = 8090
DEFAULT_PORTAL_PORT = 8000

LOGS_DIR = os.path.join(PROJECT_ROOT, "Data", "logs")
LOG_SOURCES = {
    "jarvis": ("Jarvis Core", "jarvis.log"),
    "mobile": ("Mobile Bridge", "mobile_bridge.log"),
    "portal": ("Unified Portal", "portal.log"),
    "baileys": ("WhatsApp Baileys", "baileys.log"),
    "panel": ("Agent Panel", "agent_panel.log"),
    "stt": ("STT Popup", "stt_popup.log"),
    "fault": ("Faulthandler", "faulthandler.log"),
}
LEVEL_RANK = {
    "ALL": 0,
    "DEBUG": 10,
    "INFO": 20,
    "WARN": 30,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}
_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:,\d+)?)\s+"
    r"\[(DEBUG|INFO|WARNING|WARN|ERROR|CRITICAL)\]\s+"
    r"(?:\[([^\]]+)\]\s+)?(.*)$"
)
_TS_START_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}")

templates_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
templates = Jinja2Templates(directory=templates_dir)


def _check_backend(url: str) -> bool:
    try:
        r = requests.get(url, timeout=3.0)
        return 200 <= r.status_code < 400
    except Exception:
        return False


MOBILE_TOKEN_FILE = os.path.join(PROJECT_ROOT, "Data", "SessionCookies", "mobile_bridge_token.json")


def _read_mobile_bridge_token() -> str:
    try:
        if os.path.isfile(MOBILE_TOKEN_FILE):
            with open(MOBILE_TOKEN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return str(data.get("token") or "").strip()
    except Exception:
        pass
    return ""


def _fetch_backend_json(url: str, headers: dict = None):
    try:
        r = requests.get(url, headers=headers or {}, timeout=3.0)
        if 200 <= r.status_code < 400:
            return r.json()
    except Exception:
        pass
    return None


def _resolve_log_path(source: str) -> tuple[str, str, str]:
    key = str(source or "jarvis").strip().lower()
    if key not in LOG_SOURCES:
        raise HTTPException(status_code=400, detail=f"Invalid log source: {source}")
    label, filename = LOG_SOURCES[key]
    return key, label, os.path.join(LOGS_DIR, filename)


def _list_log_sources() -> list[dict]:
    items = []
    for key, (label, filename) in LOG_SOURCES.items():
        path = os.path.join(LOGS_DIR, filename)
        exists = os.path.isfile(path)
        size = 0
        if exists:
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
        items.append({
            "id": key,
            "label": label,
            "file": filename,
            "exists": exists,
            "size_bytes": size,
        })
    return items


def _parse_log_line(raw_line: str, prev_level: str) -> tuple[dict, str]:
    m = _LOG_LINE_RE.match(raw_line)
    if m:
        ts_full, raw_lvl, mod, msg = m.groups()
        norm_lvl = "WARNING" if raw_lvl == "WARN" else raw_lvl
        ts_short = ts_full.split(" ", 1)[-1]
        return {
            "ts": ts_short,
            "level": norm_lvl,
            "module": mod or "",
            "message": msg,
            "raw": raw_line,
        }, norm_lvl

    upper = raw_line.upper()
    if _TS_START_RE.match(raw_line):
        if "CRITICAL" in upper:
            lvl = "CRITICAL"
        elif "ERROR" in upper:
            lvl = "ERROR"
        elif "WARN" in upper:
            lvl = "WARNING"
        elif "DEBUG" in upper:
            lvl = "DEBUG"
        else:
            lvl = "INFO"
        return {
            "ts": "",
            "level": lvl,
            "module": "",
            "message": raw_line,
            "raw": raw_line,
        }, lvl

    if "TRACEBACK (MOST RECENT CALL LAST)" in upper or upper.startswith(("ERROR:", "[ERROR]", "CRITICAL:")):
        lvl = "ERROR"
    elif upper.startswith(("WARNING:", "WARN:", "[WARN")):
        lvl = "WARNING"
    else:
        lvl = prev_level or "INFO"

    return {
        "ts": "",
        "level": lvl,
        "module": "",
        "message": raw_line,
        "raw": raw_line,
    }, lvl


def _entry_matches(entry: dict, min_rank: int, q_lower: str) -> bool:
    if min_rank > 0 and LEVEL_RANK.get(entry["level"], 20) < min_rank:
        return False
    if q_lower and q_lower not in entry["raw"].lower():
        return False
    return True


def _read_log_tail(path: str, min_rank: int, q_lower: str, limit: int) -> tuple[list[dict], int, int]:
    if not os.path.isfile(path):
        return [], 0, 0
    try:
        with open(path, "rb") as f:
            raw_bytes = f.read()
            offset = f.tell()
    except OSError:
        return [], 0, 0

    buf = deque(maxlen=limit)
    last_level = "INFO"
    error_count = 0

    for line in raw_bytes.decode("utf-8", errors="replace").splitlines():
        entry, last_level = _parse_log_line(line, last_level)
        if entry["level"] in ("ERROR", "CRITICAL"):
            error_count += 1
        if _entry_matches(entry, min_rank, q_lower):
            buf.append(entry)

    return list(buf), offset, error_count


def _read_chunk_from_offset(path: str, offset: int) -> tuple[bytes, int, bool]:
    if not os.path.isfile(path):
        return b"", 0, False
    try:
        size = os.path.getsize(path)
    except OSError:
        return b"", offset, False

    rotated = False
    if size < offset:
        offset = 0
        rotated = True

    if size <= offset:
        return b"", offset, rotated

    try:
        with open(path, "rb") as f:
            f.seek(offset)
            chunk = f.read()
            new_offset = f.tell()
        return chunk, new_offset, rotated
    except OSError:
        return b"", offset, rotated


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        f"Unified Portal ready on port {app.state.portal_port} "
        f"(RAG: {app.state.rag_port} | Mobile: {app.state.mobile_port})"
    )
    yield


app = FastAPI(title="Jarvis Unified Portal", lifespan=lifespan)
app.state.rag_port = int(os.getenv("JARVIS_RAG_PORT", DEFAULT_RAG_PORT))
app.state.mobile_port = int(os.getenv("JARVIS_MOBILE_PORT", DEFAULT_MOBILE_PORT))
app.state.portal_port = int(os.getenv("JARVIS_PORTAL_PORT", DEFAULT_PORTAL_PORT))


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="home.html",
        context={
            "rag_port": request.app.state.rag_port,
            "mobile_port": request.app.state.mobile_port,
            "portal_port": request.app.state.portal_port,
            "bridge_token": _read_mobile_bridge_token(),
        },
    )


@app.get("/health")
async def health(request: Request):
    rag_port = request.app.state.rag_port
    mobile_port = request.app.state.mobile_port
    bridge_token = _read_mobile_bridge_token()
    mob_headers = {"X-Jarvis-Token": bridge_token} if bridge_token else {}
    rag_ok = await run_in_threadpool(_check_backend, f"http://127.0.0.1:{rag_port}/api/status")
    mobile_data = await run_in_threadpool(_fetch_backend_json, f"http://127.0.0.1:{mobile_port}/api/health", mob_headers)
    mobile_ok = mobile_data is not None
    overall = "online" if (rag_ok and mobile_ok) else "degraded"
    return {
        "status": overall,
        "portal": "online",
        "rag": {"status": "online" if rag_ok else "offline", "port": rag_port},
        "mobile": {
            "status": "online" if mobile_ok else "offline",
            "port": mobile_port,
            "bridge_token": bridge_token,
            "local_ip": mobile_data.get("local_ip") if mobile_data else None,
            "connected_devices": mobile_data.get("connected_devices", []) if mobile_data else [],
            "device_count": mobile_data.get("device_count", 0) if mobile_data else 0,
        },
    }


@app.get("/api/logs")
async def get_logs(
    source: str = Query(default="jarvis"),
    level: str = Query(default="ALL"),
    q: str = Query(default=""),
    lines: int = Query(default=250, ge=10, le=1000),
):
    key, label, path = _resolve_log_path(source)
    lvl_upper = str(level or "ALL").strip().upper()
    min_rank = LEVEL_RANK.get(lvl_upper, 0)
    q_lower = str(q or "").strip().lower()

    entries, offset, error_count = await run_in_threadpool(_read_log_tail, path, min_rank, q_lower, lines)
    sources = await run_in_threadpool(_list_log_sources)

    return {
        "source": key,
        "label": label,
        "file": LOG_SOURCES[key][1],
        "exists": os.path.isfile(path),
        "offset": offset,
        "error_count": error_count,
        "sources": sources,
        "entries": entries,
    }


@app.get("/api/logs/stream")
async def stream_logs(
    request: Request,
    source: str = Query(default="jarvis"),
    level: str = Query(default="ALL"),
    q: str = Query(default=""),
    offset: int = Query(default=-1),
):
    key, _, path = _resolve_log_path(source)
    lvl_upper = str(level or "ALL").strip().upper()
    min_rank = LEVEL_RANK.get(lvl_upper, 0)
    q_lower = str(q or "").strip().lower()

    async def event_generator():
        cur_offset = offset
        if cur_offset < 0:
            try:
                cur_offset = os.path.getsize(path) if os.path.isfile(path) else 0
            except OSError:
                cur_offset = 0

        pending = b""
        last_level = "INFO"
        idle_ticks = 0
        yield f"event: ready\ndata: {json.dumps({'source': key, 'offset': cur_offset})}\n\n"

        while True:
            if await request.is_disconnected():
                break
            await asyncio.sleep(0.4)
            if await request.is_disconnected():
                break

            chunk, new_offset, rotated = await run_in_threadpool(_read_chunk_from_offset, path, cur_offset)
            cur_offset = new_offset

            if rotated:
                pending = b""
                yield f"event: rotated\ndata: {json.dumps({'source': key})}\n\n"

            if chunk:
                idle_ticks = 0
                data = pending + chunk
                parts = data.split(b"\n")
                pending = parts.pop()
                for b_line in parts:
                    raw_ln = b_line.rstrip(b"\r").decode("utf-8", errors="replace")
                    entry, last_level = _parse_log_line(raw_ln, last_level)
                    if _entry_matches(entry, min_rank, q_lower):
                        yield f"data: {json.dumps(entry, ensure_ascii=False)}\n\n"
            else:
                idle_ticks += 1
                if idle_ticks >= 35:
                    idle_ticks = 0
                    yield "event: ping\ndata: {}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _parse_args():
    p = argparse.ArgumentParser(description="Jarvis Unified Portal")
    p.add_argument("--rag-port", type=int, default=int(os.getenv("JARVIS_RAG_PORT", DEFAULT_RAG_PORT)))
    p.add_argument("--mobile-port", type=int, default=int(os.getenv("JARVIS_MOBILE_PORT", DEFAULT_MOBILE_PORT)))
    p.add_argument("--portal-port", type=int, default=int(os.getenv("JARVIS_PORTAL_PORT", DEFAULT_PORTAL_PORT)))
    return p.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    app.state.rag_port = args.rag_port
    app.state.mobile_port = args.mobile_port
    app.state.portal_port = args.portal_port

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=args.portal_port,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )