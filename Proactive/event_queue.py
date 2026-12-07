import queue
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional


@dataclass
class ProactiveEvent:
    source: str
    data: str
    priority: str = "normal"
    timestamp: datetime = field(default_factory=datetime.now)
    event_type: str = "message"
    sender: str = ""
    sender_contact: str = ""
    subject: str = ""
    body: str = ""
    attachments: List[str] = field(default_factory=list)
    raw_id: str = ""
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])


_proactive_queue = queue.Queue()
_agent_task_queue = queue.Queue()


def push_proactive_event(
    source: str,
    data: str,
    priority: str = "normal",
    event_type: str = "message",
    sender: str = "",
    sender_contact: str = "",
    subject: str = "",
    body: str = "",
    attachments: Optional[List[str]] = None,
    raw_id: str = "",
):
    if not source or not data:
        return
    resolved_type = event_type
    if resolved_type == "message" and "reminder" in source.lower():
        resolved_type = "reminder"
    clean_attachments = [str(a).strip() for a in attachments if a and str(a).strip()] if attachments else []
    event = ProactiveEvent(
        source=source,
        data=data,
        priority=priority,
        event_type=resolved_type,
        sender=str(sender or "").strip(),
        sender_contact=str(sender_contact or "").strip(),
        subject=str(subject or "").strip(),
        body=str(body or "").strip(),
        attachments=clean_attachments,
        raw_id=str(raw_id or "").strip(),
    )
    _proactive_queue.put(event)


def get_proactive_event() -> Optional[ProactiveEvent]:
    try:
        return _proactive_queue.get_nowait()
    except queue.Empty:
        return None


def get_batched_events(window_seconds: int = 4) -> List[ProactiveEvent]:
    try:
        first_event = _proactive_queue.get(timeout=1.0)
    except queue.Empty:
        return []

    events = [first_event]
    if first_event.event_type == "reminder":
        effective_window = 0.25
    elif first_event.priority == "high":
        effective_window = 1.0
    else:
        effective_window = float(window_seconds)

    start_time = time.time()

    while True:
        elapsed = time.time() - start_time
        remaining = effective_window - elapsed

        if remaining <= 0:
            break

        try:
            next_event = _proactive_queue.get(timeout=remaining)
            events.append(next_event)
            if next_event.event_type == "reminder":
                effective_window = min(effective_window, elapsed + 0.25)
        except queue.Empty:
            break

    return events