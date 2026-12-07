import os
import json
import time
import datetime
import threading
from core.logger.logger import logger
from Proactive.event_queue import push_proactive_event
from tools.Calendar.CalendarTool import authenticate_calendar

base_path = os.path.dirname(os.path.abspath(__file__))
project_root = base_path
while os.path.basename(project_root) in ["tools", "Messanger", "core", "brain", "Proactive", "Reminder"]:
    project_root = os.path.dirname(project_root)

session_dir = os.path.join(project_root, "Data", "SessionCookies")
os.makedirs(session_dir, exist_ok=True)
ANNOUNCED_FILE = os.path.join(session_dir, "announced_reminders.json")
ANNOUNCED_TTL_SECONDS = 86400

_stop_event = threading.Event()


def stop_reminder_listener():
    _stop_event.set()


def _interruptible_sleep(seconds):
    for _ in range(int(seconds)):
        if _stop_event.is_set():
            return
        time.sleep(1)


def _load_announced_events() -> dict:
    try:
        if os.path.exists(ANNOUNCED_FILE):
            with open(ANNOUNCED_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cutoff = time.time() - ANNOUNCED_TTL_SECONDS
                return {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float)) and v >= cutoff}
    except Exception as e:
        logger.warning(f"Failed to load announced reminders state: {e}")
    return {}


def _save_announced_events(announced: dict):
    try:
        cutoff = time.time() - ANNOUNCED_TTL_SECONDS
        pruned = {str(k): float(v) for k, v in announced.items() if v >= cutoff}
        tmp_path = f"{ANNOUNCED_FILE}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(pruned, f)
        os.replace(tmp_path, ANNOUNCED_FILE)
    except Exception as e:
        logger.warning(f"Failed to save announced reminders state: {e}")


def _parse_event_start(start_dict: dict, now_local: datetime.datetime):
    date_time_str = start_dict.get("dateTime")
    date_only_str = start_dict.get("date")

    if date_time_str:
        try:
            iso_val = str(date_time_str).strip()
            if iso_val.endswith("Z"):
                iso_val = iso_val[:-1] + "+00:00"
            dt_obj = datetime.datetime.fromisoformat(iso_val)
            if dt_obj.tzinfo is None:
                dt_obj = dt_obj.replace(tzinfo=now_local.tzinfo)
            dt_local = dt_obj.astimezone(now_local.tzinfo)
            if dt_local < now_local - datetime.timedelta(minutes=5):
                return None, None
            time_part = dt_local.strftime("%I:%M %p").lstrip("0")
            date_part = dt_local.strftime("%d %b")
            mins_left = int(round((dt_local - now_local).total_seconds() / 60.0))
            if mins_left <= 0:
                readable = f"{time_part} (starting now)"
            elif mins_left == 1:
                readable = f"{time_part} (in 1 minute)"
            else:
                readable = f"{time_part}, {date_part} (in {mins_left} minutes)"
            return date_time_str, readable
        except Exception:
            return date_time_str, str(date_time_str)

    if date_only_str:
        today_str = now_local.strftime("%Y-%m-%d")
        if str(date_only_str).strip() != today_str:
            return None, None
        return date_only_str, "All-day today"

    return None, None


def listen_for_reminders():
    _stop_event.clear()
    logger.info("Jarvis Universal Reminder Listener connected to Proactive Queue...")

    announced_events = _load_announced_events()
    ALERT_WINDOW_MINUTES = 15
    error_backoff = 60
    service = None

    while not _stop_event.is_set():
        try:
            if service is None:
                service, auth_status = authenticate_calendar(interactive=False)
                if not service:
                    logger.warning(f"Reminder Listener Error: {auth_status}")
                    _interruptible_sleep(error_backoff)
                    error_backoff = min(error_backoff * 2, 600)
                    continue
                error_backoff = 60

            now_utc = datetime.datetime.now(datetime.timezone.utc)
            now_local = now_utc.astimezone()
            time_min = now_utc.isoformat()
            time_max = (now_utc + datetime.timedelta(minutes=ALERT_WINDOW_MINUTES)).isoformat()

            events_result = service.events().list(
                calendarId="primary",
                timeMin=time_min,
                timeMax=time_max,
                maxResults=10,
                singleEvents=True,
                orderBy="startTime",
            ).execute()

            events = events_result.get("items", [])
            state_dirty = False

            for event in events:
                event_id = event.get("id")
                start_dict = event.get("start") or {}
                if not event_id or not isinstance(start_dict, dict):
                    continue

                raw_start, readable_time = _parse_event_start(start_dict, now_local)
                if not raw_start or not readable_time:
                    continue

                event_key = f"{event_id}::{raw_start}"
                if event_key in announced_events:
                    continue

                summary = (event.get("summary") or "Untitled Reminder").strip()
                description = (event.get("description") or "No additional details.").strip()

                logger.info(f"Upcoming Reminder: {summary} at {readable_time}")
                event_data = (
                    f"Upcoming Reminder/Event: {summary}\n"
                    f"Start Time: {readable_time}\n"
                    f"Details: {description}"
                )
                push_proactive_event(
                    "Calendar Reminder",
                    event_data,
                    priority="high",
                    event_type="reminder",
                    sender="Google Calendar",
                    subject=summary,
                    body=description,
                    raw_id=event_key,
                )
                announced_events[event_key] = time.time()
                state_dirty = True

            if state_dirty or len(announced_events) > 500:
                _save_announced_events(announced_events)
                announced_events = _load_announced_events()

        except Exception as e:
            logger.error(f"Unexpected error in Reminder Proactive Listener: {e}")
            service = None
            _interruptible_sleep(error_backoff)
            error_backoff = min(error_backoff * 2, 600)
            continue

        _interruptible_sleep(60)


if __name__ == "__main__":
    listen_for_reminders()