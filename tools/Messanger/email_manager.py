import email.utils
import getpass
import imaplib
import mimetypes
import os
import re
import smtplib
import ssl
import sys
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from dotenv import load_dotenv

from core.logger.logger import logger
from core.security import load_decrypted_token, save_encrypted_token

try:
    from core.voice.tts import speak
except ImportError:
    def speak(text):
        logger.warning(f"TTS not available, speaking via log: {text}")

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent.parent
COOKIES_DIR = BASE_DIR / "Data" / "SessionCookies"
COOKIES_DIR.mkdir(parents=True, exist_ok=True)
TOKEN_PATH = COOKIES_DIR / "token.enc"

DEFAULT_IMAP_HOST = "imap.gmail.com"
DEFAULT_IMAP_PORT = 993
DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 465


def _prompt_secret(prompt_text: str) -> str:
    try:
        if sys.stdin and sys.stdin.isatty():
            value = getpass.getpass(prompt_text).strip()
            if value:
                return value
    except Exception:
        pass
    try:
        return input(prompt_text).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def _normalize_creds(token_info):
    if not isinstance(token_info, dict):
        return None
    if token_info.get("auth_type") != "imap_smtp":
        return None
    email_addr = str(token_info.get("email", "")).strip()
    app_password = re.sub(r"\s+", "", str(token_info.get("app_password", "")))
    if not email_addr or not app_password:
        return None
    try:
        imap_port = int(token_info.get("imap_port", DEFAULT_IMAP_PORT))
    except (ValueError, TypeError):
        imap_port = DEFAULT_IMAP_PORT
    try:
        smtp_port = int(token_info.get("smtp_port", DEFAULT_SMTP_PORT))
    except (ValueError, TypeError):
        smtp_port = DEFAULT_SMTP_PORT
    return {
        "auth_type": "imap_smtp",
        "email": email_addr,
        "app_password": app_password,
        "imap_host": str(token_info.get("imap_host", DEFAULT_IMAP_HOST)).strip() or DEFAULT_IMAP_HOST,
        "imap_port": imap_port,
        "smtp_host": str(token_info.get("smtp_host", DEFAULT_SMTP_HOST)).strip() or DEFAULT_SMTP_HOST,
        "smtp_port": smtp_port,
    }


def _quote_mailbox(mailbox_name: str) -> str:
    cleaned = str(mailbox_name).strip()
    if len(cleaned) >= 2 and cleaned.startswith('"') and cleaned.endswith('"'):
        return cleaned
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def create_imap_connection(creds: dict, timeout: int = 30):
    context = ssl.create_default_context()
    imap = imaplib.IMAP4_SSL(
        creds["imap_host"],
        creds["imap_port"],
        ssl_context=context,
        timeout=timeout,
    )
    try:
        imap.login(creds["email"], creds["app_password"])
        return imap
    except Exception:
        close_imap_connection(imap)
        raise


def close_imap_connection(imap) -> None:
    if imap is None:
        return
    try:
        imap.logout()
    except Exception:
        try:
            imap.shutdown()
        except Exception:
            pass


def _detect_special_folder(imap, target_flag: str, fallback: str = None):
    try:
        status, mailboxes = imap.list()
        if status == "OK" and mailboxes:
            target_lower = target_flag.lower()
            for item in mailboxes:
                if not isinstance(item, bytes):
                    continue
                match = re.match(rb'^\(([^)]*)\)\s+(?:"[^"]*"|NIL|\S+)\s+(.+)$', item.strip())
                if not match:
                    continue
                flags_raw = match.group(1).decode("utf-8", errors="ignore").lower().split()
                if target_lower in flags_raw:
                    name_raw = match.group(2).decode("utf-8", errors="ignore").strip()
                    if len(name_raw) >= 2 and name_raw.startswith('"') and name_raw.endswith('"'):
                        name_raw = name_raw[1:-1]
                    return name_raw
    except Exception:
        pass
    return fallback


def _select_search_mailbox(imap, readonly: bool = True) -> bool:
    all_mail = _detect_special_folder(imap, r"\All", "[Gmail]/All Mail")
    candidates = []
    if all_mail:
        candidates.append(all_mail)
    if "INBOX" not in candidates:
        candidates.append("INBOX")
    for folder in candidates:
        try:
            status, _ = imap.select(_quote_mailbox(folder), readonly=readonly)
            if status == "OK":
                return True
        except Exception:
            continue
    return False


def _imap_search_gm_raw(imap, raw_query: str) -> list:
    query_str = str(raw_query or "").strip()
    if not query_str:
        status, data = imap.uid("SEARCH", "ALL")
    elif query_str.isascii():
        escaped = query_str.replace("\\", "\\\\").replace('"', '\\"')
        status, data = imap.uid("SEARCH", "X-GM-RAW", f'"{escaped}"')
    else:
        imap.literal = query_str.encode("utf-8")
        try:
            status, data = imap.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
        finally:
            imap.literal = None
    if status != "OK" or not data or not data[0]:
        return []
    raw_ids = data[0].decode("ascii", errors="ignore").split()
    return [uid for uid in raw_ids if uid.isdigit()]


def _parse_fetch_payload(msg_data):
    raw_bytes = None
    internal_ts = None
    if not msg_data:
        return raw_bytes, internal_ts
    for item in msg_data:
        if isinstance(item, tuple) and len(item) >= 2:
            meta = item[0]
            payload = item[1]
            if raw_bytes is None and isinstance(payload, (bytes, bytearray)):
                raw_bytes = bytes(payload)
            if internal_ts is None and isinstance(meta, bytes):
                tt = imaplib.Internaldate2tuple(meta)
                if tt is not None:
                    try:
                        internal_ts = time.mktime(tt)
                    except (OverflowError, ValueError):
                        internal_ts = None
        elif isinstance(item, bytes) and internal_ts is None:
            tt = imaplib.Internaldate2tuple(item)
            if tt is not None:
                try:
                    internal_ts = time.mktime(tt)
                except (OverflowError, ValueError):
                    internal_ts = None
    return raw_bytes, internal_ts


def _verify_credentials(creds: dict):
    imap = None
    try:
        imap = create_imap_connection(creds, timeout=15)
        status, _ = imap.select("INBOX", readonly=True)
        if status != "OK":
            return False, "IMAP login succeeded, but INBOX could not be accessed."
    except imaplib.IMAP4.error as e:
        return False, f"IMAP authentication failed: {e}"
    except Exception as e:
        return False, f"IMAP connection failed: {e}"
    finally:
        close_imap_connection(imap)

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(
            creds["smtp_host"],
            creds["smtp_port"],
            context=context,
            timeout=15,
        ) as server:
            server.login(creds["email"], creds["app_password"])
    except smtplib.SMTPAuthenticationError as e:
        return False, f"SMTP authentication failed: {e}"
    except Exception as e:
        return False, f"SMTP connection failed: {e}"

    return True, ""


def authenticate_gmail(interactive: bool = False):
    logger.info("🔐 Authenticating Gmail...")
    if TOKEN_PATH.exists():
        try:
            token_info = load_decrypted_token(str(TOKEN_PATH))
            creds = _normalize_creds(token_info)
            if creds:
                logger.debug("✅ Gmail IMAP/SMTP credentials found.")
                return creds
            if isinstance(token_info, dict):
                logger.warning("Legacy Gmail OAuth token detected. Re-login required via 'jarvis login --mail'.")
        except Exception:
            pass

    if not interactive:
        logger.error("❌ Gmail authentication failed.")
        return None

    print("\n" + "=" * 65)
    print(" 📧 \033[1;36mJARVIS GMAIL SECURE AUTHENTICATION (IMAP/SMTP)\033[0m")
    print("=" * 65)
    print(" 💡 \033[1;33mUse a 16-character Google App Password (NOT your regular password).\033[0m")
    print(" 🔗 Create one at: https://myaccount.google.com/apppasswords")
    print("    (Requires 2-Step Verification enabled on your Google Account)")
    print("-" * 65)

    try:
        email_addr = input(" 📩 Enter Gmail Address    : ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None

    if not email_addr or "@" not in email_addr or "." not in email_addr.split("@")[-1]:
        print("\n ❌ \033[1;31mERROR: Invalid email address format.\033[0m")
        print("=" * 65 + "\n")
        return None

    raw_password = _prompt_secret(" 🔑 Enter App Password     : ")
    app_password = re.sub(r"\s+", "", raw_password)

    if not app_password:
        print("\n ❌ \033[1;31mERROR: App Password cannot be empty.\033[0m")
        print("=" * 65 + "\n")
        return None

    creds = {
        "auth_type": "imap_smtp",
        "email": email_addr,
        "app_password": app_password,
        "imap_host": DEFAULT_IMAP_HOST,
        "imap_port": DEFAULT_IMAP_PORT,
        "smtp_host": DEFAULT_SMTP_HOST,
        "smtp_port": DEFAULT_SMTP_PORT,
    }

    print(" 🔄 Verifying IMAP and SMTP access...")
    ok, err_msg = _verify_credentials(creds)
    if not ok:
        print(f"\n ❌ \033[1;31mAUTHENTICATION FAILED: {err_msg}\033[0m")
        print(" 💡 Check that IMAP is enabled and you entered a valid 16-character App Password.")
        print("=" * 65 + "\n")
        logger.error(f"❌ Gmail authentication failed: {err_msg}")
        return None

    save_encrypted_token(creds, str(TOKEN_PATH))
    print(f"\n ✅ \033[1;32mSUCCESS: Gmail connected as {email_addr}!\033[0m")
    print(" 📁 Credentials securely saved to: Data/SessionCookies/token.enc")
    print("=" * 65 + "\n")
    logger.info(f"✅ Gmail IMAP/SMTP authentication completed for {email_addr}.")
    return creds


def send_email(to_address, subject, body, attachment_path=None):
    logger.info(f"📧 Sending email to {to_address} | Subject: {subject}")
    if attachment_path and not os.path.exists(attachment_path):
        logger.warning(f"Attachment not found: {attachment_path}")
        return False

    try:
        creds = authenticate_gmail(interactive=False)
        if not creds:
            return False

        message = EmailMessage()
        message.set_content(body)
        message["To"] = to_address
        message["From"] = creds["email"]
        message["Subject"] = subject

        if attachment_path and os.path.exists(attachment_path):
            ctype, encoding = mimetypes.guess_type(attachment_path)
            if ctype is None or encoding is not None:
                ctype = "application/octet-stream"
            maintype, subtype = ctype.split("/", 1)

            with open(attachment_path, "rb") as fp:
                message.add_attachment(
                    fp.read(),
                    maintype=maintype,
                    subtype=subtype,
                    filename=os.path.basename(attachment_path),
                )

        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(
            creds["smtp_host"],
            creds["smtp_port"],
            context=context,
            timeout=30,
        ) as server:
            server.login(creds["email"], creds["app_password"])
            server.send_message(message)

        logger.info(f"✅ Email sent successfully to {to_address}")
        return True
    except Exception as e:
        logger.error(f"❌ Failed to send email: {e}")
        return False


def delete_email(query):
    logger.info(f"🗑️ Attempting to delete email with query: {query}")
    imap = None
    try:
        creds = authenticate_gmail(interactive=False)
        if not creds:
            return False

        imap = create_imap_connection(creds, timeout=30)
        if not _select_search_mailbox(imap, readonly=False):
            logger.error("❌ Failed to select mailbox for deletion.")
            return False

        uids = _imap_search_gm_raw(imap, query)
        if not uids:
            logger.warning(f"No email found for query: {query}")
            return False

        msg_uid = uids[-1]
        trash_folder = _detect_special_folder(imap, r"\Trash", "[Gmail]/Trash")
        quoted_trash = _quote_mailbox(trash_folder)

        moved = False
        try:
            move_status, _ = imap.uid("MOVE", msg_uid, quoted_trash)
            moved = move_status == "OK"
        except Exception:
            moved = False

        if not moved:
            copy_status, _ = imap.uid("COPY", msg_uid, quoted_trash)
            if copy_status != "OK":
                logger.error(f"❌ Failed to move email {msg_uid} to Trash.")
                return False
            imap.uid("STORE", msg_uid, "+FLAGS.SILENT", r"(\Deleted)")
            imap.expunge()

        logger.info(f"✅ Email deleted (trashed) with ID: {msg_uid}")
        return True
    except Exception as e:
        logger.error(f"❌ Failed to delete email: {e}")
        return False
    finally:
        close_imap_connection(imap)


def _load_email_helpers():
    try:
        from Proactive.Email.EmailProactive import extract_email_content, mark_as_read as _mark_as_read
        return extract_email_content, _mark_as_read
    except ImportError as imp_err:
        logger.error(f"❌ EmailProactive helpers could not be imported: {imp_err}")
        return None, None


def fetch_emails_by_date(start_date, end_date=None, query=None, max_results=50, mark_as_read_flag=False):
    extract_email_content, _mark_as_read = _load_email_helpers()
    if not extract_email_content or not _mark_as_read:
        return {
            "success": False,
            "error": "Email fetch helpers unavailable. Check Proactive module path.",
            "count": 0,
            "emails": [],
            "saved_attachments": [],
        }

    creds = authenticate_gmail(interactive=False)
    if not creds:
        return {
            "success": False,
            "error": "Gmail not connected. ACTION_REQUIRED: User must run 'jarvis login --mail' in a new terminal after closing Jarvis, then restart Jarvis. Do NOT retry this tool.",
            "count": 0,
            "emails": [],
            "saved_attachments": [],
        }

    try:
        start_dt = datetime.strptime(str(start_date).strip(), "%Y-%m-%d")
    except (ValueError, TypeError):
        return {
            "success": False,
            "error": f"Invalid start_date '{start_date}'. Expected format YYYY-MM-DD.",
            "count": 0,
            "emails": [],
            "saved_attachments": [],
        }

    if end_date:
        try:
            end_dt = datetime.strptime(str(end_date).strip(), "%Y-%m-%d")
        except (ValueError, TypeError):
            return {
                "success": False,
                "error": f"Invalid end_date '{end_date}'. Expected format YYYY-MM-DD.",
                "count": 0,
                "emails": [],
                "saved_attachments": [],
            }
    else:
        end_dt = start_dt

    if end_dt < start_dt:
        start_dt, end_dt = end_dt, start_dt

    before_dt = end_dt + timedelta(days=1)
    gmail_query = f"after:{start_dt.strftime('%Y/%m/%d')} before:{before_dt.strftime('%Y/%m/%d')}"

    if query and str(query).strip():
        gmail_query = f"{gmail_query} {str(query).strip()}"

    try:
        max_results = int(max_results)
    except (ValueError, TypeError):
        max_results = 50

    if max_results <= 0:
        max_results = 10000
    max_results = min(max_results, 10000)

    all_emails = []
    all_attachments = []
    imap = None

    logger.info(f"📬 Fetching emails | query='{gmail_query}' | max={max_results}")

    try:
        imap = create_imap_connection(creds, timeout=30)
        if not _select_search_mailbox(imap, readonly=not mark_as_read_flag):
            return {
                "success": False,
                "error": "Could not select Gmail mailbox.",
                "count": 0,
                "emails": [],
                "saved_attachments": [],
            }

        uids = _imap_search_gm_raw(imap, gmail_query)
        target_uids = list(reversed(uids))[:max_results]

        for msg_id in target_uids:
            try:
                status, msg_data = imap.uid("FETCH", msg_id, "(INTERNALDATE BODY.PEEK[])")
                if status != "OK" or not msg_data:
                    continue

                raw_bytes, internal_ts = _parse_fetch_payload(msg_data)
                if not raw_bytes:
                    continue

                name, email_addr, sub, body, saved_attachments, _ = extract_email_content(
                    imap, msg_id, raw_bytes
                )

                date_str = "Unknown"
                if internal_ts is not None:
                    try:
                        date_str = datetime.fromtimestamp(internal_ts).strftime("%Y-%m-%d %H:%M:%S")
                    except (ValueError, OSError, OverflowError):
                        date_str = "Unknown"

                all_emails.append({
                    "from_name": name,
                    "from_email": email_addr,
                    "subject": sub,
                    "body": body,
                    "date": date_str,
                    "attachments": list(saved_attachments) if saved_attachments else [],
                    "msg_id": str(msg_id),
                })

                if saved_attachments:
                    all_attachments.extend(saved_attachments)

                if mark_as_read_flag:
                    try:
                        _mark_as_read(imap, msg_id)
                    except Exception as mark_err:
                        logger.warning(f"Failed to mark {msg_id} as read: {mark_err}")

            except Exception as msg_err:
                logger.warning(f"Failed to fetch message {msg_id}: {msg_err}")
                continue

        logger.info(f"✅ Fetch complete | count={len(all_emails)} | attachments={len(all_attachments)}")

        return {
            "success": True,
            "count": len(all_emails),
            "emails": all_emails,
            "saved_attachments": all_attachments,
            "date_range": {
                "start": start_dt.strftime("%Y-%m-%d"),
                "end": end_dt.strftime("%Y-%m-%d"),
            },
        }

    except Exception as e:
        logger.error(f"❌ Failed to fetch emails: {e}")
        return {
            "success": False,
            "error": str(e),
            "count": len(all_emails),
            "emails": all_emails,
            "saved_attachments": all_attachments,
        }
    finally:
        close_imap_connection(imap)


if __name__ == "__main__":
    auth = authenticate_gmail()