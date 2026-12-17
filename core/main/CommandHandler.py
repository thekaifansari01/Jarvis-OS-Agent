import time
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from core.brain.Processor.Processor import process_command
from core.brain.executor import execute_actions
from core.brain.Memory.Memory import ContextMemory
from core.voice import interrupt
from core.utils.shutdown import is_shutdown as is_shutting_down
from core.ui.terminalUi import terminal_ui

_busy_lock = threading.Lock()
_active_commands = 0


def is_jarvis_busy() -> bool:
    with _busy_lock:
        return _active_commands > 0


def main_command_processor(command: str, executor: ThreadPoolExecutor, memory: ContextMemory, source: str = "voice") -> None:
    global _active_commands

    if is_shutting_down():
        logging.debug("Command dropped: shutdown in progress (source=%s)", source)
        return

    with _busy_lock:
        _active_commands += 1

    mute_voice = False

    try:
        if command is None:
            logging.warning("Command dropped: None received (source=%s)", source)
            return

        raw = command.strip() if command else ""

        if not raw:
            logging.warning("Command dropped: empty after trim (source=%s)", source)
            return

        if is_shutting_down():
            logging.debug("Command dropped: shutdown mid-processing (source=%s)", source)
            return

        if interrupt.is_interrupted():
            interrupt.clear_interrupt()
            logging.debug("Command dropped: interrupt flag set (source=%s)", source)
            return

        if not hasattr(memory, "ephemeral") or not isinstance(memory.ephemeral, dict):
            memory.ephemeral = {}

        if source == "telegram_bot":
            mute_voice = bool(memory.ephemeral.pop("mute_voice", False))
            memory.ephemeral["force_silent_agentic"] = True
        else:
            mute_voice = bool(memory.ephemeral.pop("mute_voice", False))

        memory.ephemeral["command_source"] = source
        memory.ephemeral["command_mute_voice"] = mute_voice

        display_source = "telegram · silent" if (source == "telegram_bot" and mute_voice) else source
        line_count = raw.count("\n") + 1
        preview = raw[:150].replace("\n", " ⏎ ")
        logging.info(
            "[%s] Processing command (%d chars, %d lines, mute_voice=%s): %s",
            source, len(raw), line_count, mute_voice, preview,
        )
        terminal_ui.show_user_command(raw, source=display_source)

        try:
            try:
                memory.add_message("USER", raw, defer_force_verify=True)
            except TypeError:
                memory.add_message("USER", raw)
        except Exception as exc:
            logging.error("Memory add USER failed: %s", exc, exc_info=True)

        result = process_command(raw, memory_instance=memory)

        if is_shutting_down():
            return

        if not isinstance(result, dict):
            logging.error(
                "[%s] process_command returned non-dict (%r). Coercing to error result.",
                source, type(result),
            )
            result = {
                "response": "Internal error: invalid process_command result",
                "error": "invalid_result",
            }

        if mute_voice:
            result["mute_voice"] = True

        logging.info("[%s] process_command returned keys: %s", source, sorted(result.keys()))

        execute_actions(result, executor)

        if "response" not in result:
            result["response"] = "Action executed."

        extraction_warning = None
        if hasattr(memory, "consume_deferred_extraction_warning"):
            try:
                extraction_warning = memory.consume_deferred_extraction_warning(timeout=1.5)
            except Exception as exc:
                logging.debug("Deferred extraction check failed: %s", exc)
        elif hasattr(memory, "ephemeral") and memory.ephemeral.get("extraction_failed"):
            extraction_warning = memory.ephemeral.pop("extraction_failed", None)

        if extraction_warning:
            logging.warning(
                "Extraction failed for USER message: '%s'",
                str(extraction_warning)[:80],
                extra={"ui_shown": True},
            )
            base_response = str(result.get("response", "")).strip()
            warning_text = (
                f" [sad] Sir, maine aapka message yaad rakhne ki koshish ki lekin save nahi ho payi. "
                f"Please ek baar phir bolo: '{str(extraction_warning)[:120]}'"
            )
            modified_response = base_response + warning_text
            result["response"] = modified_response
            result["extraction_warning"] = True
            terminal_ui.show_notice("Memory", "Could not save user message to LTM", level="warning")

            try:
                from core.ui.typing_status import update_typing_status
                update_typing_status("completed", modified_response)
            except Exception as e:
                logging.debug("Could not re-update typing status: %s", e)

            try:
                from core.ui.telegram_status import send_telegram_update
                send_telegram_update(final_response=modified_response)
            except Exception as e:
                logging.debug("Could not re-update telegram status: %s", e)

        metadata = result.get("metadata", {})
        if not metadata:
            apps_opened = result.get("apps_to_open", [])
            apps_closed = result.get("apps_to_close", [])
            sys_events = []

            if result.get("system_action"):
                sys_events.append(f"System Action: {result['system_action']}")
            if result.get("urls_to_open"):
                sys_events.append(f"Opened URLs: {', '.join(result['urls_to_open'])}")
            if result.get("workspace_file_to_open"):
                sys_events.append(f"Opened Workspace File: {result['workspace_file_to_open']}")

            if apps_opened or apps_closed or sys_events:
                metadata = {
                    "apps_opened": apps_opened,
                    "apps_closed": apps_closed,
                    "system_events": sys_events,
                    "files_touched": [],
                }

        try:
            memory.add_message(
                "JARVIS",
                result.get("response", ""),
                metadata=metadata if metadata else None,
            )
        except Exception as exc:
            logging.error("Memory update JARVIS failed: %s", exc, exc_info=True)

        if result.get("response"):
            time.sleep(0.1)

    except Exception as exc:
        logging.error(
            "[%s] Command processor crash: %s",
            source,
            exc,
            exc_info=True,
            extra={"ui_shown": True},
        )
        terminal_ui.show_notice("CommandHandler", f"Command error: {exc}", level="error")

    finally:
        if memory and hasattr(memory, "ephemeral") and isinstance(memory.ephemeral, dict):
            memory.ephemeral.pop("force_silent_agentic", None)
            memory.ephemeral.pop("mute_voice", None)
            memory.ephemeral.pop("command_source", None)
            memory.ephemeral.pop("command_mute_voice", None)
        with _busy_lock:
            _active_commands = max(0, _active_commands - 1)
            still_busy = _active_commands > 0
        if not still_busy and memory and hasattr(memory, "get_and_clear_feedback"):
            try:
                memory.get_and_clear_feedback()
            except Exception as exc:
                logging.debug("Feedback cleanup failed: %s", exc)