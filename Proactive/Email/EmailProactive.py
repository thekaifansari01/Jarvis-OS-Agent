import email
import html
import imaplib
import json
import os
import re
import threading
import time
from email.header import decode_header
from email.utils import parseaddr

from tools.Messanger.email_manager import (
    authenticate_gmail,
    close_imap_connection,
    create_imap_connection,
)
from Proactive.event_queue import push_proactive_event
from core.logger.logger import logger

base_path = os.path.dirname(os.path.abspath(__file__))
project_root = base_path
while os.path.basename(project_root) in ["tools", "Messanger", "core", "brain", "Proactive", "Email"]:
    project_root = os.path.dirname(project_root)

session_dir = os.path.join(project_root, "Data", "SessionCookies")
os.makedirs(session_dir, exist_ok=True)
history_file = os.path.join(session_dir, "gmail_history.json")

_stop_event = threading.Event()
_processed_ids = set()
_processed_ids_lock = threading.Lock()
_MAX_PROCESSED_IDS = 5000
_POLL_INTERVAL = 10
_INITIAL_BACKOFF = 10
_MAX_BACKOFF = 300


def stop_email_listener():
    _stop_event.set()


def _interruptible_sleep(seconds):
    for _ in range(int(seconds)):
        if _stop_event.is_set():
            return
        time.sleep(1)


def _load_sync_state():
    try:
        if os.path.exists(history_file):
            with open(history_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "last_uid" in data and "uidvalidity" in data:
                return data
    except Exception:
        return {}
    return {}


def _save_sync_state(email_addr, uidvalidity, last_uid):
    try:
        payload = {
            "email": str(email_addr),
            "uidvalidity": str(uidvalidity),
            "last_uid": int(last_uid),
        }
        with open(history_file, "w", encoding="utf-8") as f:
            json.dump(payload, f)
    except Exception as e:
        logger.warning(f"Failed to save Gmail sync state: {e}")


def _decode_mime_header(value) -> str:
    if not value:
        return ""
    try:
        parts = decode_header(str(value))
        decoded_chunks = []
        for chunk, charset in parts:
            if isinstance(chunk, bytes):
                enc = charset or "utf-8"
                try:
                    decoded_chunks.append(chunk.decode(enc, errors="replace"))
                except LookupError:
                    decoded_chunks.append(chunk.decode("utf-8", errors="replace"))
            else:
                decoded_chunks.append(str(chunk))
        return re.sub(r"[\r\n]+", " ", "".join(decoded_chunks)).strip()
    except Exception:
        return str(value).strip()


def _decode_part_text(part) -> str:
    try:
        payload = part.get_payload(decode=True)
    except Exception:
        payload = None
    if not payload:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _extract_fetch_parts(msg_data):
    raw_bytes = None
    internal_ts_ms = None
    flags_text = ""
    if not msg_data:
        return raw_bytes, internal_ts_ms, flags_text

    for item in msg_data:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0]
            payload = item[1]
            if raw_bytes is None and isinstance(payload, (bytes, bytearray)):
                raw_bytes = bytes(payload)
            if isinstance(meta, bytes):
                flags_text += " " + meta.decode("ascii", errors="ignore")
                if internal_ts_ms is None:
                    tt = imaplib.Internaldate2tuple(meta)
                    if tt is not None:
                        try:
                            internal_ts_ms = int(time.mktime(tt) * 1000)
                        except (OverflowError, ValueError):
                            internal_ts_ms = None
        elif isinstance(item, bytes):
            flags_text += " " + item.decode("ascii", errors="ignore")
            if internal_ts_ms is None:
                tt = imaplib.Internaldate2tuple(item)
                if tt is not None:
                    try:
                        internal_ts_ms = int(time.mktime(tt) * 1000)
                    except (OverflowError, ValueError):
                        internal_ts_ms = None

    return raw_bytes, internal_ts_ms, flags_text


def extract_email_content(service, msg_id, msg):
    if isinstance(msg, (bytes, bytearray)):
        msg_obj = email.message_from_bytes(bytes(msg))
    elif isinstance(msg, email.message.Message):
        msg_obj = msg
    else:
        return "Unknown", "Unknown", "No Subject", "No readable text found in this email.", [], str(msg_id)

    raw_from = msg_obj.get("From", "")
    parsed_name, parsed_addr = parseaddr(str(raw_from))
    sender_name = _decode_mime_header(parsed_name)
    sender_email = (parsed_addr or "").strip()

    if not sender_email:
        fallback_from = _decode_mime_header(raw_from)
        sender_name = fallback_from or "Unknown"
        sender_email = fallback_from or "Unknown"
    elif not sender_name:
        sender_name = sender_email

    subject = _decode_mime_header(msg_obj.get("Subject", "")) or "No Subject"

    plain_text = ""
    html_text = ""
    saved_attachments = []

    media_vault_dir = os.path.join(
        os.path.expanduser("~"), "Documents", "Jarvis", "MediaVault", "Email_Attachments"
    )
    os.makedirs(media_vault_dir, exist_ok=True)

    def save_attachment_bytes(file_data: bytes, filename: str):
        try:
            safe_filename = re.sub(r"[^\w\-_\. ]", "_", filename).strip() or "attachment.bin"
            timestamp_str = str(int(time.time()))
            base_name, ext = os.path.splitext(safe_filename)
            candidate = os.path.join(media_vault_dir, f"{timestamp_str}_{safe_filename}")
            counter = 1
            while os.path.exists(candidate):
                candidate = os.path.join(media_vault_dir, f"{timestamp_str}_{base_name}_{counter}{ext}")
                counter += 1
            with open(candidate, "wb") as f:
                f.write(file_data)
            saved_attachments.append(os.path.abspath(candidate).replace("\\", "/"))
        except Exception as e:
            logger.warning(f"Attachment save error: {e}")

    parts = msg_obj.walk() if msg_obj.is_multipart() else [msg_obj]
    for part in parts:
        if part.is_multipart():
            continue

        raw_filename = part.get_filename()
        filename = _decode_mime_header(raw_filename) if raw_filename else ""
        disposition = str(part.get_content_disposition() or "").lower()
        content_type = str(part.get_content_type() or "").lower()

        if filename or disposition == "attachment":
            try:
                file_data = part.get_payload(decode=True)
            except Exception:
                file_data = None
            if file_data:
                content_id = str(part.get("Content-ID") or "").strip()
                is_inline_image = (
                    content_type.startswith("image/")
                    and (disposition == "inline" or (bool(content_id) and disposition != "attachment"))
                )
                if not (is_inline_image and len(file_data) < 25600):
                    save_attachment_bytes(file_data, filename or "attachment.bin")
        elif content_type == "text/plain":
            chunk = _decode_part_text(part)
            if chunk:
                plain_text += chunk + "\n"
        elif content_type == "text/html":
            chunk = _decode_part_text(part)
            if chunk:
                html_text += chunk + "\n"

    final_body = plain_text.strip()
    if not final_body and html_text:
        clean = re.sub(r"<style.*?>.*?</style>", "", html_text, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r"<script.*?>.*?</script>", "", clean, flags=re.IGNORECASE | re.DOTALL)
        clean = re.sub(r"<[^>]+>", " ", clean)
        clean = html.unescape(clean)
        clean = re.sub(r" {2,}", " ", clean)
        clean = re.sub(r"\n\s*\n", "\n", clean)
        final_body = clean.strip()
    if not final_body:
        final_body = "No readable text found in this email."

    return sender_name, sender_email, subject, final_body, saved_attachments, str(msg_id)


def mark_as_read(service, msg_id):
    try:
        service.uid("STORE", str(msg_id), "+FLAGS.SILENT", r"(\Seen)")
    except Exception as e:
        logger.warning(f"Failed to mark email {msg_id} as read: {e}")


def get_all_unread_emails(service, start_time_ms, max_results=25):
    owns_conn = False
    imap = service
    try:
        if isinstance(service, dict):
            imap = create_imap_connection(service, timeout=30)
            owns_conn = True

        status, _ = imap.select("INBOX", readonly=True)
        if status != "OK":
            return []

        status, data = imap.uid("SEARCH", "UNSEEN")
        if status != "OK" or not data or not data[0]:
            return []

        raw_uids = [u for u in data[0].decode("ascii", errors="ignore").split() if u.isdigit()]
        target_uids = list(reversed(raw_uids))[:max_results]
        emails = []

        for uid in target_uids:
            f_status, msg_data = imap.uid("FETCH", uid, "(INTERNALDATE BODY.PEEK[])")
            if f_status != "OK" or not msg_data:
                continue
            raw_bytes, internal_ts_ms, _ = _extract_fetch_parts(msg_data)
            if not raw_bytes:
                continue
            if internal_ts_ms is not None and internal_ts_ms < start_time_ms:
                continue
            name, email_addr, sub, body, saved_attachments, parsed_id = extract_email_content(
                imap, uid, raw_bytes
            )
            emails.append((name, email_addr, sub, body, saved_attachments, parsed_id))

        return emails
    except Exception as e:
        logger.warning(f"Error fetching unread emails: {e}")
        return []
    finally:
        if owns_conn:
            close_imap_connection(imap)


def _cleanup_processed_ids():
    global _processed_ids
    with _processed_ids_lock:
        if len(_processed_ids) > _MAX_PROCESSED_IDS:
            _processed_ids = set(list(_processed_ids)[-_MAX_PROCESSED_IDS // 2 :])


def _get_inbox_baseline(imap):
    status, _ = imap.select("INBOX", readonly=False)
    if status != "OK":
        raise RuntimeError("Could not select INBOX.")

    uidvalidity = "0"
    resp_type, resp_vals = imap.response("UIDVALIDITY")
    if resp_vals and resp_vals[0]:
        val = resp_vals[0]
        uidvalidity = val.decode("ascii", errors="ignore").strip() if isinstance(val, bytes) else str(val).strip()

    s_status, s_data = imap.uid("SEARCH", "ALL")
    max_uid = 0
    if s_status == "OK" and s_data and s_data[0]:
        uids = [int(u) for u in s_data[0].decode("ascii", errors="ignore").split() if u.isdigit()]
        if uids:
            max_uid = max(uids)

    return uidvalidity, max_uid


def _process_message(imap, uid_str, uidvalidity, start_time_ms):
    dedup_key = f"{uidvalidity}:{uid_str}"
    with _processed_ids_lock:
        if dedup_key in _processed_ids:
            return
        _processed_ids.add(dedup_key)

    try:
        status, msg_data = imap.uid("FETCH", uid_str, "(FLAGS INTERNALDATE BODY.PEEK[])")
        if status != "OK" or not msg_data:
            return
    except Exception as e:
        logger.warning(f"Failed to fetch message {uid_str}: {e}")
        return

    raw_bytes, internal_ts_ms, flags_text = _extract_fetch_parts(msg_data)
    if not raw_bytes:
        return

    if "\\seen" in flags_text.lower():
        return

    if internal_ts_ms is not None and internal_ts_ms < start_time_ms:
        return

    try:
        name, email_addr, sub, body, saved_attachments, _ = extract_email_content(
            imap, uid_str, raw_bytes
        )
    except Exception as e:
        logger.warning(f"Failed to extract email content for {uid_str}: {e}")
        return

    logger.info(f"Email from: {name} ({email_addr}) | Subject: {sub}")
    if saved_attachments:
        logger.info(f"Attachments: {', '.join(saved_attachments)}")

    event_data = f"Email from: {name} ({email_addr})\nSubject: {sub}\nBody: {body}"
    if saved_attachments:
        att_str = ", ".join(saved_attachments)
        event_data += f"\n[Attachments Saved]: {att_str}"

    push_proactive_event(
        "Gmail",
        event_data,
        priority="normal",
        event_type="message",
        sender=name,
        sender_contact=email_addr,
        subject=sub,
        body=body,
        attachments=saved_attachments,
        raw_id=f"{uidvalidity}:{uid_str}",
    )


def _poll_imap(imap, state):
    noop_status, _ = imap.noop()
    if noop_status != "OK":
        raise ConnectionError("IMAP NOOP failed.")

    last_uid = int(state.get("last_uid", 0))
    status, data = imap.uid("SEARCH", "UID", f"{last_uid + 1}:*", "UNSEEN")
    if status != "OK":
        raise ConnectionError("IMAP UID SEARCH failed.")

    if not data or not data[0]:
        return

    raw_uids = [int(u) for u in data[0].decode("ascii", errors="ignore").split() if u.isdigit()]
    new_uids = sorted(u for u in raw_uids if u > last_uid)

    if not new_uids:
        return

    for uid_int in new_uids:
        if _stop_event.is_set():
            return
        try:
            _process_message(imap, str(uid_int), state["uidvalidity"], state["start_time_ms"])
        except Exception as e:
            logger.warning(f"Failed to process message {uid_int}: {e}")
        state["last_uid"] = max(state["last_uid"], uid_int)
        _save_sync_state(state["email"], state["uidvalidity"], state["last_uid"])

    _cleanup_processed_ids()


def listen_for_emails():
    _stop_event.clear()

    creds = authenticate_gmail(interactive=False)
    if not creds:
        logger.warning("Email listener: Gmail authentication failed. Listener not started.")
        return

    saved = _load_sync_state()
    state = {
        "email": creds["email"],
        "uidvalidity": str(saved.get("uidvalidity", "")) if saved.get("email") == creds["email"] else "",
        "last_uid": int(saved.get("last_uid", 0)) if saved.get("email") == creds["email"] else 0,
        "start_time_ms": int(time.time() * 1000),
        "initialized": False,
    }

    logger.info("Jarvis Universal Email Listener connected to Proactive Queue...")

    backoff = _INITIAL_BACKOFF
    imap = None

    try:
        while not _stop_event.is_set():
            try:
                if imap is None:
                    imap = create_imap_connection(creds, timeout=30)
                    uidvalidity, max_uid = _get_inbox_baseline(imap)
                    if not state["initialized"] or state["uidvalidity"] != uidvalidity:
                        if state["initialized"] and state["uidvalidity"] != uidvalidity:
                            logger.warning("Gmail UIDVALIDITY changed. Resetting baseline.")
                            with _processed_ids_lock:
                                _processed_ids.clear()
                        state["uidvalidity"] = uidvalidity
                        state["last_uid"] = max_uid
                        state["initialized"] = True
                        _save_sync_state(state["email"], uidvalidity, max_uid)

                _poll_imap(imap, state)
                backoff = _INITIAL_BACKOFF
            except Exception as e:
                logger.warning(f"Email polling error: {e}")
                close_imap_connection(imap)
                imap = None
                _interruptible_sleep(backoff)
                backoff = min(backoff * 2, _MAX_BACKOFF)
                continue

            _interruptible_sleep(_POLL_INTERVAL)
    finally:
        close_imap_connection(imap)
        logger.info("Email listener stopped.")