import time
import hashlib
import threading
import requests
from collections import deque
from core.logger.logger import logger
from Proactive.event_queue import push_proactive_event

_stop_event = threading.Event()
_recent_alerts = deque(maxlen=2000)
_recent_alerts_set = set()
_recent_lock = threading.Lock()


def stop_whatsapp_listener():
    _stop_event.set()


def _interruptible_sleep(seconds):
    end_time = time.time() + float(seconds)
    while not _stop_event.is_set() and time.time() < end_time:
        time.sleep(min(0.5, max(0.05, end_time - time.time())))


def _make_dedup_key(alert):
    if isinstance(alert, dict):
        msg_id = str(alert.get("id") or "").strip()
        if msg_id:
            return f"id:{msg_id}"
        raw = f"{alert.get('phone', '')}|{alert.get('timestamp', '')}|{alert.get('text', '')}|{alert.get('media_path', '')}"
        return f"obj:{hashlib.md5(raw.encode('utf-8')).hexdigest()}"
    text = str(alert or "").strip().lower()
    return f"str:{hashlib.md5(text.encode('utf-8')).hexdigest()}"


def _already_seen(dedup_key):
    with _recent_lock:
        return dedup_key in _recent_alerts_set


def _mark_seen(dedup_key):
    with _recent_lock:
        if dedup_key in _recent_alerts_set:
            return
        if len(_recent_alerts) == _recent_alerts.maxlen:
            old = _recent_alerts[0]
            _recent_alerts_set.discard(old)
        _recent_alerts.append(dedup_key)
        _recent_alerts_set.add(dedup_key)


def _parse_alert(alert):
    if isinstance(alert, dict):
        msg_id = str(alert.get("id") or "").strip()
        sender_name = str(alert.get("sender_name") or "").strip() or "Unknown"
        phone = str(alert.get("phone") or "").strip()
        text = str(alert.get("text") or "").strip()
        media_path = str(alert.get("media_path") or "").strip()
        attachments = [media_path] if media_path else []
        if not text and not attachments:
            return None
        contact_label = f"{sender_name} ({phone})" if phone and phone not in sender_name else sender_name
        event_data = f"Sender: {contact_label}\nMessage: {text}"
        if media_path:
            event_data += f"\n[Media Attachment Saved]: {media_path}"
        return {
            "event_data": event_data,
            "sender": sender_name,
            "sender_contact": phone,
            "body": text,
            "attachments": attachments,
            "raw_id": msg_id,
        }

    raw_str = str(alert or "").strip()
    if not raw_str:
        return None
    if ":" in raw_str:
        sender_part, body_part = raw_str.split(":", 1)
        sender_name = sender_part.strip() or "Unknown"
        body_text = body_part.strip()
    else:
        sender_name = "Unknown"
        body_text = raw_str
    return {
        "event_data": raw_str,
        "sender": sender_name,
        "sender_contact": "",
        "body": body_text,
        "attachments": [],
        "raw_id": "",
    }


def listen_for_whatsapp():
    _stop_event.clear()
    logger.info("Jarvis Universal WhatsApp Listener connected to Proactive Queue...")

    local_baileys_url = "http://localhost:3000/get-alerts"
    node_offline_logged = False
    first_poll = True

    while not _stop_event.is_set():
        try:
            response = requests.get(local_baileys_url, timeout=5)

            if response.status_code == 200:
                node_offline_logged = False
                data = response.json()
                alerts = data.get("alerts", []) if isinstance(data, dict) else []
                if not isinstance(alerts, list):
                    alerts = []

                if first_poll:
                    if alerts:
                        logger.info(f"Cleared {len(alerts)} old alerts from Baileys server.")
                    first_poll = False
                    _interruptible_sleep(2)
                    continue

                for alert in alerts:
                    dedup_key = _make_dedup_key(alert)
                    if _already_seen(dedup_key):
                        continue
                    parsed = _parse_alert(alert)
                    if not parsed:
                        continue
                    _mark_seen(dedup_key)
                    logger.info(f"New WhatsApp Alert from {parsed['sender']}")
                    push_proactive_event(
                        "WhatsApp",
                        parsed["event_data"],
                        priority="high",
                        event_type="message",
                        sender=parsed["sender"],
                        sender_contact=parsed["sender_contact"],
                        body=parsed["body"],
                        attachments=parsed["attachments"],
                        raw_id=parsed["raw_id"],
                    )

        except requests.exceptions.ConnectionError:
            if not node_offline_logged:
                logger.warning("Node.js Baileys server is offline. WhatsApp Proactive listener is waiting...")
                node_offline_logged = True
            _interruptible_sleep(5)
            continue

        except requests.exceptions.Timeout:
            pass

        except Exception as e:
            logger.error(f"Unexpected error in WhatsApp Proactive Listener: {e}")

        _interruptible_sleep(2)