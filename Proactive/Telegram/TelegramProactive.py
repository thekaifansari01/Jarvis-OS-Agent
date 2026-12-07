import os
import asyncio
import threading
from collections import deque
from dotenv import load_dotenv
from telethon import TelegramClient, events

from core.logger.logger import logger
from Proactive.event_queue import push_proactive_event

load_dotenv()

API_ID = int(os.getenv("TELEGRAM_API_ID") or 0)
API_HASH = os.getenv("TELEGRAM_API_HASH", "")
JARVIS_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "").lstrip("@").lower()
INCLUDE_GROUP_MESSAGES = True

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SESSION_DIR = os.path.join(BASE_DIR, "Data", "SessionCookies")
SESSION_FILE = os.path.join(SESSION_DIR, "jarvis_telegram_session")

MEDIA_VAULT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Jarvis", "MediaVault", "Telegram_Media")
os.makedirs(MEDIA_VAULT_DIR, exist_ok=True)

_stop_event = threading.Event()
_processed_msg_keys = deque(maxlen=5000)
_processed_msg_key_set = set()
_processed_lock = threading.Lock()


def stop_telegram_listener():
    _stop_event.set()


def _already_processed(dedup_key) -> bool:
    with _processed_lock:
        return dedup_key in _processed_msg_key_set


def _mark_processed(dedup_key):
    with _processed_lock:
        if dedup_key in _processed_msg_key_set:
            return
        if len(_processed_msg_keys) == _processed_msg_keys.maxlen:
            old_key = _processed_msg_keys[0]
            _processed_msg_key_set.discard(old_key)
        _processed_msg_keys.append(dedup_key)
        _processed_msg_key_set.add(dedup_key)


def _is_jarvis_bot(entity) -> bool:
    if not JARVIS_BOT_USERNAME or entity is None:
        return False
    username = (getattr(entity, "username", "") or "").lstrip("@").lower()
    return bool(username) and username == JARVIS_BOT_USERNAME


def _resolve_sender_info(sender_entity, chat, is_group: bool):
    first = (getattr(sender_entity, "first_name", "") or "").strip()
    last = (getattr(sender_entity, "last_name", "") or "").strip()
    full_name = f"{first} {last}".strip()
    username = (getattr(sender_entity, "username", "") or "").strip()
    phone = (getattr(sender_entity, "phone", "") or "").strip()
    entity_title = (getattr(sender_entity, "title", "") or "").strip()
    chat_title = (getattr(chat, "title", "") or "").strip()

    base_name = full_name or username or entity_title or chat_title or "Unknown"
    if is_group and chat_title and chat_title != base_name:
        display_sender = f"{base_name} ({chat_title})"
    else:
        display_sender = base_name

    if username:
        sender_contact = username
    elif phone:
        sender_contact = phone if phone.startswith("+") else f"+{phone}"
    else:
        sender_id = getattr(sender_entity, "id", None) or getattr(chat, "id", None)
        sender_contact = str(sender_id) if sender_id is not None else ""

    return display_sender, sender_contact, username


async def _sleep_interruptible(seconds: float):
    end_time = asyncio.get_running_loop().time() + float(seconds)
    while not _stop_event.is_set():
        remaining = end_time - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        await asyncio.sleep(min(0.5, remaining))


async def telegram_listener_task():
    backoff = 10

    while not _stop_event.is_set():
        client = None
        stop_task = None
        try:
            client = TelegramClient(SESSION_FILE, API_ID, API_HASH)
            await client.connect()

            if not await client.is_user_authorized():
                logger.warning("Telegram session is not authorized. Proactive listener stopped.")
                await client.disconnect()
                return

            @client.on(events.NewMessage(incoming=True))
            async def _on_new_message(event):
                if _stop_event.is_set():
                    return
                try:
                    msg = event.message
                    if not msg or msg.out:
                        return

                    is_private = bool(event.is_private)
                    is_group = bool(event.is_group)

                    if not is_private and not (INCLUDE_GROUP_MESSAGES and is_group):
                        return

                    chat = await event.get_chat()
                    sender_entity = await event.get_sender()

                    if _is_jarvis_bot(chat) or _is_jarvis_bot(sender_entity):
                        return

                    chat_id = int(event.chat_id or 0)
                    dedup_key = (chat_id, int(msg.id))
                    if _already_processed(dedup_key):
                        return
                    _mark_processed(dedup_key)

                    display_sender, sender_contact, username = _resolve_sender_info(
                        sender_entity, chat, is_group
                    )
                    text = (msg.raw_text or msg.text or "").strip()
                    attachments = []
                    media_tag = ""

                    if msg.media:
                        try:
                            file_path = await client.download_media(message=msg, file=MEDIA_VAULT_DIR)
                            if file_path:
                                abs_path = os.path.abspath(file_path).replace("\\", "/")
                                attachments.append(abs_path)
                                media_tag = f"\n[Media Attachment Saved]: {abs_path}"
                                logger.info(f"[TG MEDIA SAVED]: {abs_path}")
                        except Exception as dl_err:
                            logger.warning(f"Failed to download Telegram media: {dl_err}")

                    if not text and not attachments:
                        return

                    handle_suffix = f" (@{username})" if username else ""
                    event_data = f"Sender: {display_sender}{handle_suffix}\nMessage: {text}{media_tag}"

                    push_proactive_event(
                        "Telegram",
                        event_data,
                        priority="high",
                        event_type="message",
                        sender=display_sender,
                        sender_contact=sender_contact,
                        body=text,
                        attachments=attachments,
                        raw_id=f"{chat_id}:{msg.id}",
                    )
                    logger.info(f"New Telegram Alert from {display_sender}")
                except Exception as handler_err:
                    logger.error(f"Telegram message handler error: {handler_err}")

            async def _watch_stop():
                while not _stop_event.is_set():
                    await asyncio.sleep(0.5)
                if client.is_connected():
                    await client.disconnect()

            stop_task = asyncio.create_task(_watch_stop())
            logger.info("Jarvis Universal Telegram Listener connected to Proactive Queue (real-time mode)...")
            backoff = 10
            await client.run_until_disconnected()

        except Exception as e:
            logger.error(f"Error in Telegram Proactive Listener: {e}")
        finally:
            if stop_task is not None and not stop_task.done():
                stop_task.cancel()
                try:
                    await stop_task
                except asyncio.CancelledError:
                    pass
            if client is not None:
                try:
                    if client.is_connected():
                        await client.disconnect()
                except Exception:
                    pass

        if not _stop_event.is_set():
            await _sleep_interruptible(backoff)
            backoff = min(backoff * 2, 120)


def listen_for_telegram():
    if not API_ID or not API_HASH:
        logger.warning("Telegram API ID or Hash missing. Proactive listener disabled.")
        return

    _stop_event.clear()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(telegram_listener_task())
    except Exception as e:
        logger.error(f"Telegram Listener Loop Crashed: {e}")
    finally:
        loop.close()