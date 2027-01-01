import re
import time
import logging
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from core.brain.Processor.Processor import process_command
from core.brain.executor import execute_actions
from core.brain.Memory.Memory import ContextMemory
from core.voice import interrupt
from core.utils.shutdown import is_shutdown as is_shutting_down
from core.ui.terminalUi import terminal_ui

_busy_lock = threading.Lock()
_active_commands = 0
_active_brain = "idle"
_fast_chain_queue = deque()
_MAX_FAST_CHAIN_STEPS = 8

_EMOTION_PREFIX_RE = re.compile(r"^\s*\[([a-zA-Z_ -]{2,24})\]\s*")


def is_jarvis_busy() -> bool:
    with _busy_lock:
        return _active_commands > 0


def get_active_brain() -> str:
    with _busy_lock:
        return _active_brain


def set_active_brain(mode: str) -> None:
    global _active_brain
    clean = str(mode or "idle").strip().lower()
    if clean not in ("idle", "fast", "agentic"):
        clean = "idle"
    with _busy_lock:
        _active_brain = clean


def get_fast_chain_queue_size() -> int:
    with _busy_lock:
        return len(_fast_chain_queue)


def has_queued_fast_commands() -> bool:
    with _busy_lock:
        return len(_fast_chain_queue) > 0


def _sync_stt_queue_badge(count: int) -> None:
    try:
        from core.voice.stt import set_follow_up_queued_count
        set_follow_up_queued_count(count)
    except Exception:
        pass


def enqueue_fast_chain(command: str) -> bool:
    clean = str(command or "").strip()
    if not clean:
        return False
    with _busy_lock:
        if _active_brain == "agentic" or _active_commands <= 0:
            return False
        if len(_fast_chain_queue) >= _MAX_FAST_CHAIN_STEPS:
            return False
        _fast_chain_queue.append(clean)
        q_len = len(_fast_chain_queue)
    _sync_stt_queue_badge(q_len)
    logging.info("Queued follow-up command in Fast Chain (depth=%d): %s", q_len, clean[:100])
    terminal_ui.show_notice("Fast Chain", f"Queued (+{q_len}): {clean[:100]}", level="info")
    return True


def _pop_next_fast_chain() -> str:
    with _busy_lock:
        if not _fast_chain_queue:
            return ""
        cmd = _fast_chain_queue.popleft()
        q_len = len(_fast_chain_queue)
    _sync_stt_queue_badge(q_len)
    return cmd


def clear_fast_chain_queue() -> None:
    with _busy_lock:
        _fast_chain_queue.clear()
    _sync_stt_queue_badge(0)


def drain_fast_chain_to_feedback(memory_instance) -> int:
    with _busy_lock:
        if not _fast_chain_queue:
            return 0
        items = list(_fast_chain_queue)
        _fast_chain_queue.clear()
    _sync_stt_queue_badge(0)
    count = 0
    if memory_instance and hasattr(memory_instance, "add_live_feedback"):
        for item in items:
            try:
                memory_instance.add_live_feedback(item)
                count += 1
            except Exception:
                pass
    if count > 0:
        logging.info("Drained %d queued Fast Chain command(s) into Agentic live feedback.", count)
    return count


def _is_voice_capturing() -> bool:
    try:
        from core.voice.stt import is_capturing_speech
        return bool(is_capturing_speech())
    except Exception:
        return False


def _wait_for_active_speech_if_any(max_wait_s: float = 2.8) -> None:
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        if is_shutting_down() or has_queued_fast_commands():
            return
        if not _is_voice_capturing():
            time.sleep(0.06)
            return
        time.sleep(0.04)


def _combine_chain_responses(responses: list) -> str:
    tag = "[cheerful]"
    cleaned_parts = []
    seen = set()
    for raw in responses:
        s = str(raw or "").strip()
        if not s:
            continue
        m = _EMOTION_PREFIX_RE.match(s)
        if m:
            tag = f"[{m.group(1).strip().lower()}]"
            body = s[m.end():].strip()
        else:
            body = s
        if not body:
            continue
        norm = body.lower()
        if norm not in seen:
            seen.add(norm)
            cleaned_parts.append(body)
    if not cleaned_parts:
        return f"{tag} Done bhai."
    sep = "\n" if any("\n" in p for p in cleaned_parts) else " "
    return f"{tag} {sep.join(cleaned_parts)}"


def _merge_chain_metadata(meta_list: list) -> dict:
    merged = {
        "apps_opened": [],
        "apps_closed": [],
        "files_touched": [],
        "system_events": [],
    }
    for m in meta_list:
        if not isinstance(m, dict):
            continue
        for key in merged:
            vals = m.get(key) or []
            if isinstance(vals, list):
                for v in vals:
                    if v and v not in merged[key]:
                        merged[key].append(v)
    return merged if any(merged.values()) else {}


def _extract_result_metadata(result: dict) -> dict:
    metadata = result.get("metadata", {})
    if metadata:
        return metadata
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
        return {
            "apps_opened": apps_opened,
            "apps_closed": apps_closed,
            "system_events": sys_events,
            "files_touched": [],
        }
    return {}


def _schedule_follow_up_reopen(has_speech: bool, duration_s: float = 6.5, already_spoken: bool = False) -> None:
    def _worker():
        try:
            from core.voice import stt, tts
            if not getattr(stt.engine, "mic_available", False):
                return
            if has_speech:
                try:
                    from core.brain.config import STT_POST_TTS_GUARD_S
                    post_guard_s = max(0.18, float(STT_POST_TTS_GUARD_S))
                except Exception:
                    post_guard_s = 0.26
                if not already_spoken:
                    start_wait = time.monotonic()
                    while (time.monotonic() - start_wait) < 1.35:
                        if is_shutting_down() or is_jarvis_busy():
                            return
                        if tts.is_currently_speaking():
                            break
                        time.sleep(0.025)
                while tts.is_currently_speaking():
                    if is_shutting_down() or is_jarvis_busy():
                        return
                    time.sleep(0.035)
                time.sleep(post_guard_s)
            else:
                time.sleep(0.12)

            if is_shutting_down() or is_jarvis_busy():
                return
            if get_active_brain() != "idle":
                return
            try:
                from core.main.HotKeyManager import is_popup_active
                if is_popup_active():
                    return
            except Exception:
                pass
            stt.open_follow_up_window(duration_s=duration_s, queued=0)
        except Exception as exc:
            logging.debug("Follow-up reopen worker error: %s", exc)

    threading.Thread(target=_worker, daemon=True, name="FastFollowUpReopen").start()


def main_command_processor(command: str, executor: ThreadPoolExecutor, memory: ContextMemory, source: str = "voice") -> None:
    global _active_commands, _active_brain

    if is_shutting_down():
        logging.debug("Command dropped: shutdown in progress (source=%s)", source)
        return

    with _busy_lock:
        _active_commands += 1

    mute_voice = False
    should_reopen_follow_up = False
    follow_up_has_speech = False
    follow_up_already_spoken = False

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
        current_cmd = raw
        chain_index = 0
        chain_history = []
        chain_responses = []
        unspoken_chain_responses = []
        chain_any_already_spoken = False
        chain_metas = []
        chain_any_reply_card = False
        chain_all_tools_only = True
        last_result = None
        last_was_agentic = False
        chain_aborted = False
        chain_had_power_action = False

        while current_cmd and chain_index < _MAX_FAST_CHAIN_STEPS:
            if is_shutting_down():
                return

            line_count = current_cmd.count("\n") + 1
            preview = current_cmd[:150].replace("\n", " ⏎ ")
            logging.info(
                "[%s] Processing command (step=%d, %d chars, %d lines, mute_voice=%s): %s",
                source, chain_index + 1, len(current_cmd), line_count, mute_voice, preview,
            )
            terminal_ui.show_user_command(current_cmd, source=display_source)

            try:
                try:
                    memory.add_message("USER", current_cmd, defer_force_verify=True, auto_extract=False)
                except TypeError:
                    memory.add_message("USER", current_cmd)
            except Exception as exc:
                logging.error("Memory add USER failed: %s", exc, exc_info=True)

            memory.ephemeral["command_source"] = source
            memory.ephemeral["command_mute_voice"] = mute_voice
            if chain_history:
                memory.ephemeral["fast_chain_history"] = list(chain_history)
            else:
                memory.ephemeral.pop("fast_chain_history", None)

            if chain_index > 0:
                memory.ephemeral["fast_chain_defer_hud"] = True
            else:
                memory.ephemeral.pop("fast_chain_defer_hud", None)

            if not mute_voice:
                try:
                    from core.voice.tts import set_conversation_context
                    set_conversation_context(user_text=current_cmd)
                except Exception:
                    pass

            result = process_command(current_cmd, memory_instance=memory)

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

            last_result = result
            is_agentic = bool(result.get("is_agentic", False))
            last_was_agentic = is_agentic
            step_aborted = bool(result.get("chain_aborted", False))
            step_safety = bool(result.get("chain_safety_brake", False))
            step_sys_action = str(result.get("system_action") or "").strip().lower()
            if step_sys_action in ("lock", "sleep"):
                chain_had_power_action = True

            logging.info("[%s] process_command returned keys: %s", source, sorted(result.keys()))

            if is_agentic:
                clear_fast_chain_queue()
                if mute_voice:
                    result["mute_voice"] = True
                execute_actions(result, executor)
                if "response" not in result:
                    result["response"] = "Action executed."
                break

            step_resp = str(result.get("response") or "").strip()
            step_already_spoken = bool(result.get("already_spoken", False))
            if step_already_spoken:
                chain_any_already_spoken = True
            if step_resp:
                chain_responses.append(step_resp)
                if not step_already_spoken:
                    unspoken_chain_responses.append(step_resp)
            step_meta = _extract_result_metadata(result)
            if step_meta:
                chain_metas.append(step_meta)

            used_tool = bool(result.get("executed_any_tool", False))
            used_search = bool(result.get("used_quick_search", False))
            if used_search or not used_tool:
                chain_any_reply_card = True
                chain_all_tools_only = False

            short_summary = _EMOTION_PREFIX_RE.sub("", step_resp).strip()[:160] or "Executed"
            chain_history.append(f'{chain_index + 1}. "{current_cmd[:100]}" -> {short_summary}')

            if step_aborted:
                chain_aborted = True
                clear_fast_chain_queue()
                try:
                    from core.voice.stt import close_follow_up_window
                    close_follow_up_window(hide_popup=True)
                except Exception:
                    pass
                break

            if step_safety:
                clear_fast_chain_queue()
                break

            if source == "voice" and not has_queued_fast_commands() and _is_voice_capturing():
                _wait_for_active_speech_if_any(max_wait_s=2.8)

            next_cmd = _pop_next_fast_chain()
            if next_cmd:
                try:
                    memory.add_message("JARVIS", step_resp or "Executed", metadata=step_meta if step_meta else None)
                except Exception as exc:
                    logging.error("Intermediate memory update JARVIS failed: %s", exc, exc_info=True)
                if result.get("apps_to_open") or result.get("urls_to_open"):
                    time.sleep(0.35)
                chain_index += 1
                current_cmd = next_cmd
                continue

            break

        if last_result is None:
            return

        if not last_was_agentic:
            if chain_index > 0:
                final_resp = _combine_chain_responses(chain_responses)
                last_result["response"] = final_resp
                if chain_any_already_spoken:
                    if unspoken_chain_responses:
                        last_result["speak_text"] = _combine_chain_responses(unspoken_chain_responses)
                        last_result["already_spoken"] = False
                    else:
                        last_result["already_spoken"] = True
                merged_meta = _merge_chain_metadata(chain_metas)
                if merged_meta:
                    last_result["metadata"] = merged_meta
            else:
                final_resp = str(last_result.get("response") or "")

            needs_final_hud = (
                source != "telegram_bot"
                and not bool(memory.ephemeral.get("force_silent_agentic", False))
                and not chain_aborted
                and not bool(last_result.get("chain_safety_brake", False))
                and (chain_index > 0 or bool(last_result.get("chain_deferred", False)))
            )
            if needs_final_hud:
                try:
                    from core.ui.agent_status import update_fast_status, update_fast_reply, hide_fast_hud
                    if not final_resp.strip():
                        hide_fast_hud(immediate=False)
                    elif chain_all_tools_only and not chain_any_reply_card:
                        clean_done = _EMOTION_PREFIX_RE.sub("", final_resp).strip()
                        update_fast_status(
                            "done",
                            "Done",
                            clean_done[:64],
                            show_esc=False,
                            aura=False,
                            auto_hide_ms=1350,
                        )
                    else:
                        update_fast_reply(final_resp, streaming=False)
                except Exception as hud_err:
                    logging.debug("Final chain HUD update error: %s", hud_err)

            if mute_voice:
                last_result["mute_voice"] = True
            execute_actions(last_result, executor)
            if "response" not in last_result:
                last_result["response"] = "Action executed."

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
            base_response = str(last_result.get("response", "")).strip()
            warning_note = (
                f"Memory mein ye baat save nahi ho payi, please ek baar dubara bol do: '{str(extraction_warning)[:120]}'"
            )
            modified_response = (
                f"{base_response}\n({warning_note})"
                if base_response
                else f"[sad] {warning_note}"
            )
            last_result["response"] = modified_response
            last_result["extraction_warning"] = True
            terminal_ui.show_notice("Memory", "Could not save user message to LTM", level="warning")

            if last_was_agentic:
                try:
                    from core.ui.typing_status import update_typing_status
                    update_typing_status("completed", modified_response)
                except Exception as e:
                    logging.debug("Could not re-update typing status: %s", e)
            else:
                try:
                    from core.ui.agent_status import update_fast_reply
                    update_fast_reply(modified_response, streaming=False)
                except Exception as e:
                    logging.debug("Could not re-update fast reply: %s", e)

            try:
                from core.ui.telegram_status import send_telegram_update
                send_telegram_update(final_response=modified_response)
            except Exception as e:
                logging.debug("Could not re-update telegram status: %s", e)

        metadata = _extract_result_metadata(last_result)
        try:
            memory.add_message(
                "JARVIS",
                last_result.get("response", ""),
                metadata=metadata if metadata else None,
            )
        except Exception as exc:
            logging.error("Memory update JARVIS failed: %s", exc, exc_info=True)

        if (
            source == "voice"
            and not mute_voice
            and not last_was_agentic
            and not chain_aborted
            and not chain_had_power_action
        ):
            should_reopen_follow_up = True
            follow_up_has_speech = bool(str(last_result.get("response") or "").strip())
            follow_up_already_spoken = bool(last_result.get("already_spoken", False))

        if last_result.get("response"):
            time.sleep(0.08)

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
            memory.ephemeral.pop("fast_chain_history", None)
            memory.ephemeral.pop("fast_chain_defer_hud", None)
            memory.ephemeral.pop("current_intent_type", None)
        with _busy_lock:
            _active_commands = max(0, _active_commands - 1)
            still_busy = _active_commands > 0
            if not still_busy:
                _active_brain = "idle"
                _fast_chain_queue.clear()
        if not still_busy:
            _sync_stt_queue_badge(0)
            if memory and hasattr(memory, "get_and_clear_feedback"):
                try:
                    memory.get_and_clear_feedback()
                except Exception as exc:
                    logging.debug("Feedback cleanup failed: %s", exc)
            if should_reopen_follow_up and not is_shutting_down():
                _schedule_follow_up_reopen(
                    has_speech=follow_up_has_speech,
                    duration_s=6.5,
                    already_spoken=follow_up_already_spoken,
                )
