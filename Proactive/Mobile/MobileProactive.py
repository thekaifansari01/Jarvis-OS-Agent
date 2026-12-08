import asyncio
import json
import os
import re
import threading
import urllib.parse
from collections import deque

from core.logger.logger import logger
from Proactive.event_queue import push_proactive_event

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOKEN_FILE = os.path.join(PROJECT_ROOT, "Data", "SessionCookies", "mobile_bridge_token.json")
MOBILE_PORT = int(os.getenv("JARVIS_MOBILE_PORT", "8090"))

_stop_event = threading.Event()
_processed_keys = deque(maxlen=5000)
_processed_key_set = set()
_processed_lock = threading.Lock()

_SMS_PKG_HINTS = (
    "messaging",
    "mms",
    ".sms",
    "sms.",
    "vivo.message",
    "miui.mms",
    "coloros.mms",
    "oneplus.mms",
)

_CALL_PKG_HINTS = (
    "dialer",
    "telecom",
    "incallui",
    ".phone",
    "android.phone",
    "truecaller",
)

_KNOWN_APPS = {
    "com.google.android.apps.messaging": "Messages",
    "com.samsung.android.messaging": "Messages",
    "com.android.mms": "Messages",
    "com.google.android.dialer": "Phone",
    "com.android.server.telecom": "Phone",
    "com.android.phone": "Phone",
    "com.phonepe.app": "PhonePe",
    "com.google.android.apps.nbu.paisa.user": "Google Pay",
    "net.one97.paytm": "Paytm",
    "in.org.npci.upiapp": "BHIM",
    "in.swiggy.android": "Swiggy",
    "com.application.zomato": "Zomato",
    "com.flipkart.android": "Flipkart",
    "in.amazon.mShop.android.shopping": "Amazon",
    "com.dreamplug.androidapp": "CRED",
    "com.sbi.lotusintouch": "SBI YONO",
    "com.snapwork.hdfc": "HDFC Bank",
    "com.csam.icici.bank.imobile": "ICICI Bank",
    "com.axis.mobile": "Axis Bank",
}

_MISSED_CALL_RE = re.compile(r"\b(?:missed\s+call|incoming\s+call|voicemail)\b", re.IGNORECASE)


def stop_mobile_listener():
    _stop_event.set()


def _already_processed(dedup_key: str) -> bool:
    with _processed_lock:
        return dedup_key in _processed_key_set


def _mark_processed(dedup_key: str) -> None:
    with _processed_lock:
        if dedup_key in _processed_key_set:
            return
        if len(_processed_keys) == _processed_keys.maxlen:
            old_key = _processed_keys[0]
            _processed_key_set.discard(old_key)
        _processed_keys.append(dedup_key)
        _processed_key_set.add(dedup_key)


def _read_bridge_token() -> str:
    try:
        if os.path.isfile(TOKEN_FILE):
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return str(data.get("token") or "").strip()
    except Exception:
        pass
    return ""


def _friendly_app_name(package_name: str) -> str:
    pkg = str(package_name or "").strip()
    if not pkg:
        return "Phone App"
    low = pkg.lower()
    if low in _KNOWN_APPS:
        return _KNOWN_APPS[low]
    parts = [p for p in pkg.split(".") if p and p.lower() not in ("com", "in", "org", "net", "android", "apps", "app", "mobile", "client", "user")]
    if parts:
        return parts[-1].replace("_", " ").title()
    return pkg


def _classify_notification(package_name: str, title: str, content: str):
    pkg_low = str(package_name or "").lower()
    blob = f"{title or ''} {content or ''}"
    if any(h in pkg_low for h in _CALL_PKG_HINTS) or _MISSED_CALL_RE.search(blob):
        return "Phone Call", "high"
    if any(h in pkg_low for h in _SMS_PKG_HINTS):
        return "Phone SMS", "high"
    return "Phone Notification", "normal"


def _dispatch_bridge_event(payload: dict) -> None:
    if not isinstance(payload, dict):
        return
    ev_type = str(payload.get("type") or "").strip()

    if ev_type == "system_alert":
        device_id = str(payload.get("device_id") or "Phone").strip()
        title = str(payload.get("title") or "Mobile Bridge Alert").strip()
        message = str(payload.get("message") or "").strip()
        alert_kind = str(payload.get("alert_kind") or "system").strip()
        raw_id = str(payload.get("raw_id") or f"mob_sys:{device_id}:{alert_kind}:{message[:60]}").strip()
        if not message or _already_processed(raw_id):
            return
        _mark_processed(raw_id)
        push_proactive_event(
            source="Mobile Bridge",
            data=f"Device: {device_id}\nAlert: {title}\nDetails: {message}",
            priority="high",
            event_type="system_alert",
            sender=device_id,
            subject=title,
            body=message,
            raw_id=raw_id,
        )
        logger.info(f"Mobile Proactive System Alert queued: {title} ({device_id})")
        return

    if ev_type == "phone_notification":
        notif = payload.get("notification")
        if not isinstance(notif, dict):
            return
        device_id = str(payload.get("device_id") or notif.get("device_id") or "Phone").strip()
        pkg = str(notif.get("package") or "").strip()
        title = str(notif.get("title") or "").strip()
        content = str(notif.get("content") or "").strip()
        otp = str(notif.get("otp") or "").strip()
        sig = str(notif.get("sig") or "").strip()
        nid = str(notif.get("id") or "").strip()
        if not title and not content:
            return

        dedup_key = f"mob_notif:{device_id}:{sig or nid or (title + content)[:80]}"
        if _already_processed(dedup_key):
            return
        _mark_processed(dedup_key)

        source, priority = _classify_notification(pkg, title, content)
        if otp:
            priority = "high"

        app_name = _friendly_app_name(pkg)
        sender = title if title else app_name
        if source == "Phone Notification" and title and app_name.lower() not in title.lower():
            display_sender = f"{title} ({app_name})"
        else:
            display_sender = sender

        otp_note = f"\n[Detected OTP: {otp}]" if otp else ""
        event_data = (
            f"Device: {device_id}\n"
            f"Channel: {source}\n"
            f"App: {app_name} ({pkg})\n"
            f"Sender/Title: {display_sender}\n"
            f"Content: {content}{otp_note}"
        )

        push_proactive_event(
            source=source,
            data=event_data,
            priority=priority,
            event_type="message",
            sender=display_sender,
            sender_contact=app_name,
            subject=title if source == "Phone Notification" else "",
            body=f"{content}{otp_note}".strip(),
            raw_id=dedup_key,
        )
        logger.info(f"Mobile Proactive Event queued: [{source}] {display_sender}")


async def _sleep_interruptible(seconds: float) -> None:
    end_time = asyncio.get_running_loop().time() + float(seconds)
    while not _stop_event.is_set():
        remaining = end_time - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        await asyncio.sleep(min(0.5, remaining))


async def _mobile_events_task() -> None:
    try:
        import websockets
    except ImportError:
        logger.warning("Mobile Proactive Listener disabled: 'websockets' package not installed.")
        return

    backoff = 2.0
    while not _stop_event.is_set():
        token = _read_bridge_token()
        q = f"?token={urllib.parse.quote(token, safe='')}" if token else ""
        uri = f"ws://127.0.0.1:{MOBILE_PORT}/ws/events{q}"
        try:
            async with websockets.connect(
                uri,
                ping_interval=25,
                ping_timeout=30,
                open_timeout=8,
                max_size=None,
            ) as ws:
                logger.info("Jarvis Mobile Proactive Listener connected to Mobile Bridge events stream...")
                backoff = 2.0
                while not _stop_event.is_set():
                    try:
                        raw_msg = await asyncio.wait_for(ws.recv(), timeout=1.5)
                    except asyncio.TimeoutError:
                        continue
                    try:
                        payload = json.loads(raw_msg)
                        _dispatch_bridge_event(payload)
                    except Exception as parse_err:
                        logger.warning(f"Mobile Proactive payload error: {parse_err}")
        except Exception as e:
            if not _stop_event.is_set():
                logger.debug(f"Mobile Proactive Listener reconnecting ({e})...")
                await _sleep_interruptible(backoff)
                backoff = min(backoff * 1.5, 15.0)


def listen_for_mobile_events() -> None:
    _stop_event.clear()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_mobile_events_task())
    except Exception as e:
        logger.error(f"Mobile Proactive Listener crashed: {e}")
    finally:
        loop.close()