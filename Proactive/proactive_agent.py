import os
import time
import json
import re
import hashlib
import threading
import queue
from typing import Dict, Any, List
import openai
from core.logger.logger import logger
from core.ui.terminalUi import terminal_ui
from core.brain.config import (
    PROACTIVE_API_KEY,
    PROACTIVE_MODEL,
    PROACTIVE_ENDPOINT,
)
from core.voice.tts import speak
from Proactive.event_queue import get_batched_events
from Proactive.prompts import PROACTIVE_SCOUT_PROMPT
from Proactive.Email.EmailProactive import listen_for_emails, stop_email_listener
from Proactive.Whatsapp.WhatsappProactive import listen_for_whatsapp, stop_whatsapp_listener
from Proactive.Reminder.ReminderProactive import listen_for_reminders, stop_reminder_listener
from Proactive.Telegram.TelegramProactive import listen_for_telegram, stop_telegram_listener
from Proactive.Mobile.MobileProactive import listen_for_mobile_events, stop_mobile_listener

PROACTIVE_AGENT = PROACTIVE_MODEL
proactive_client = openai.OpenAI(
    api_key=PROACTIVE_API_KEY,
    base_url=PROACTIVE_ENDPOINT,
) if PROACTIVE_API_KEY else None

_stop_proactive = threading.Event()

_processed_events_cache = {}
_processed_cache_lock = threading.Lock()
CACHE_TTL = 300
CACHE_MAX_SIZE = 1000

_speech_queue = queue.Queue()
_speech_worker_started = False
_speech_worker_lock = threading.Lock()
_memory_lock = threading.Lock()
_busy_callback = None

EMAIL_PROMO_KEYWORDS = [
    "50% off",
    "70% off",
    "80% off",
    "sale starts",
    "mega sale",
    "flash sale",
    "limited time offer",
    "flat discount",
    "win a free",
    "lottery winner",
    "click here to claim",
    "advertisement",
]


def _get_event_hash(ev) -> str:
    raw_id = getattr(ev, "raw_id", "") or ""
    if raw_id:
        return hashlib.md5(f"{ev.source}::id::{raw_id}".encode("utf-8")).hexdigest()
    clean_text = re.sub(r"\s+", " ", str(ev.data or "").strip().lower())
    return hashlib.md5(f"{ev.source}_{clean_text}".encode("utf-8")).hexdigest()


def is_event_already_processed(ev) -> bool:
    current_time = time.time()
    event_hash = _get_event_hash(ev)
    with _processed_cache_lock:
        if event_hash in _processed_events_cache:
            if current_time - _processed_events_cache[event_hash] < CACHE_TTL:
                return True
            del _processed_events_cache[event_hash]
    return False


def mark_event_as_processed(ev):
    event_hash = _get_event_hash(ev)
    with _processed_cache_lock:
        _processed_events_cache[event_hash] = time.time()
        if len(_processed_events_cache) > CACHE_MAX_SIZE:
            cutoff = time.time() - CACHE_TTL
            stale = [k for k, v in _processed_events_cache.items() if v < cutoff]
            for k in stale:
                del _processed_events_cache[k]


def stop_proactive_agent():
    global _speech_worker_started
    _stop_proactive.set()
    with _speech_worker_lock:
        _speech_worker_started = False
    stop_email_listener()
    stop_telegram_listener()
    stop_whatsapp_listener()
    stop_reminder_listener()
    stop_mobile_listener()


def is_instant_spam(text: str, source: str = "Gmail", subject: str = "") -> bool:
    if str(source or "").strip().lower() != "gmail":
        return False
    check_blob = f"{subject or ''} {str(text or '')[:300]}".lower()
    for kw in EMAIL_PROMO_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", check_blob):
            return True
    return False


def clean_json_string(raw_text: str) -> str:
    json_match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
    if json_match:
        return json_match.group(1).strip()
    return re.sub(r"^```json\n|```$", "", raw_text, flags=re.MULTILINE).strip()


def _normalize_spoken_text(text: str, default_tag: str = "[calm]") -> str:
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    if not cleaned.startswith("["):
        cleaned = f"{default_tag} {cleaned}"
    return cleaned


def _format_event_for_scout(ev) -> str:
    event_id = getattr(ev, "event_id", "") or "evt"
    event_type = getattr(ev, "event_type", "message") or "message"
    sender = getattr(ev, "sender", "") or ""
    sender_contact = getattr(ev, "sender_contact", "") or ""
    subject = getattr(ev, "subject", "") or ""
    attachments = getattr(ev, "attachments", None) or []
    time_str = ev.timestamp.strftime("%I:%M %p") if getattr(ev, "timestamp", None) else ""

    lines = [
        f"[EVENT_ID: {event_id}] | Source: {ev.source} | Type: {event_type} | Priority: {ev.priority} | Time: {time_str}"
    ]
    if sender or sender_contact:
        contact_part = f" | Contact: {sender_contact}" if sender_contact else ""
        lines.append(f"Sender: {sender or 'Unknown'}{contact_part}")
    if subject:
        lines.append(f"Subject: {subject}")

    body_text = getattr(ev, "body", "") or ev.data or ""
    if len(body_text) > 1800:
        body_text = body_text[:1800] + "...[truncated]"
    lines.append(f"Content: {body_text}")

    if attachments:
        lines.append(f"Attachments: {len(attachments)} file(s) saved")
    return "\n".join(lines)


def _serialize_event_for_inbox(ev) -> Dict[str, Any]:
    return {
        "id": getattr(ev, "event_id", "") or _get_event_hash(ev)[:8],
        "source": ev.source,
        "sender": getattr(ev, "sender", "") or "Unknown",
        "sender_contact": getattr(ev, "sender_contact", "") or "",
        "subject": getattr(ev, "subject", "") or "",
        "body": getattr(ev, "body", "") or ev.data or "",
        "attachments": list(getattr(ev, "attachments", None) or []),
        "raw_data": ev.data or "",
        "received_at": ev.timestamp.strftime("%I:%M %p") if getattr(ev, "timestamp", None) else "",
        "timestamp_epoch": time.time(),
        "revealed": False,
    }


def _build_reminder_fallback_text(reminder_events: List[Any]) -> str:
    parts = []
    for ev in reminder_events:
        title = getattr(ev, "subject", "") or "Upcoming Reminder"
        details = getattr(ev, "body", "") or ""
        time_match = re.search(r"Start Time:\s*(.+)", str(ev.data or ""))
        time_label = time_match.group(1).strip() if time_match else ""
        piece = f"{title}"
        if time_label:
            piece += f" ({time_label})"
        if details and details.lower() != "no additional details.":
            piece += f" - {details[:140]}"
        parts.append(piece)
    joined = "; ".join(parts)
    return f"[focused] Bhai, reminder hai — {joined}."


def _build_teaser_fallback_text(message_events: List[Any]) -> str:
    labels = []
    seen = set()
    for ev in message_events:
        sender = getattr(ev, "sender", "") or "kisi"
        src = ev.source or "message"
        key = f"{sender.lower()}|{src.lower()}"
        if key in seen:
            continue
        seen.add(key)
        labels.append(f"{sender} ({src})")
    if len(labels) == 1:
        return f"[calm] Bhai, {labels[0]} ki taraf se message aaya hai. Aap bolo to bataun kya hai?"
    return f"[calm] Bhai, {', '.join(labels[:3])} ki taraf se messages aaye hain. Aap bolo to bataun kya hai?"


def evaluate_events_batch(batched_data: str, recent_history: str) -> Dict[str, Any]:
    default_ignore = {"decision": "IGNORE", "spoken_text": "", "keep_event_ids": [], "_api_failed": False}
    if not proactive_client:
        return {**default_ignore, "_api_failed": True}

    backoff = 2
    use_json_mode = True

    for attempt in range(3):
        try:
            prompt = PROACTIVE_SCOUT_PROMPT.format(
                history=recent_history,
                batched_data=batched_data,
            )

            kwargs = {
                "model": PROACTIVE_AGENT,
                "messages": [
                    {"role": "system", "content": "You are Jarvis's proactive intelligence. Return strict JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 600,
            }
            if use_json_mode:
                kwargs["response_format"] = {"type": "json_object"}

            completion = proactive_client.chat.completions.create(**kwargs)
            raw_response = (completion.choices[0].message.content or "").strip()
            cleaned_json = clean_json_string(raw_response)
            parsed = json.loads(cleaned_json)
            if isinstance(parsed, dict):
                parsed["_api_failed"] = False
                return parsed
        except Exception as e:
            logger.warning(f"Proactive API error (Attempt {attempt + 1}): {e}")
            err_str = str(e).lower()
            if use_json_mode and ("response_format" in err_str or "json" in err_str):
                use_json_mode = False
            time.sleep(backoff)
            backoff *= 2

    return {**default_ignore, "_api_failed": True}


def _wait_until_jarvis_idle():
    if _busy_callback is None:
        return
    while not _stop_proactive.is_set():
        try:
            if not _busy_callback():
                return
        except Exception:
            return
        time.sleep(0.5)


def _speech_worker():
    while not _stop_proactive.is_set():
        try:
            task = _speech_queue.get(timeout=1.5)
        except queue.Empty:
            continue

        text = str(task.get("text", "") or "").strip()
        on_before_speak = task.get("on_before_speak")
        on_after_speak = task.get("on_after_speak")

        if not text:
            continue

        _wait_until_jarvis_idle()
        if _stop_proactive.is_set():
            break

        if callable(on_before_speak):
            try:
                on_before_speak()
            except Exception as cb_err:
                logger.warning(f"Proactive on_before_speak error: {cb_err}")

        try:
            speak(text)
            time.sleep(0.4)
        except Exception as e:
            logger.error(f"Proactive speech error: {e}")

        if callable(on_after_speak):
            try:
                on_after_speak()
            except Exception as cb_err:
                logger.warning(f"Proactive on_after_speak error: {cb_err}")


def _ensure_speech_worker():
    global _speech_worker_started
    with _speech_worker_lock:
        if not _speech_worker_started:
            t = threading.Thread(target=_speech_worker, daemon=True)
            t.start()
            _speech_worker_started = True


def safe_proactive_speak(text: str, memory_instance=None, on_before_speak=None, on_after_speak=None):
    _ensure_speech_worker()
    _speech_queue.put({
        "text": text,
        "memory_instance": memory_instance,
        "on_before_speak": on_before_speak,
        "on_after_speak": on_after_speak,
    })


def _memory_add_message(memory_instance, role, text, metadata):
    if not memory_instance:
        return
    try:
        with _memory_lock:
            memory_instance.add_message(role, text, metadata=metadata)
    except Exception as e:
        logger.warning(f"Memory add_message failed: {e}")


def _memory_get_history(memory_instance):
    if not memory_instance:
        return "No recent history."
    try:
        with _memory_lock:
            return memory_instance.get_fast_history_context()
    except Exception as e:
        logger.warning(f"Memory get history failed: {e}")
        return "No recent history."


def _handle_reminder_events(reminder_events: List[Any], recent_history: str, memory_instance):
    batched_data = "\n---\n".join([_format_event_for_scout(ev) for ev in reminder_events])
    decision_data = evaluate_events_batch(batched_data, recent_history)
    decision = str(decision_data.get("decision", "")).strip().upper()
    spoken_text = _normalize_spoken_text(decision_data.get("spoken_text", ""), default_tag="[focused]")

    if decision != "ANNOUNCE_FULL" or not spoken_text:
        spoken_text = _build_reminder_fallback_text(reminder_events)

    logger.info(f"Proactive Reminder Announcement queued: {spoken_text}")
    terminal_ui.show_proactive("Reminder", spoken_text)

    def _after_reminder_spoken():
        _memory_add_message(
            memory_instance,
            "PROACTIVE_BACKGROUND",
            spoken_text,
            metadata={
                "is_background_event": False,
                "decision": "ANNOUNCE_FULL",
                "waiting_for_confirmation": False,
            },
        )

    safe_proactive_speak(spoken_text, memory_instance, on_after_speak=_after_reminder_spoken)
    for ev in reminder_events:
        mark_event_as_processed(ev)


def _handle_system_alert_events(system_events: List[Any], memory_instance):
    parts = []
    for ev in system_events:
        body = str(getattr(ev, "body", "") or ev.data or "").strip()
        if body:
            parts.append(body)
    if not parts:
        for ev in system_events:
            mark_event_as_processed(ev)
        return

    joined = " ".join(parts[:2])
    spoken_text = _normalize_spoken_text(f"Bhai, {joined}", default_tag="[calm]")
    logger.info(f"Proactive System Alert queued: {spoken_text}")
    terminal_ui.show_proactive("Alert", spoken_text)

    def _after_system_spoken():
        _memory_add_message(
            memory_instance,
            "PROACTIVE_BACKGROUND",
            spoken_text,
            metadata={
                "is_background_event": False,
                "decision": "SYSTEM_ALERT",
                "waiting_for_confirmation": False,
            },
        )

    safe_proactive_speak(spoken_text, memory_instance, on_after_speak=_after_system_spoken)
    for ev in system_events:
        mark_event_as_processed(ev)


def _handle_message_events(message_events: List[Any], recent_history: str, memory_instance):
    batched_data = "\n---\n".join([_format_event_for_scout(ev) for ev in message_events])
    decision_data = evaluate_events_batch(batched_data, recent_history)
    api_failed = bool(decision_data.get("_api_failed", False))
    decision = str(decision_data.get("decision", "IGNORE")).strip().upper()
    spoken_text = _normalize_spoken_text(decision_data.get("spoken_text", ""), default_tag="[calm]")

    if api_failed:
        direct_msgs = [
            ev for ev in message_events
            if ev.source in ("WhatsApp", "Telegram", "Phone Call", "Phone SMS")
        ]
        if not direct_msgs:
            terminal_ui.show_verbose("Proactive", "Scout API failed — non-direct events deferred", level="warning")
            return
        terminal_ui.show_verbose("Proactive", "Scout API failed — using fallback teaser", level="warning")
        decision = "TEASE_AND_ASK"
        spoken_text = _build_teaser_fallback_text(direct_msgs)
        kept_events = direct_msgs
    elif decision == "IGNORE":
        terminal_ui.show_verbose("Proactive", f"Ignored {len(message_events)} low-priority event(s)")
        for ev in message_events:
            mark_event_as_processed(ev)
        return
    else:
        raw_keep_ids = decision_data.get("keep_event_ids") or []
        if isinstance(raw_keep_ids, list) and raw_keep_ids:
            keep_set = {str(x).strip() for x in raw_keep_ids if x}
            kept_events = [ev for ev in message_events if getattr(ev, "event_id", "") in keep_set]
            if not kept_events:
                kept_events = list(message_events)
        else:
            kept_events = list(message_events)

        if not spoken_text:
            spoken_text = _build_teaser_fallback_text(kept_events)

    serialized_items = [_serialize_event_for_inbox(ev) for ev in kept_events]
    logger.info(f"Proactive Teaser queued ({len(serialized_items)} item(s)): {spoken_text}")
    terminal_ui.show_proactive(f"Inbox ({len(serialized_items)})", spoken_text)

    def _before_teaser_spoken():
        if memory_instance and hasattr(memory_instance, "add_pending_proactive_items"):
            memory_instance.add_pending_proactive_items(
                serialized_items,
                teaser_text=spoken_text,
                confirmation_ttl=180,
                activate_confirmation=True,
            )

    def _after_teaser_spoken():
        if memory_instance and hasattr(memory_instance, "add_pending_proactive_items"):
            memory_instance.add_pending_proactive_items(
                serialized_items,
                teaser_text=spoken_text,
                confirmation_ttl=180,
                activate_confirmation=True,
            )
        _memory_add_message(
            memory_instance,
            "PROACTIVE_BACKGROUND",
            spoken_text,
            metadata={
                "is_background_event": False,
                "decision": "TEASE_AND_ASK",
                "waiting_for_confirmation": True,
                "proactive_item_ids": [item["id"] for item in serialized_items],
            },
        )

    safe_proactive_speak(
        spoken_text,
        memory_instance,
        on_before_speak=_before_teaser_spoken,
        on_after_speak=_after_teaser_spoken,
    )

    for ev in message_events:
        mark_event_as_processed(ev)


def proactive_loop(memory_instance, is_jarvis_busy_callback):
    global _busy_callback
    _busy_callback = is_jarvis_busy_callback
    logger.info("Proactive Scout Agent initialized and listening...")

    while not _stop_proactive.is_set():
        try:
            events = get_batched_events(window_seconds=4)
            if events:
                valid_events = []
                for ev in events:
                    try:
                        ev_type = getattr(ev, "event_type", "message")
                        is_reminder = (
                            ev_type == "reminder"
                            or "reminder" in str(ev.source or "").lower()
                        )
                        is_system_alert = ev_type == "system_alert"
                        if not is_reminder and not is_system_alert:
                            if is_instant_spam(ev.data, source=ev.source, subject=getattr(ev, "subject", "")):
                                terminal_ui.show_verbose("Proactive", f"Filtered promotional event from {ev.source}")
                                mark_event_as_processed(ev)
                                continue
                        if is_event_already_processed(ev):
                            continue
                        valid_events.append(ev)
                    except Exception as ev_err:
                        logger.warning(f"Event filter error: {ev_err}")
                        continue

                if valid_events:
                    recent_history = _memory_get_history(memory_instance)
                    reminder_events = [
                        ev for ev in valid_events
                        if getattr(ev, "event_type", "message") == "reminder"
                        or "reminder" in str(ev.source or "").lower()
                    ]
                    system_alert_events = [
                        ev for ev in valid_events
                        if getattr(ev, "event_type", "message") == "system_alert"
                        and ev not in reminder_events
                    ]
                    message_events = [
                        ev for ev in valid_events
                        if ev not in reminder_events and ev not in system_alert_events
                    ]

                    if reminder_events:
                        _handle_reminder_events(reminder_events, recent_history, memory_instance)

                    if system_alert_events:
                        _handle_system_alert_events(system_alert_events, memory_instance)

                    if message_events:
                        _handle_message_events(message_events, recent_history, memory_instance)
        except Exception as e:
            logger.error(f"Error in Proactive Loop: {e}")

        for _ in range(1):
            if _stop_proactive.is_set():
                break
            time.sleep(0.5)


def _resolve_session_dir():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, "Data", "SessionCookies")


def _first_existing(*paths):
    for p in paths:
        if p and os.path.exists(p):
            return p
    return None


def start_proactive_agent(memory_instance, is_jarvis_busy_callback=None):
    global _busy_callback
    _stop_proactive.clear()
    _busy_callback = is_jarvis_busy_callback
    _ensure_speech_worker()

    brain_thread = threading.Thread(
        target=proactive_loop,
        args=(memory_instance, is_jarvis_busy_callback),
        daemon=True,
    )
    brain_thread.start()

    session_dir = _resolve_session_dir()

    email_token = _first_existing(
        os.path.join(session_dir, "token.enc"),
        os.path.join(session_dir, "token.json"),
    )
    calendar_token = _first_existing(
        os.path.join(session_dir, "calendar_token.enc"),
        os.path.join(session_dir, "calendar_token.json"),
    )
    whatsapp_creds = os.path.join(session_dir, "auth_info_baileys", "creds.json")
    telegram_session = os.path.join(session_dir, "jarvis_telegram_session.session")

    listener_checks = [
        ("Email", listen_for_emails, email_token),
        ("WhatsApp", listen_for_whatsapp, whatsapp_creds),
        ("Telegram", listen_for_telegram, telegram_session),
        ("Calendar Reminder", listen_for_reminders, calendar_token),
    ]

    active_listeners = []
    for name, listener_func, cred_path in listener_checks:
        try:
            if cred_path and os.path.exists(cred_path):
                t = threading.Thread(target=listener_func, daemon=True)
                t.start()
                active_listeners.append(name)
                logger.info(f"Started Proactive Listener: {name}")
            else:
                logger.info(f"Skipping {name} listener (not logged in)")
        except Exception as e:
            logger.error(f"Failed to start listener {name}: {e}")

    try:
        mob_t = threading.Thread(target=listen_for_mobile_events, daemon=True)
        mob_t.start()
        active_listeners.append("Mobile")
        logger.info("Started Proactive Listener: Mobile Bridge")
    except Exception as e:
        logger.error(f"Failed to start listener Mobile Bridge: {e}")

    if active_listeners:
        terminal_ui.set_service_status("proactive", "ready", f"{len(active_listeners)} listener(s)")
    else:
        terminal_ui.set_service_status("proactive", "skipped", "no listeners")

    return brain_thread