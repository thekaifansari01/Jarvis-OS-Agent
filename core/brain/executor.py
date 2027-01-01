import requests
from typing import Dict, List, Callable, Any
from concurrent.futures import ThreadPoolExecutor
from core.logger.logger import logger
from core.utils.shutdown import is_shutdown
from core.ui.terminalUi import terminal_ui
from tools.OpenCloseApps.open_any import open_any_app, open_url, open_urls_batch
from tools.OpenCloseApps.close_any import close_any_app, close_any_app_detailed
from tools.ImageGeneration.generate_image import handle_image_command
from tools.SearchTools.SearchHub import execute_search_actions
from tools.Messanger.email_manager import send_email, delete_email
from tools.Messanger.whatsapp.whatsapp import send_whatsapp_message, fetch_whatsapp_chats
from tools.Messanger.telegram import send_telegram_message, fetch_telegram_chats
from core.voice.tts import speak
from tools.SystemTools.clipboard_tool import read_clipboard, write_clipboard
from tools.SystemTools.SystemTools import SystemController
from tools.SystemTools.fileEditor import JarvisFileEditor
from tools.SystemTools.GuiTools import handle_gui_controller
from tools.SystemTools.ScreenCanvasTool import handle_screen_canvas
from tools.SearchTools.DeepResearch import deep_research_as_tool
from tools.Calendar.CalendarTool import create_event, check_events, delete_event
from tools.Terminal.terminalTool import execute_terminal_command, run_python_code
import platform
import subprocess
import json
import os
import webbrowser
import pywhatkit
import traceback
import tempfile
import time
import shutil
import socket
import uuid
import threading
import zmq

file_editor = JarvisFileEditor()

_CONFIRM_LOCK = threading.Lock()
_CONFIRM_WAIT_LOCK = threading.Lock()
_TOTAL_CONFIRM_WAIT_SECONDS = 0.0


def consume_confirmation_wait_time() -> float:
    global _TOTAL_CONFIRM_WAIT_SECONDS
    with _CONFIRM_WAIT_LOCK:
        waited = _TOTAL_CONFIRM_WAIT_SECONDS
        _TOTAL_CONFIRM_WAIT_SECONDS = 0.0
        return waited


def request_action_confirmation(
    platform_name: str,
    to_recipient: str,
    body_text: str,
    subject_text: str = "",
    attachments: List[str] = None,
    timeout: float = 300.0,
) -> Dict[str, Any]:
    global _TOTAL_CONFIRM_WAIT_SECONDS
    with _CONFIRM_LOCK:
        wait_start = time.time()
        ctx = zmq.Context.instance()
        push_sock = ctx.socket(zmq.PUSH)
        pull_sock = ctx.socket(zmq.PULL)
        push_sock.setsockopt(zmq.LINGER, 1000)
        push_sock.setsockopt(zmq.SNDTIMEO, 2000)
        pull_sock.setsockopt(zmq.LINGER, 0)

        try:
            push_sock.connect("tcp://127.0.0.1:5556")
            pull_sock.connect("tcp://127.0.0.1:5557")
            time.sleep(0.08)

            while True:
                try:
                    pull_sock.recv_json(flags=zmq.NOBLOCK)
                except zmq.Again:
                    break
                except Exception:
                    break

            req_id = str(uuid.uuid4())
            clean_attachments = [
                os.path.basename(str(p)) for p in (attachments or []) if p
            ]
            payload = {
                "request_id": req_id,
                "platform": platform_name,
                "to": to_recipient,
                "subject": subject_text or "",
                "body": body_text or "",
                "attachments": clean_attachments,
            }

            push_sock.send_json(payload)
            terminal_ui.show_confirmation(platform_name, to_recipient, state="waiting")

            poller = zmq.Poller()
            poller.register(pull_sock, zmq.POLLIN)

            while (time.time() - wait_start) < timeout:
                if is_shutdown():
                    terminal_ui.show_confirmation(
                        platform_name,
                        to_recipient,
                        state="cancelled",
                        detail="shutdown",
                    )
                    return {"approved": False, "subject": subject_text, "body": body_text}

                socks = dict(poller.poll(200))
                if pull_sock in socks and socks[pull_sock] == zmq.POLLIN:
                    reply = pull_sock.recv_json()
                    if isinstance(reply, dict) and reply.get("request_id") == req_id:
                        waited = time.time() - wait_start
                        with _CONFIRM_WAIT_LOCK:
                            _TOTAL_CONFIRM_WAIT_SECONDS += waited
                        approved = bool(reply.get("approved", False))
                        new_subj = reply.get("subject", subject_text)
                        new_body = reply.get("body", body_text)
                        edited = (
                            str(new_subj or "").strip() != str(subject_text or "").strip()
                            or str(new_body or "").strip() != str(body_text or "").strip()
                        )
                        if approved:
                            terminal_ui.show_confirmation(
                                platform_name,
                                to_recipient,
                                state="approved",
                                detail="edited" if edited else "",
                            )
                        else:
                            terminal_ui.show_confirmation(
                                platform_name,
                                to_recipient,
                                state="cancelled",
                            )
                        return {
                            "approved": approved,
                            "subject": new_subj,
                            "body": new_body,
                        }

            waited = time.time() - wait_start
            with _CONFIRM_WAIT_LOCK:
                _TOTAL_CONFIRM_WAIT_SECONDS += waited
            terminal_ui.show_confirmation(platform_name, to_recipient, state="timeout")
            return {"approved": False, "subject": subject_text, "body": body_text}
        except Exception as e:
            logger.error(f"Confirmation UI bridge error: {e}")
            return {"approved": False, "subject": subject_text, "body": body_text}
        finally:
            try:
                push_sock.close()
                pull_sock.close()
            except Exception:
                pass

def execute_actions(result: Dict[str, any], executor: ThreadPoolExecutor) -> str:
    if is_shutdown():
        logger.info("🛑 Shutdown in progress, skipping action execution.")
        return ""

    def log_action(message: str) -> None:
        logger.info(message)

    try:
        mute_voice = bool(result.get("mute_voice", False))
        already_spoken = bool(result.get("already_spoken", False))
        response_text = result.get('response', '')
        speak_text = result.get('speak_text', response_text)
        if response_text:
            log_action(f"🤖 JARVIS: {response_text}")
        if speak_text and not mute_voice and not already_spoken:
            executor.submit(speak, speak_text)

        if result.get("agent_executed"):
            logger.debug("🤖 Agent tool execution complete. Skipping duplicate async execution.")
            return ""

        youtube_query = result.get('youtube_play')
        if youtube_query:
            def play_on_youtube(query):
                log_action(f"▶️ Playing on YouTube: {query}")
                try:
                    pywhatkit.playonyt(query)
                except Exception as e:
                    logger.error(
                        f"❌ Failed to play on YouTube. Error: {e}\n{traceback.format_exc()}",
                        extra={"ui_shown": True},
                    )
                    terminal_ui.show_notice("YouTube", f"Playback failed: {e}", level="error")
                    if not mute_voice:
                        executor.submit(speak, "Sorry sir, YouTube par play karne mein error aa gaya.")
            executor.submit(play_on_youtube, youtube_query)

        if result.get('apps_to_open'):
            def thread_open(apps):
                try:
                    opened = open_any_app(apps)
                    if opened:
                        log_action(f"✅ Opened Apps: {', '.join(opened)}")
                    else:
                        logger.warning(
                            f"⚠️ Failed to open some/all apps: {', '.join(apps)}",
                            extra={"ui_shown": True},
                        )
                        terminal_ui.show_notice("Apps", f"Could not open: {', '.join(apps)}", level="warning")
                except Exception as e:
                    logger.error(
                        f"❌ App opening failed: {e}\n{traceback.format_exc()}",
                        extra={"ui_shown": True},
                    )
                    terminal_ui.show_notice("Apps", f"Open failed: {e}", level="error")
            executor.submit(thread_open, result['apps_to_open'])

        if result.get('apps_to_close'):
            def thread_close(apps):
                try:
                    closed = close_any_app(apps)
                    if closed:
                        log_action(f"✅ Closed Apps: {', '.join(closed)}")
                    else:
                        logger.warning(
                            f"⚠️ Failed to close some/all apps: {', '.join(apps)}",
                            extra={"ui_shown": True},
                        )
                        terminal_ui.show_notice("Apps", f"Could not close: {', '.join(apps)}", level="warning")
                except Exception as e:
                    logger.error(
                        f"❌ App closing failed: {e}\n{traceback.format_exc()}",
                        extra={"ui_shown": True},
                    )
                    terminal_ui.show_notice("Apps", f"Close failed: {e}", level="error")
            executor.submit(thread_close, result['apps_to_close'])

        if result.get('urls_to_open'):
            def thread_open_urls(urls):
                opened_msgs, failed_msgs = open_urls_batch(urls)
                for msg in opened_msgs:
                    log_action(f"🔗 {msg}")
                for msg in failed_msgs:
                    logger.error(f"❌ {msg}", extra={"ui_shown": True})
                    terminal_ui.show_notice("Browser", msg, level="error")
            executor.submit(thread_open_urls, result['urls_to_open'])

        if result.get('volume'):
            def change_vol():
                vol_data = result['volume']
                action = vol_data.get('action')
                val = vol_data.get('value', 10)
                relative = action in ['increase', 'decrease']
                if action == 'decrease': val = -abs(val)
                msg = SystemController.change_volume(val, relative)
                log_action(f"🔊 {msg}")
            executor.submit(change_vol)

        if result.get('brightness'):
            def change_bright():
                br_data = result['brightness']
                action = br_data.get('action')
                val = br_data.get('value', 10)
                relative = action in ['increase', 'decrease']
                if action == 'decrease': val = -abs(val)
                msg = SystemController.change_brightness(val, relative)
                log_action(f"☀️ {msg}")
            executor.submit(change_bright)

        if result.get('system_action'):
            def sys_act():
                action = result['system_action']
                if action == 'screenshot':
                    temp_dir = tempfile.gettempdir()
                    shot_filename = result.get('screenshot_filename') or f"jarvis_screenshot_{int(time.time())}.png"
                    msg = SystemController.capture_screenshot(filename=shot_filename, save_dir=temp_dir)
                    log_action(f"📸 {msg}")
                    if not response_text and not mute_voice:
                        executor.submit(speak, "Screenshot save ho gaya sir.")
                elif action in ['lock', 'sleep']:
                    time.sleep(0.8)
                    if action == 'lock':
                        SystemController.lock_pc()
                        log_action("🔒 PC Locked")
                    elif action == 'sleep':
                        SystemController.sleep_pc()
                        log_action("🌙 PC Sleep")
            executor.submit(sys_act)
    except Exception as e:
        logger.error(f"❌ CRITICAL ERROR in execute_actions (Fast Brain): {e}\n{traceback.format_exc()}")

    return ""

def _safe_int(val, default=None):
    if val is None:
        return default
    try:
        return max(1, int(val))
    except (ValueError, TypeError):
        return default

from functools import wraps
def with_observation(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            result = func(*args, **kwargs)
            if str(result).startswith("Observation:"):
                return str(result)
            return f"Observation: {result}"
        except Exception as e:
            logger.error(
                f"❌ Tool execution failed in {func.__name__}: {e}\n{traceback.format_exc()}",
                extra={"ui_shown": True},
            )
            return f"Observation: [ERROR] Tool runtime crash: {str(e)}"
    return wrapper

@with_observation
def handle_search_actions(search_actions: dict) -> str:
    if not any(search_actions.values()):
        return "No valid search parameters provided."
    logger.info(f"🤖 Agent executing Search: {list(search_actions.keys())}")
    
    if search_actions.get('vault'):
        from core.brain.RagEngine import rag_engine
        vault_query = search_actions.get('vault')
        results = rag_engine.search_vault(vault_query)

        if results:
            observation_parts = []
            for hit in results:
                status = "✅ COMPLETE FILE" if hit['is_complete'] else "⚠️ PARTIAL FILE"
                file_size_kb = f"{hit['file_size_bytes'] / 1024:.1f} KB" if hit['file_size_bytes'] > 0 else "Unknown"
                obs = f"""
📁 FILE: {hit['file_name']}
📂 PATH: {hit['file_path']}
📊 SIZE: {file_size_kb} ({hit['file_size_bytes']} bytes)
📑 CHUNKS: {hit['chunks_found']} of {hit['total_chunks']}
✅ STATUS: {status}

CONTENT:
{hit['content']}

{'✅ This is the complete file content. Use this directly. No need to read separately.' if hit['is_complete'] else '⚠️ Only partial content shown. Use file_operations to read full file if needed.'}
"""
                observation_parts.append(obs)
            return "Vault Search Results:\n\n" + "\n" + "="*50 + "\n".join(observation_parts)
        return "Vault Search found no matching documents."

    search_output = execute_search_actions(search_actions)
    if search_output:
        stripped_out = str(search_output).strip()
        if (
            stripped_out.startswith("Observation: Error")
            or stripped_out.startswith("Observation: [ERROR]")
            or stripped_out.lower().startswith("<error>")
        ):
            return stripped_out
        return f"Search successful. Fetched Data -> {search_output}"
    return "Search completed but NO data found. 💡 Tip: Try different keywords or a broader search."

@with_observation
def handle_terminal_command(terminal_cmd: dict) -> str:
    cmd = terminal_cmd.get('command')
    if not cmd:
        return "[ERROR] Terminal command missing 'command' parameter."
    timeout_sec = _safe_int(terminal_cmd.get('timeout_seconds'), default=30)
    logger.info(f"🤖 Agent executing Terminal Command: {cmd} (timeout={timeout_sec}s)")
    return execute_terminal_command(cmd, timeout_seconds=timeout_sec)

@with_observation
def handle_python_code(python_cmd: dict) -> str:
    code = python_cmd.get('code_string')
    if not code:
        return "[ERROR] Python command missing 'code_string' parameter."
    logger.info("🤖 Agent executing Python Script.")
    result = run_python_code(code)
    result_str = str(result)
    lower_result = result_str.lower()
    truncation_signatures = (
        "unterminated string",
        "unexpected eof",
        "eof while scanning",
        "unexpected end of",
        "syntaxerror: unexpected end",
    )
    if any(sig in lower_result for sig in truncation_signatures):
        result_str += (
            "\n\n[EXACT SIGNAL FROM EXECUTOR — NO HALLUCINATION]: The generated .py file has "
            "an UNCLOSED string/block, which means your code_string was TRUNCATED by the LLM "
            "server before the closing quotes/brackets were generated. This is NOT a Python "
            "syntax bug in your logic. THIS IS SERVER-SIDE TRUNCATION.\n"
            "FIX: Reduce next code_string to < 2500 chars, or use file_operations 'create' "
            "to write ONE file per step instead of embedding HTML/CSS inside a Python triple-quoted string."
        )
    return result_str

MOBILE_BRIDGE_PORT = int(os.getenv("JARVIS_MOBILE_PORT", "8090"))
MOBILE_BRIDGE_BASE = f"http://127.0.0.1:{MOBILE_BRIDGE_PORT}"
_STRUCTURED_MOBILE_ACTIONS = {
    "search_contacts",
    "read_sms",
    "send_sms",
    "call_logs",
    "make_call",
    "get_notifications",
    "dismiss_notification",
    "set_wallpaper",
    "open_on_phone",
    "find_phone",
    "location",
    "device_status",
    "record_audio",
    "dialog_prompt",
    "raw_command",
}


def _get_mobile_bridge_headers() -> Dict[str, str]:
    try:
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        token_path = os.path.join(root_dir, "Data", "SessionCookies", "mobile_bridge_token.json")
        if os.path.isfile(token_path):
            with open(token_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            tok = str(data.get("token") or "").strip()
            if tok:
                return {"X-Jarvis-Token": tok}
    except Exception:
        pass
    return {}


def _get_mobile_bridge_state() -> Dict[str, Any]:
    try:
        resp = requests.get(
            f"{MOBILE_BRIDGE_BASE}/api/health",
            headers=_get_mobile_bridge_headers(),
            timeout=2.5,
        )
        if resp.status_code == 200:
            data = resp.json()
            return {
                "online": True,
                "devices": data.get("connected_devices") or [],
                "local_ip": data.get("local_ip", ""),
            }
        return {
            "online": False,
            "devices": [],
            "error": f"Mobile Bridge returned HTTP {resp.status_code}",
        }
    except requests.exceptions.Timeout:
        return {
            "online": False,
            "devices": [],
            "error": f"Mobile Bridge health check timed out on port {MOBILE_BRIDGE_PORT}.",
        }
    except requests.exceptions.ConnectionError:
        return {
            "online": False,
            "devices": [],
            "error": f"Mobile Bridge server is not running on port {MOBILE_BRIDGE_PORT}.",
        }
    except Exception as e:
        return {
            "online": False,
            "devices": [],
            "error": str(e),
        }


def _resolve_mobile_target_device(requested_device: Any, active_devices: List[str]):
    req = str(requested_device or "").strip()
    if req:
        if req in active_devices:
            return req, None
        return None, (
            f"Observation: [ERROR] Device '{req}' is not connected. "
            f"Currently connected device(s): {', '.join(active_devices)}."
        )
    if len(active_devices) == 1:
        return active_devices[0], None
    return None, (
        f"Observation: [ERROR] Multiple Android devices are connected ({', '.join(active_devices)}). "
        "Call 'ask_user' to ask the user which device to target, then retry with 'device_id'."
    )


def _extract_http_error(response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            return str(payload.get("detail") or payload.get("error") or payload)
    except Exception:
        pass
    return (response.text or f"HTTP {response.status_code}").strip()


@with_observation
def handle_mobile_action(mobile_cmd: dict) -> str:
    raw_action = str(mobile_cmd.get("action") or "").strip().lower()
    raw_command = str(mobile_cmd.get("termux_command") or mobile_cmd.get("command") or "").strip()

    if not raw_action:
        if raw_command:
            raw_action = "raw_command"
        else:
            return "Observation: [ERROR] Mobile action requires 'action' (or 'termux_command' for raw_command)."

    if raw_action not in _STRUCTURED_MOBILE_ACTIONS:
        return (
            f"Observation: [ERROR] Unsupported mobile action '{raw_action}'. "
            f"Supported: {', '.join(sorted(_STRUCTURED_MOBILE_ACTIONS))}."
        )

    state = _get_mobile_bridge_state()
    if not state.get("online"):
        return (
            f"Observation: [ERROR] {state.get('error', 'Mobile Bridge server is offline.')} "
            f"ACTION_REQUIRED: Tell the user that Mobile Bridge (port {MOBILE_BRIDGE_PORT}) is currently offline and to check Data/logs/mobile_bridge.log or restart Jarvis. Do NOT retry."
        )

    active_devices = state.get("devices") or []
    if not active_devices:
        return (
            "Observation: [ERROR] No Android device is paired with Mobile Bridge right now. "
            "ACTION_REQUIRED: Ask the user to open Unified Portal (http://127.0.0.1:8000 -> Mobile Bridge), scan the QR code or run the pairing command in Termux on the same Wi-Fi, then try again. Do NOT retry."
        )

    target_device, dev_err = _resolve_mobile_target_device(mobile_cmd.get("device_id"), active_devices)
    if dev_err:
        return dev_err

    try:
        cmd_timeout = max(10.0, min(float(mobile_cmd.get("timeout", 65.0)), 300.0))
    except (ValueError, TypeError):
        cmd_timeout = 65.0

    headers = _get_mobile_bridge_headers()

    if raw_action == "raw_command":
        if not raw_command:
            return "Observation: [ERROR] action='raw_command' requires 'termux_command'."
        cmd_low = raw_command.lower()
        if "termux-sms-send" in cmd_low:
            return "Observation: [ERROR] Do not use raw_command for sending SMS. Use action='send_sms' with 'phone_number' and 'message' so user confirmation is respected."
        if "termux-telephony-call" in cmd_low:
            return "Observation: [ERROR] Do not use raw_command for placing calls. Use action='make_call' with 'phone_number' so user confirmation is respected."

        logger.info(f"Agent Sending Raw Mobile Command to {target_device}: {raw_command}")
        url = f"{MOBILE_BRIDGE_BASE}/api/execute"
        payload = {"target_device": target_device, "command": raw_command, "timeout": cmd_timeout}
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=cmd_timeout + 5.0)
            if response.status_code == 401:
                return "Observation: [ERROR] Mobile Bridge rejected auth token (HTTP 401). Restart Jarvis to resync bridge token."
            if response.status_code == 404:
                return (
                    f"Observation: [ERROR] Device '{target_device}' disconnected before the command could run. "
                    "Ask the user to check Termux on their phone."
                )
            if response.status_code != 200:
                return f"Observation: [ERROR] Bridge returned HTTP {response.status_code} -> {_extract_http_error(response)}"

            data = response.json()
            if data.get("error"):
                if data.get("error_code") == "timeout":
                    return f"Observation: [ERROR] Mobile command timed out on '{target_device}' -> {data['error']}"
                return f"Observation: [ERROR] Mobile execution error -> {data['error']}"

            returncode = data.get("returncode", 0)
            result_output = data.get("result", "")
            if returncode == 127 or ("termux-" in cmd_low and "not found" in str(result_output).lower()):
                return (
                    f"Observation: [FAILED] Termux command not found on '{target_device}' (exit={returncode}) -> {result_output}. "
                    "User needs 'pkg install termux-api' and the Termux:API Android app (F-Droid) installed."
                )
            if returncode != 0:
                return f"Observation: [FAILED] Command exited with code {returncode} -> {result_output}"
            return f"Observation: {result_output if result_output else 'Command executed successfully on mobile.'}"
        except requests.exceptions.Timeout:
            return f"Observation: [ERROR] Timed out waiting for '{target_device}' to finish the command."
        except requests.exceptions.ConnectionError:
            return f"Observation: [ERROR] Lost connection to Mobile Bridge server on port {MOBILE_BRIDGE_PORT}."
        except Exception as e:
            return f"Observation: [ERROR] Mobile Bridge Connection Failed -> {e}"

    params: Dict[str, Any] = {}
    for field_name in (
        "query",
        "phone_number",
        "message",
        "sender",
        "box",
        "call_type",
        "limit",
        "include_ongoing",
        "notification_id",
        "path",
        "target",
        "url",
        "provider",
        "duration",
        "filename",
        "widget",
        "title",
        "hint",
        "values",
    ):
        val = mobile_cmd.get(field_name)
        if val is not None and val != "":
            params[field_name] = val

    edit_note = ""
    if raw_action == "send_sms":
        phone_number = str(params.get("phone_number") or "").strip()
        sms_body = str(params.get("message") or "").strip()
        if not phone_number or not sms_body:
            return "Observation: [ERROR] action='send_sms' requires both 'phone_number' and 'message'."
        orig_body_norm = sms_body.replace("\r\n", "\n").replace("\r", "\n").strip()
        confirm_res = request_action_confirmation(
            platform_name="sms",
            to_recipient=phone_number,
            body_text=sms_body,
            subject_text=f"Phone SMS via {target_device}",
        )
        if not confirm_res.get("approved"):
            logger.info(f"SMS to {phone_number} cancelled by user via Agent Panel.")
            return f"Observation: [USER_CANCELLED] User cancelled sending the SMS to {phone_number} from the preview panel. Do NOT retry."
        sms_body = str(confirm_res.get("body", sms_body)).strip()
        params["message"] = sms_body
        if sms_body.replace("\r\n", "\n").replace("\r", "\n").strip() != orig_body_norm:
            edit_note = f" [NOTE: User explicitly edited the body from UI to: '{sms_body}']"

    elif raw_action == "make_call":
        phone_number = str(params.get("phone_number") or "").strip()
        if not phone_number:
            return "Observation: [ERROR] action='make_call' requires 'phone_number'."
        confirm_res = request_action_confirmation(
            platform_name="phone_call",
            to_recipient=phone_number,
            body_text=f"Place a direct phone call to {phone_number} from {target_device}?",
            subject_text=f"Direct Call via {target_device}",
        )
        if not confirm_res.get("approved"):
            logger.info(f"Phone call to {phone_number} cancelled by user via Agent Panel.")
            return f"Observation: [USER_CANCELLED] User cancelled placing the phone call to {phone_number} from the preview panel. Do NOT retry."

    elif raw_action == "record_audio":
        try:
            dur = max(1, min(int(params.get("duration") or 10), 120))
            params["duration"] = dur
            cmd_timeout = max(cmd_timeout, float(dur) + 25.0)
        except (ValueError, TypeError):
            params["duration"] = 10

    logger.info(f"Agent Sending Structured Mobile Action to {target_device}: {raw_action}")
    url = f"{MOBILE_BRIDGE_BASE}/api/structured_action"
    payload = {
        "device_id": target_device,
        "action": raw_action,
        "params": params,
        "timeout": cmd_timeout,
    }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=cmd_timeout + 5.0)
        if response.status_code == 401:
            return "Observation: [ERROR] Mobile Bridge rejected auth token (HTTP 401). Restart Jarvis to resync bridge token."
        if response.status_code == 404:
            return (
                f"Observation: [ERROR] Device '{target_device}' disconnected before '{raw_action}' could run. "
                "Ask the user to check Termux on their phone."
            )
        if response.status_code != 200:
            return f"Observation: [ERROR] Bridge returned HTTP {response.status_code} -> {_extract_http_error(response)}"

        data = response.json()
        if data.get("error"):
            if data.get("error_code") == "timeout":
                return f"Observation: [ERROR] Mobile action '{raw_action}' timed out on '{target_device}' -> {data['error']}"
            return f"Observation: [ERROR] Mobile action '{raw_action}' error -> {data['error']}"

        returncode = data.get("returncode", 0)
        result_output = str(data.get("result") or "").strip()
        if returncode == 127 or ("not found" in result_output.lower() and "termux-" in result_output.lower()):
            return (
                f"Observation: [FAILED] Termux:API binary missing on '{target_device}' for '{raw_action}' -> {result_output}. "
                "User needs 'pkg install termux-api' and the Termux:API Android app (F-Droid) installed."
            )
        if returncode != 0:
            return f"Observation: [FAILED] Mobile action '{raw_action}' exited with code {returncode} -> {result_output}{edit_note}"
        return f"Observation: {result_output if result_output else f'Mobile action {raw_action} completed successfully.'}{edit_note}"
    except requests.exceptions.Timeout:
        return f"Observation: [ERROR] Timed out waiting for '{target_device}' to complete '{raw_action}'."
    except requests.exceptions.ConnectionError:
        return f"Observation: [ERROR] Lost connection to Mobile Bridge server on port {MOBILE_BRIDGE_PORT}."
    except Exception as e:
        return f"Observation: [ERROR] Mobile Bridge Connection Failed -> {e}"


@with_observation
def handle_file_transfer(transfer_cmd: dict) -> str:
    headers = _get_mobile_bridge_headers()
    job_id = str(transfer_cmd.get("job_id") or "").strip()
    cancel_flag = bool(transfer_cmd.get("cancel", False))

    if job_id and not transfer_cmd.get("file_paths"):
        try:
            if cancel_flag:
                resp = requests.post(
                    f"{MOBILE_BRIDGE_BASE}/api/transfer/cancel/{job_id}",
                    headers=headers,
                    timeout=10.0,
                )
                if resp.status_code != 200:
                    return f"Observation: [ERROR] Could not cancel transfer '{job_id}' -> {_extract_http_error(resp)}"
                return f"Observation: Cancellation requested for transfer job '{job_id}'."
            resp = requests.get(
                f"{MOBILE_BRIDGE_BASE}/api/transfer/status/{job_id}",
                headers=headers,
                timeout=10.0,
            )
            if resp.status_code != 200:
                return f"Observation: [ERROR] Transfer job '{job_id}' lookup failed -> {_extract_http_error(resp)}"
            st = resp.json()
            total_mb = round((st.get("total_bytes") or 0) / (1024 ** 2), 1)
            done_mb = round((st.get("transferred_bytes") or 0) / (1024 ** 2), 1)
            err_part = f" | Error: {st.get('error')}" if st.get("error") else ""
            return (
                f"Observation: Transfer Job '{job_id}' | Status: {st.get('status')} | "
                f"Progress: {st.get('percent', 0)}% ({done_mb}/{total_mb} MB) | "
                f"Direction: {st.get('direction')} | Current: {st.get('current_file')} | "
                f"Destination: {st.get('destination')}{err_part}"
            )
        except Exception as e:
            return f"Observation: [ERROR] Failed to check transfer job '{job_id}' -> {e}"

    direction = transfer_cmd.get("direction")
    device_id = transfer_cmd.get("device_id")
    file_paths = transfer_cmd.get("file_paths") or []

    if direction not in ("pc_to_mobile", "mobile_to_pc"):
        return f"Observation: [ERROR] Invalid transfer direction '{direction}'. Use 'pc_to_mobile' or 'mobile_to_pc'."

    if not file_paths:
        return "Observation: [ERROR] No 'file_paths' provided."

    state = _get_mobile_bridge_state()
    if not state.get("online"):
        return (
            f"Observation: [ERROR] {state.get('error', 'Mobile Bridge server is offline.')} "
            f"ACTION_REQUIRED: Tell the user that Mobile Bridge (port {MOBILE_BRIDGE_PORT}) is offline and to check Data/logs/mobile_bridge.log or restart Jarvis. Do NOT retry."
        )

    active_devices = state.get("devices") or []
    if not active_devices:
        return (
            "Observation: [ERROR] No Android device is paired with Mobile Bridge right now. "
            "ACTION_REQUIRED: Ask the user to open Unified Portal (http://127.0.0.1:8000 -> Mobile Bridge) and pair their phone in Termux first. Do NOT retry."
        )

    target_device, dev_err = _resolve_mobile_target_device(device_id, active_devices)
    if dev_err:
        return dev_err

    normalized_paths = []
    for p in file_paths:
        p_clean = str(p).strip()
        low = p_clean.lower()
        if direction == "mobile_to_pc" and low in ("latest_photo", "last_photo", "__latest_photo__"):
            normalized_paths.append("__latest_photo__")
        elif direction == "mobile_to_pc" and low in ("latest_screenshot", "last_screenshot", "screenshot", "__latest_screenshot__"):
            normalized_paths.append("__latest_screenshot__")
        elif direction == "pc_to_mobile":
            normalized_paths.append(os.path.abspath(p_clean.replace("\\", "/")))
        else:
            normalized_paths.append(p_clean)

    if direction == "pc_to_mobile":
        missing = [p for p in normalized_paths if not os.path.isfile(p)]
        if missing:
            return f"Observation: [ERROR] Files not found on PC: {missing}"

    url = f"{MOBILE_BRIDGE_BASE}/api/transfer"
    http_timeout = max(95.0, 35.0 * len(normalized_paths))
    payload = {
        "direction": direction,
        "device_id": target_device,
        "file_paths": normalized_paths,
        "background": bool(transfer_cmd.get("background", False)),
    }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=http_timeout)
        if response.status_code == 401:
            return "Observation: [ERROR] Mobile Bridge rejected auth token (HTTP 401). Restart Jarvis to resync bridge token."
        if response.status_code == 404:
            return f"Observation: [ERROR] Device '{target_device}' disconnected during transfer."
        if response.status_code != 200:
            return f"Observation: [ERROR] Transfer failed (HTTP {response.status_code}) -> {_extract_http_error(response)}"
        data = response.json()
        status = data.get("status")
        if status == "started" and data.get("background"):
            total_bytes = int(data.get("total_bytes") or 0)
            size_label = (
                f"{round(total_bytes / (1024 ** 3), 2)} GB"
                if total_bytes >= (1024 ** 3)
                else f"{round(total_bytes / (1024 ** 2), 1)} MB"
            )
            return (
                f"Observation: Large file transfer started in BACKGROUND (job_id={data.get('job_id')}) | "
                f"Size: {size_label} | Direction: {direction} | Device: {target_device} | "
                f"Destination: {data.get('destination')} | Files: {', '.join(data.get('files') or [])}. "
                "Live progress is visible on the Unified Portal (http://127.0.0.1:8000 -> Mobile Bridge) and Jarvis will announce completion automatically. Call 'complete_task' now."
            )
        if status != "success":
            return f"Observation: [ERROR] Transfer failed -> {data.get('error', data)}"
        transferred_files = data.get("files", [])
        destination = data.get("destination", "")
        return (
            f"Observation: Successfully transferred {len(transferred_files)} file(s) "
            f"({direction}) with {target_device}. Destination: {destination} | Files: {', '.join(transferred_files)}"
        )
    except requests.exceptions.Timeout:
        return f"Observation: [ERROR] File transfer timed out while communicating with '{target_device}'."
    except requests.exceptions.ConnectionError:
        return f"Observation: [ERROR] Lost connection to Mobile Bridge server on port {MOBILE_BRIDGE_PORT}."
    except Exception as e:
        return f"Observation: [ERROR] File Transfer Connection Failed -> {e}"

@with_observation
def handle_email_action(email_action: dict) -> str:
    from tools.Messanger.email_manager import authenticate_gmail
    if not authenticate_gmail(interactive=False):
        return "Observation: Error -> Gmail not connected. ACTION_REQUIRED: User must run 'jarvis login --mail' in a new terminal after closing Jarvis, then restart Jarvis. Do NOT retry this tool."

    action_type = str(email_action.get('action', 'send')).strip().lower()

    if action_type == 'fetch':
        start_date = email_action.get('start_date')
        end_date = email_action.get('end_date')
        query = email_action.get('query')
        max_results = email_action.get('max_results', 50)
        mark_as_read_flag = bool(email_action.get('mark_as_read', False))

        if not start_date:
            return "Error -> 'fetch' action requires 'start_date' (YYYY-MM-DD)."

        logger.info(f"🤖 Agent Fetching Emails | start={start_date} | end={end_date} | query={query}")

        from tools.Messanger.email_manager import fetch_emails_by_date

        fetch_result = fetch_emails_by_date(
            start_date=start_date,
            end_date=end_date,
            query=query,
            max_results=max_results,
            mark_as_read_flag=mark_as_read_flag
        )

        emails = fetch_result.get("emails", [])
        attachments = fetch_result.get("saved_attachments", [])
        date_range = fetch_result.get("date_range", {})

        if not fetch_result.get("success") and not emails:
            return f"Email fetch failed -> {fetch_result.get('error', 'Unknown error')}"

        if not fetch_result.get("success") and emails:
            logger.warning(f"⚠️ Partial fetch failure: {fetch_result.get('error')}. Returning {len(emails)} emails.")

        if not emails:
            return f"No emails found between {date_range.get('start')} and {date_range.get('end')}."

        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        save_dir = os.path.join(base_dir, "Data", "SessionCookies", "FetchedEmails")
        os.makedirs(save_dir, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        save_path = os.path.join(save_dir, f"emails_{timestamp}.json")

        try:
            with open(save_path, "w", encoding="utf-8") as f:
                json.dump(fetch_result, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save fetched emails JSON: {e}")
            save_path = None

        summary_lines = []
        summary_lines.append(f"Total Emails Fetched: {len(emails)}")
        summary_lines.append(f"Date Range: {date_range.get('start')} to {date_range.get('end')}")
        if attachments:
            summary_lines.append(f"Attachments Saved: {len(attachments)}")
        if save_path:
            summary_lines.append(f"Full Data Saved At: {save_path}")
        summary_lines.append("")
        summary_lines.append("Recent 10 Emails Summary:")
        for idx, mail in enumerate(emails[:10], 1):
            summary_lines.append(
                f"{idx}. From: {mail.get('from_name')} <{mail.get('from_email')}> | "
                f"Subject: {mail.get('subject')} | Date: {mail.get('date')}"
            )
        if len(emails) > 10:
            summary_lines.append(f"... and {len(emails) - 10} more (see JSON file).")
        if attachments:
            summary_lines.append("")
            summary_lines.append("Attachment Paths:")
            for att in attachments[:10]:
                summary_lines.append(f"- {att}")
            if len(attachments) > 10:
                summary_lines.append(f"... and {len(attachments) - 10} more.")

        return "\n".join(summary_lines)

    raw_requested_to = email_action.get('to', '').strip()
    if not raw_requested_to: return "Email action missing 'to' parameter."
    requested_to_lower = raw_requested_to.lower()
    subject = email_action.get('subject', 'Update')
    body = email_action.get('body', '')
    file_path_raw = email_action.get('file_path', '')

    contact_book = {}
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    contact_file_path = os.path.join(base_dir, "tools", "Messanger", "contact_book.json")

    try:
        if os.path.exists(contact_file_path):
            with open(contact_file_path, "r", encoding="utf-8") as f:
                contact_book = {k.lower(): v for k, v in json.load(f).items()}
    except Exception as e:
        logger.warning(f"⚠️ Contact book load error: {e}")

    to_address = raw_requested_to if "@" in raw_requested_to else contact_book.get(requested_to_lower, raw_requested_to)
    if "@" not in to_address:
        logger.warning(f"⚠️ Attempted email to invalid address/name: {to_address}")
        return f"Error -> '{raw_requested_to}' contact book mein nahi mila ya valid email nahi hai. User se bolo ki unka exact email address batayein."

    attachment_abs_path = None
    if file_path_raw:
        if os.path.exists(file_path_raw):
            attachment_abs_path = file_path_raw
        else:
            logger.warning(f"⚠️ Email attachment not found: {file_path_raw}")
            return f"Failed to send email. Attachment '{file_path_raw}' not found at the given absolute path."

    orig_subject_norm = str(subject or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    orig_body_norm = str(body or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    confirm_res = request_action_confirmation(
        platform_name="email",
        to_recipient=to_address,
        body_text=body,
        subject_text=subject,
        attachments=[attachment_abs_path] if attachment_abs_path else [],
    )
    if not confirm_res.get("approved"):
        logger.info(f"🛑 Email to {to_address} cancelled by user via Agent Panel.")
        return f"[USER_CANCELLED] User cancelled sending the email to {to_address} from the preview panel. Do NOT retry."

    subject = confirm_res.get("subject", subject)
    body = confirm_res.get("body", body)

    new_subject_norm = str(subject or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    new_body_norm = str(body or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    subject_edited = new_subject_norm != orig_subject_norm
    body_edited = new_body_norm != orig_body_norm

    edit_note = ""
    if subject_edited and body_edited:
        edit_note = f" [NOTE: User explicitly edited the subject from UI to: '{subject}' and the body from UI to: '{body}']"
    elif body_edited:
        edit_note = f" [NOTE: User explicitly edited the body from UI to: '{body}']"
    elif subject_edited:
        edit_note = f" [NOTE: User explicitly edited the subject from UI to: '{subject}']"

    logger.info(f"🤖 Agent Sending Email to: {to_address}")
    if send_email(to_address, subject, body, attachment_abs_path):
        logger.info(f"✅ Email successfully sent to {to_address}")
        return f"Email successfully sent to {to_address}.{edit_note}"
    logger.error(f"❌ send_email returned False for {to_address}. Check SMTP configurations.")
    return f"Failed to send email to {to_address}. Please verify SMTP credentials and internet connection.{edit_note}"

@with_observation
def handle_whatsapp_action(whatsapp_action: dict) -> str:
    action_type = str(whatsapp_action.get('action') or 'send').strip().lower()
    to_name = whatsapp_action.get('to')
    if not to_name:
        return "[ERROR] WhatsApp action missing 'to' parameter."

    if action_type == 'fetch':
        start_date, end_date = whatsapp_action.get('start_date'), whatsapp_action.get('end_date')
        if not start_date or not end_date:
            return "Error -> 'start_date' and 'end_date' are required for fetching chats."
        logger.info(f"🤖 Agent Fetching WhatsApp chat for: {to_name} from {start_date} to {end_date}")
        return fetch_whatsapp_chats(to_name, start_date, end_date)

    from tools.Messanger.whatsapp.whatsapp import _check_whatsapp_ready, _sanitize_phone_number

    ready_err = _check_whatsapp_ready()
    if ready_err:
        return ready_err

    _, num_err = _sanitize_phone_number(to_name)
    if num_err:
        return num_err

    msg_body = whatsapp_action.get('message', '')
    file_path_raw = whatsapp_action.get('file_path', '')
    attachment_abs_path = None
    if file_path_raw:
        if os.path.exists(file_path_raw):
            attachment_abs_path = file_path_raw
        else:
            logger.warning(f"⚠️ WhatsApp attachment not found: {file_path_raw}")
            return f"Failed to send WhatsApp. Attachment '{file_path_raw}' not found at the given absolute path."

    if not str(msg_body or "").strip() and not attachment_abs_path:
        return "[ERROR] Both message text and attachment cannot be empty."

    orig_body_norm = str(msg_body or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    confirm_res = request_action_confirmation(
        platform_name="whatsapp",
        to_recipient=to_name,
        body_text=msg_body,
        attachments=[attachment_abs_path] if attachment_abs_path else [],
    )
    if not confirm_res.get("approved"):
        logger.info(f"🛑 WhatsApp message to {to_name} cancelled by user via Agent Panel.")
        return f"[USER_CANCELLED] User cancelled sending the WhatsApp message to {to_name} from the preview panel. Do NOT retry."

    msg_body = confirm_res.get("body", msg_body)
    new_body_norm = str(msg_body or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    edit_note = ""
    if new_body_norm != orig_body_norm:
        edit_note = f" [NOTE: User explicitly edited the body from UI to: '{msg_body}']"

    logger.info(f"🤖 Agent Sending WhatsApp to: {to_name}")
    wa_result = send_whatsapp_message(to_name, msg_body, attachment_abs_path)
    wa_result_str = str(wa_result).strip()
    wa_failed = (
        wa_result_str.startswith(("[ERROR]", "[FAILED]"))
        or wa_result_str.startswith("Error ->")
        or wa_result_str.startswith("Observation: Error")
    )
    if wa_failed:
        logger.error(f"❌ WhatsApp message failed: {wa_result_str}")
    else:
        logger.info(f"✅ WhatsApp result: {wa_result_str}")
    return f"{wa_result_str}{edit_note}"

@with_observation
def handle_telegram_action(telegram_action: dict) -> str:
    action_type = str(telegram_action.get('action') or 'send').strip().lower()
    to_name = telegram_action.get('to')
    if not to_name:
        return "[ERROR] Telegram action missing 'to' parameter."

    if action_type == 'fetch':
        start_date, end_date = telegram_action.get('start_date'), telegram_action.get('end_date')
        if not start_date or not end_date:
            return "Error -> 'start_date' and 'end_date' are required for fetching chats."
        logger.info(f"🤖 Agent Fetching Telegram chat for: {to_name} from {start_date} to {end_date}")
        return fetch_telegram_chats(to_name, start_date, end_date)

    from tools.Messanger.telegram import _check_telegram_ready

    ready_err = _check_telegram_ready()
    if ready_err:
        return ready_err

    msg_body = telegram_action.get('message', '')
    raw_file_paths = telegram_action.get('file_paths')
    if isinstance(raw_file_paths, str):
        file_paths = [raw_file_paths] if raw_file_paths.strip() else []
    elif isinstance(raw_file_paths, list):
        file_paths = [p for p in raw_file_paths if p]
    else:
        file_paths = []

    missing_files = [p for p in file_paths if not os.path.exists(p)]
    if missing_files:
        logger.warning(f"⚠️ Telegram attachment(s) not found: {missing_files}")
        return f"Error -> Attachment file(s) not found: {', '.join(missing_files)}. Provide valid absolute paths."

    if not str(msg_body or "").strip() and not file_paths:
        return "[ERROR] Both message and attachments cannot be empty."

    orig_body_norm = str(msg_body or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    confirm_res = request_action_confirmation(
        platform_name="telegram",
        to_recipient=to_name,
        body_text=msg_body,
        attachments=file_paths,
    )
    if not confirm_res.get("approved"):
        logger.info(f"🛑 Telegram message to {to_name} cancelled by user via Agent Panel.")
        return f"[USER_CANCELLED] User cancelled sending the Telegram message to {to_name} from the preview panel. Do NOT retry."

    msg_body = confirm_res.get("body", msg_body)
    new_body_norm = str(msg_body or "").replace("\r\n", "\n").replace("\r", "\n").strip()

    edit_note = ""
    if new_body_norm != orig_body_norm:
        edit_note = f" [NOTE: User explicitly edited the body from UI to: '{msg_body}']"

    logger.info(f"🤖 Agent Sending Telegram to: {to_name}")
    tg_result = send_telegram_message(to_name, msg_body, file_paths)
    tg_result_str = str(tg_result).strip()
    tg_failed = (
        tg_result_str.startswith(("[ERROR]", "[FAILED]"))
        or tg_result_str.startswith("Error ->")
        or tg_result_str.startswith("Observation: Error")
    )
    if tg_failed:
        logger.error(f"❌ Telegram message failed: {tg_result_str}")
    else:
        logger.info(f"✅ Telegram result: {tg_result_str}")
    return f"{tg_result_str}{edit_note}"

@with_observation
def handle_system_controller(system_ctrl: dict) -> str:
    sys_observations = []
    any_success = False
    any_failure = False

    apps_to_open = system_ctrl.get('apps_to_open')
    if apps_to_open and isinstance(apps_to_open, list):
        try:
            opened = open_any_app(apps_to_open)
            if opened:
                any_success = True
                sys_observations.append(f"Opened Apps: {', '.join(opened)}")
                logger.info(f"✅ System Controller opened apps: {opened}")
            else:
                any_failure = True
                sys_observations.append(f"Failed to open apps: {', '.join(apps_to_open)}")
                logger.warning(f"⚠️ System Controller failed to open apps: {apps_to_open}")
        except Exception as e:
            any_failure = True
            logger.error(f"❌ App open error: {e}")
            sys_observations.append(f"App open error: {e}")

    apps_to_close = system_ctrl.get('apps_to_close')
    if apps_to_close and isinstance(apps_to_close, list):
        try:
            close_rep = close_any_app_detailed(apps_to_close)
            closed = close_rep.get("closed") or []
            pending_save = close_rep.get("pending_save") or []
            not_running = close_rep.get("not_running") or []
            if closed:
                any_success = True
                sys_observations.append(f"Closed Apps: {', '.join(closed)}")
                logger.info(f"✅ System Controller closed apps: {closed}")
            if pending_save:
                any_success = True
                sys_observations.append(f"Close requested for {', '.join(pending_save)}, waiting on unsaved changes dialog")
                logger.info(f"ℹ️ System Controller pending save prompt: {pending_save}")
            if not closed and not pending_save:
                any_failure = True
                target_list = not_running if not_running else apps_to_close
                sys_observations.append(f"Failed to close apps: {', '.join(target_list)}")
                logger.warning(f"⚠️ System Controller failed to close apps: {target_list}")
        except Exception as e:
            any_failure = True
            logger.error(f"❌ App close error: {e}")
            sys_observations.append(f"App close error: {e}")

    urls_to_open = system_ctrl.get('urls_to_open')
    if urls_to_open and isinstance(urls_to_open, list):
        opened_msgs, failed_msgs = open_urls_batch(urls_to_open)

        if opened_msgs:
            any_success = True
            sys_observations.append(f"Opened URLs: {' | '.join(opened_msgs)}")
            logger.info(f"✅ System Controller opened URLs: {opened_msgs}")

        if failed_msgs:
            any_failure = True
            sys_observations.append(f"Failed URLs: {' | '.join(failed_msgs)}")
            logger.error(f"❌ System Controller URL failures: {failed_msgs}")

    youtube_query = system_ctrl.get('youtube_play')
    if youtube_query and isinstance(youtube_query, str) and youtube_query.strip():
        try:
            logger.info(f"🤖 Agent playing YouTube: {youtube_query}")
            pywhatkit.playonyt(youtube_query)
            any_success = True
            sys_observations.append(f"Playing on YouTube: '{youtube_query}'")
        except Exception as e:
            any_failure = True
            logger.error(f"❌ YouTube playback error: {e}")
            sys_observations.append(f"YouTube error: {e}")

    vol_dict = system_ctrl.get('volume') if isinstance(system_ctrl.get('volume'), dict) else {}
    vol_action_raw = system_ctrl.get('volume_action') or vol_dict.get('action')
    vol_val = system_ctrl.get('volume_value')
    if vol_val is None:
        vol_val = vol_dict.get('value')
    if vol_val is None:
        vol_val = 10
    if vol_action_raw:
        vol_action = str(vol_action_raw).strip().lower()
        try:
            if vol_action == 'mute':
                msg = SystemController.set_speaker_mute(True)
            elif vol_action == 'unmute':
                msg = SystemController.set_speaker_mute(False)
            else:
                relative = vol_action in ('increase', 'decrease')
                val_int = int(vol_val)
                if vol_action == 'decrease':
                    val_int = -abs(val_int)
                msg = SystemController.change_volume(val_int, relative)
            if "error ->" in str(msg).lower():
                any_failure = True
            else:
                any_success = True
            sys_observations.append(msg)
            logger.info(f"✅ System Controller Volume: {msg}")
        except Exception as e:
            any_failure = True
            logger.error(f"❌ Volume change error: {e}")
            sys_observations.append(f"Volume error: {e}")

    br_dict = system_ctrl.get('brightness') if isinstance(system_ctrl.get('brightness'), dict) else {}
    br_action_raw = system_ctrl.get('brightness_action') or br_dict.get('action')
    br_val = system_ctrl.get('brightness_value')
    if br_val is None:
        br_val = br_dict.get('value')
    if br_val is None:
        br_val = 10
    if br_action_raw:
        br_action = str(br_action_raw).strip().lower()
        try:
            relative = br_action in ('increase', 'decrease')
            val_int = int(br_val)
            if br_action == 'decrease':
                val_int = -abs(val_int)
            msg = SystemController.change_brightness(val_int, relative)
            if "error ->" in str(msg).lower():
                any_failure = True
            else:
                any_success = True
            sys_observations.append(msg)
            logger.info(f"✅ System Controller Brightness: {msg}")
        except Exception as e:
            any_failure = True
            logger.error(f"❌ Brightness change error: {e}")
            sys_observations.append(f"Brightness error: {e}")

    system_action = system_ctrl.get('system_action')
    if system_action:
        if system_action == 'screenshot':
            custom_filename = system_ctrl.get('screenshot_filename') or f"jarvis_screenshot_{int(time.time())}.png"
            temp_dir = tempfile.gettempdir()
            expected_path = os.path.join(temp_dir, custom_filename)
            msg = SystemController.capture_screenshot(filename=custom_filename, save_dir=temp_dir)
            if "error" in str(msg).lower():
                any_failure = True
                sys_observations.append(msg)
            else:
                any_success = True
                sys_observations.append(f"{msg} | ScreenshotPath: {expected_path}. Screenshot taken successfully.")
        elif system_action == 'lock':
            msg = SystemController.lock_pc()
            if "error ->" in str(msg).lower():
                any_failure = True
            else:
                any_success = True
            sys_observations.append(msg)
        elif system_action == 'sleep':
            msg = SystemController.sleep_pc()
            if "error ->" in str(msg).lower():
                any_failure = True
            else:
                any_success = True
            sys_observations.append(msg)

    if not sys_observations:
        return "Error -> System controller called but no valid parameters provided."
    if any_failure and not any_success:
        return "Error -> " + " | ".join(sys_observations)
    return "System Actions Completed -> " + " | ".join(sys_observations)

@with_observation
def handle_image_command_action(image_cmd: dict) -> str:
    action = image_cmd.get('action', 'generate')
    prompt = image_cmd.get('prompt', '')
    filename = image_cmd.get('filename', 'agent_image')
    target_file = image_cmd.get('target_file')

    if not prompt: return "Image action missing prompt."
    logger.info(f"🤖 Agent executing image {action}: {prompt}")
    result_path = handle_image_command(action, prompt, filename, target_file)

    if isinstance(result_path, str) and result_path.startswith("Observation: Error"):
        logger.error(f"❌ Image {action} failed: {result_path[:200]}")
        return result_path
    if result_path:
        logger.info(f"✅ Image {action} successful: {result_path}")
        return f"Image successfully {action}d at absolute path: {result_path}."
    logger.error(f"❌ Image {action} failed. returned None.")
    return f"Image {action} failed. API might be down or rejected the prompt."

@with_observation
def handle_deep_research(deep_research_cmd: dict) -> str:
    topic = deep_research_cmd.get('topic', '')
    if not topic: return "Deep research called without 'topic' parameter."
    logger.info(f"🤖 Agent initiating Deep Research on: {topic}")
    result = deep_research_as_tool(topic)
    logger.info(f"✅ Deep Research completed for: {topic}")
    return result

@with_observation
def handle_calendar_action(calendar_cmd: dict) -> str:
    action = calendar_cmd.get('action')
    if not action: return "Calendar action missing 'action' parameter."
    logger.info(f"🤖 Agent executing Calendar Action: {action}")
    if action == 'create':
        start, end = calendar_cmd.get('start_time'), calendar_cmd.get('end_time')
        if not start or not end: return "Error -> 'create' action requires start_time and end_time."
        return create_event(calendar_cmd.get('summary', 'Reminder'), start, end, calendar_cmd.get('description', ''))
    if action == 'check': return check_events(calendar_cmd.get('start_time'), calendar_cmd.get('end_time'))
    if action == 'delete': return delete_event(calendar_cmd.get('event_id'), calendar_cmd.get('summary_query'))
    return f"Unknown calendar action '{action}'."

def handle_file_operations(file_ops: dict):
    try:
        logger.info("🤖 Agent executing File Operation")
        if not isinstance(file_ops, dict):
            return "Observation: [ERROR] file_operations arguments must be a JSON object."
        action = file_ops.get("action")
        res = None
        if action == "repo_map":
            res = file_editor.get_repo_map(file_path=file_ops.get("file_path"))
        elif action == "view":
            fp, fps = file_ops.get("file_path"), file_ops.get("file_paths")
            if not fp and not fps:
                return "Observation: [ERROR] Either 'file_path' or 'file_paths' must be provided for view."
            res = file_editor.view(
                file_path=os.path.abspath(fp.replace("\\", "/")) if fp else None,
                file_paths=[os.path.abspath(p.replace("\\", "/")) for p in fps if p] if fps else None,
                start_line=_safe_int(file_ops.get("start_line")),
                end_line=_safe_int(file_ops.get("end_line"))
            )
        elif action == "replace_block":
            fp, sb, rb = file_ops.get("file_path"), file_ops.get("search_block"), file_ops.get("replace_block")
            if not fp:
                return "Observation: [ERROR] Missing 'file_path' for replace_block."
            if not sb or rb is None:
                return "Observation: [ERROR] Missing 'search_block' or 'replace_block' for replace_block action."
            res = file_editor.replace_block(os.path.abspath(fp.replace("\\", "/")), str(sb), str(rb))
        elif action == "create":
            fp, content, files = file_ops.get("file_path"), file_ops.get("content", ""), file_ops.get("files")
            if not fp and not files:
                return "Observation: [ERROR] Either 'file_path' or 'files' must be provided for create."
            if files:
                for item in files:
                    if isinstance(item, dict) and "file_path" in item:
                        item["file_path"] = os.path.abspath(item["file_path"].replace("\\", "/"))
            res = file_editor.create(
                file_path=os.path.abspath(fp.replace("\\", "/")) if fp else None,
                content=content,
                files=files
            )
        else:
            hint = ""
            if action is None and (file_ops.get("files") or file_ops.get("content") or file_ops.get("file_path")):
                hint = (
                    "\n\n[EXACT SIGNAL FROM EXECUTOR — NO HALLUCINATION]: You sent file content but "
                    "the 'action' field is MISSING from the tool arguments. The incoming JSON was "
                    "truncated by the LLM server before the 'action' key could be generated. "
                    "THIS IS SERVER-SIDE TRUNCATION, not a missing parameter.\n"
                    "FIX: Reduce your next tool call payload to < 2500 chars. Create ONE file per step."
                )
            return f"Observation: [ERROR] Unknown file action '{action}'. Supported: repo_map, view, replace_block, create.{hint}"

        if isinstance(res, dict) and res.get("type") == "image_payload":
            obs_txt = str(res.get("observation") or "").strip()
            if obs_txt and not obs_txt.startswith("Observation:"):
                res = dict(res)
                res["observation"] = f"Observation: {obs_txt}"
            return res

        text_res = str(res)
        return text_res if text_res.startswith("Observation:") else f"Observation: {text_res}"
    except Exception as e:
        logger.error(
            f"❌ Tool execution failed in handle_file_operations: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        return f"Observation: [ERROR] Tool runtime crash: {str(e)}"

@with_observation
def handle_clipboard_action(clipboard_cmd: dict) -> str:
    action_type = str(clipboard_cmd.get('action') or '').strip().lower()
    if action_type == 'read':
        logger.info("🤖 Agent executing Clipboard: READ")
        res = read_clipboard()
        if isinstance(res, str) and res.startswith("Observation:"):
            return res
        return f"Clipboard currently contains this text -> {res}" if res else "Clipboard is empty right now."
    if action_type == 'write':
        content_to_write = clipboard_cmd.get('content', '')
        if not content_to_write:
            return "[ERROR] Missing 'content' to write to clipboard."
        logger.info("🤖 Agent executing Clipboard: WRITE")
        res = write_clipboard(content_to_write)
        if isinstance(res, str) and res.startswith("Observation:"):
            return res
        if res:
            return f"Successfully copied text to clipboard. (Length: {len(content_to_write)} characters)."
        logger.error("❌ Failed to write to clipboard via OS.")
        return "[ERROR] Failed to write text to OS clipboard."
    return f"[ERROR] Unknown clipboard action '{action_type}'. Use 'read' or 'write'."

@with_observation
def handle_ask_user(ask_cmd: dict) -> str:
    global _TOTAL_CONFIRM_WAIT_SECONDS
    question = str(ask_cmd.get('question', '')).strip()
    placeholder = str(ask_cmd.get('placeholder', '')).strip()
    if not question:
        return "[ERROR] 'ask_user' missing required 'question' parameter."
    if is_shutdown():
        return "[USER_CANCELLED] Shutdown in progress."

    logger.info(f"🤖 Agent asking user via InputPopup: {question}")
    with _CONFIRM_LOCK:
        wait_start = time.time()
        try:
            from core.main.HotKeyManager import ask_user_via_popup
            user_reply = ask_user_via_popup(question=question, placeholder=placeholder)
        finally:
            waited = time.time() - wait_start
            with _CONFIRM_WAIT_LOCK:
                _TOTAL_CONFIRM_WAIT_SECONDS += waited

    if user_reply and user_reply.strip():
        clean_reply = user_reply.strip()
        logger.info(f"✅ User answered ask_user prompt ({len(clean_reply)} chars)")
        return f"User answered your question ('{question}') -> {clean_reply}"

    logger.info("🛑 User closed/cancelled the ask_user InputPopup without answering.")
    return (
        f"[USER_CANCELLED] User closed the input popup without answering ('{question}'). "
        "Do NOT call 'ask_user' again for this same question; either proceed with safe defaults or finish via 'complete_task'."
    )

def handle_screen_canvas_action(canvas_cmd: dict):
    try:
        if not isinstance(canvas_cmd, dict):
            return "Observation: [ERROR] screen_canvas arguments must be a JSON object."
        action = str(canvas_cmd.get("action") or "draw").strip().lower()
        logger.info(f"🎨 Agent executing Screen Canvas: {action}")
        res = handle_screen_canvas(canvas_cmd)
        if isinstance(res, dict):
            if res.get("type") == "image_payload":
                return res
            text = str(res.get("observation") or res.get("summary") or "Screen canvas updated.")
            return text if text.startswith("Observation:") else f"Observation: {text}"
        text = str(res)
        return text if text.startswith("Observation:") else f"Observation: {text}"
    except Exception as e:
        logger.error(
            f"❌ Tool execution failed in handle_screen_canvas_action: {e}\n{traceback.format_exc()}",
            extra={"ui_shown": True},
        )
        return f"Observation: [ERROR] Tool runtime crash: {str(e)}"


TOOL_REGISTRY = {
    'search_actions': handle_search_actions,
    'execute_terminal_command': handle_terminal_command,
    'run_python_code': handle_python_code,
    'email_action': handle_email_action,
    'whatsapp_action': handle_whatsapp_action,
    'telegram_action': handle_telegram_action,
    'system_controller': handle_system_controller,
    'image_command': handle_image_command_action,
    'deep_research': handle_deep_research,
    'calendar_action': handle_calendar_action,
    'file_operations': handle_file_operations,
    'clipboard_action': handle_clipboard_action,
    'gui_controller': handle_gui_controller,
    'screen_canvas': handle_screen_canvas_action,
    'mobile_action': handle_mobile_action,
    'file_transfer_action': handle_file_transfer,
    'ask_user': handle_ask_user
}

def _is_mcp_tool(tool_name):
    return isinstance(tool_name, str) and tool_name.startswith("mcp__")


def _dispatch_mcp(tool_name, arguments):
    from core.mcp.MCPManager import mcp_manager
    return mcp_manager.call_tool_from_full_name(tool_name, arguments)


def execute_single_tool_sync(action_dict: Dict[str, any]) -> str:
    for tool_name, handler_func in TOOL_REGISTRY.items():
        if tool_data := action_dict.get(tool_name):
            if isinstance(tool_data, dict):
                return handler_func(tool_data)
    for tool_name, tool_data in action_dict.items():
        if _is_mcp_tool(tool_name) and isinstance(tool_data, dict):
            try:
                return _dispatch_mcp(tool_name, tool_data)
            except Exception as e:
                return f"Observation: [ERROR] [MCP] dispatch failed: {e}"
    return "Observation: No valid action executed or tool not found in registry."

from concurrent.futures import as_completed

def execute_tools_parallel(action_dict: Dict[str, any], on_tool_start=None, on_tool_done=None):
    observations = []
    non_gui_images = []
    latest_gui_images = []

    raw_calls = action_dict.get("_ordered_tool_calls")
    ordered_calls = []
    if isinstance(raw_calls, list) and raw_calls:
        for item in raw_calls:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                t_name, t_data = item
                if isinstance(t_data, dict) and (t_name in TOOL_REGISTRY or _is_mcp_tool(t_name)):
                    ordered_calls.append((t_name, t_data))
    else:
        for tool_name, tool_data in action_dict.items():
            if not isinstance(tool_data, dict):
                continue
            if tool_name in TOOL_REGISTRY or _is_mcp_tool(tool_name):
                ordered_calls.append((tool_name, tool_data))

    if not ordered_calls:
        return "Observation: No valid action executed."

    def run_tool(t_name, t_data):
        started = time.perf_counter()
        if callable(on_tool_start):
            try:
                on_tool_start(t_name)
            except Exception:
                pass
        try:
            if _is_mcp_tool(t_name):
                try:
                    res = _dispatch_mcp(t_name, t_data)
                except Exception as e:
                    res = f"Observation: [ERROR] [MCP] dispatch failed: {e}"
            else:
                handler = TOOL_REGISTRY.get(t_name)
                if handler:
                    res = handler(t_data)
                else:
                    res = "Tool not found in registry."
        except Exception as e:
            logger.error(
                f"❌ Tool execution crashed in {t_name}: {e}\n{traceback.format_exc()}",
                extra={"ui_shown": True},
            )
            res = f"Observation: [ERROR] Tool runtime crash: {e}"
        elapsed = time.perf_counter() - started
        if callable(on_tool_done):
            try:
                on_tool_done(t_name, res, elapsed)
            except Exception:
                pass
        if isinstance(res, dict):
            return t_name, res
        return t_name, f"[{t_name} Result]:\n{res}"

    def _collect_result(t_name, result):
        nonlocal latest_gui_images
        if isinstance(result, dict) and result.get("type") == "image_payload":
            img_data = result.get("data") or []
            if t_name == "gui_controller":
                latest_gui_images = list(img_data)
            else:
                non_gui_images.extend(img_data)
            obs_text = str(result.get("observation") or "").strip()
            if obs_text:
                observations.append(obs_text)
        else:
            observations.append(str(result))

    non_gui_calls = [(n, d) for (n, d) in ordered_calls if n not in ("gui_controller", "screen_canvas")]
    visual_calls = [(n, d) for (n, d) in ordered_calls if n in ("gui_controller", "screen_canvas")]

    if non_gui_calls:
        if len(non_gui_calls) == 1:
            t_name, t_data = non_gui_calls[0]
            try:
                res_name, res_val = run_tool(t_name, t_data)
                _collect_result(res_name, res_val)
            except Exception as e:
                observations.append(f"Observation Error: {e}")
        else:
            with ThreadPoolExecutor(max_workers=min(5, len(non_gui_calls))) as executor:
                futures = [executor.submit(run_tool, n, d) for (n, d) in non_gui_calls]
                for future in futures:
                    try:
                        res_name, res_val = future.result()
                        _collect_result(res_name, res_val)
                    except Exception as e:
                        observations.append(f"Observation Error: {e}")

    if visual_calls:
        had_sys_ctrl = any(n == "system_controller" for n, _ in non_gui_calls)
        slept_for_sys = False
        for idx, (t_name, t_data) in enumerate(visual_calls):
            if t_name == "gui_controller":
                if had_sys_ctrl and not slept_for_sys:
                    time.sleep(0.85)
                    slept_for_sys = True
                try:
                    sub_data = dict(t_data)
                    next_is_gui = (idx + 1 < len(visual_calls)) and (visual_calls[idx + 1][0] == "gui_controller")
                    if next_is_gui and "auto_observe" not in sub_data:
                        sub_data["auto_observe"] = False
                    res_name, res_val = run_tool(t_name, sub_data)
                    _collect_result(res_name, res_val)
                    if isinstance(res_val, str):
                        head_slice = res_val[:220]
                        if "[GUI_ABORTED]" in head_slice or "[USER_CANCELLED]" in head_slice:
                            break
                        if "Observation: Error" in head_slice or "[SAFETY_BRAKE]" in head_slice:
                            break
                except Exception as e:
                    observations.append(f"Observation Error: {e}")
                    break
            else:
                try:
                    res_name, res_val = run_tool(t_name, t_data)
                    _collect_result(res_name, res_val)
                except Exception as e:
                    observations.append(f"Observation Error: {e}")

    combined_images = non_gui_images + latest_gui_images
    if combined_images:
        merged_obs = (
            "\n\n".join(observations)
            if observations
            else "Observation: [Media Loaded Inline] -> Images ready for inspection."
        )
        return {
            "type": "image_payload",
            "data": combined_images,
            "observation": merged_obs,
        }

    if not observations:
        return "Observation: No valid action executed."

    return "\n\n".join(observations)


def execute_tool_calls_batch(tool_calls: List[Dict[str, Any]], on_tool_start=None, on_tool_done=None) -> List[Dict[str, Any]]:
    if not tool_calls:
        return []

    indexed_calls = []
    for idx, tc in enumerate(tool_calls):
        if not isinstance(tc, dict):
            continue
        call_id = str(tc.get("id") or f"call_{idx}")
        t_name = str(tc.get("name") or "").strip()
        t_data = tc.get("arguments")
        if not isinstance(t_data, dict):
            t_data = {}
        indexed_calls.append((idx, call_id, t_name, t_data))

    if not indexed_calls:
        return []

    results_by_idx: Dict[int, Dict[str, Any]] = {}

    def _run_one(idx: int, call_id: str, t_name: str, t_data: dict) -> Dict[str, Any]:
        started = time.perf_counter()
        if callable(on_tool_start):
            try:
                on_tool_start(t_name)
            except Exception:
                pass
        try:
            if _is_mcp_tool(t_name):
                try:
                    res = _dispatch_mcp(t_name, t_data)
                except Exception as e:
                    res = f"Observation: [ERROR] [MCP] dispatch failed: {e}"
            else:
                handler = TOOL_REGISTRY.get(t_name)
                if handler:
                    res = handler(t_data)
                else:
                    res = f"Observation: [ERROR] Tool '{t_name}' not found in registry."
        except Exception as e:
            logger.error(
                f"❌ Tool execution crashed in {t_name}: {e}\n{traceback.format_exc()}",
                extra={"ui_shown": True},
            )
            res = f"Observation: [ERROR] Tool runtime crash: {e}"

        elapsed = time.perf_counter() - started
        if callable(on_tool_done):
            try:
                on_tool_done(t_name, res, elapsed)
            except Exception:
                pass

        images = []
        if isinstance(res, dict) and res.get("type") == "image_payload":
            images = list(res.get("data") or [])
            obs_text = str(res.get("observation") or "Observation: [Media Loaded Inline] -> Images ready for inspection.").strip()
        else:
            obs_text = str(res if res is not None else "Observation: Empty result.").strip()

        return {
            "id": call_id,
            "name": t_name,
            "observation": obs_text,
            "images": images,
            "raw_result": res,
            "duration_s": elapsed,
        }

    non_visual = [item for item in indexed_calls if item[2] not in ("gui_controller", "screen_canvas")]
    visual = [item for item in indexed_calls if item[2] in ("gui_controller", "screen_canvas")]

    if non_visual:
        if len(non_visual) == 1:
            idx, cid, tn, td = non_visual[0]
            results_by_idx[idx] = _run_one(idx, cid, tn, td)
        else:
            with ThreadPoolExecutor(max_workers=min(5, len(non_visual))) as pool:
                future_map = {
                    pool.submit(_run_one, idx, cid, tn, td): (idx, cid, tn)
                    for idx, cid, tn, td in non_visual
                }
                for fut in as_completed(future_map):
                    idx, cid, tn = future_map[fut]
                    try:
                        results_by_idx[idx] = fut.result()
                    except Exception as e:
                        results_by_idx[idx] = {
                            "id": cid,
                            "name": tn,
                            "observation": f"Observation: [ERROR] Parallel tool error: {e}",
                            "images": [],
                            "raw_result": None,
                            "duration_s": 0.0,
                        }

    if visual:
        had_sys_ctrl = any(tn == "system_controller" for _, _, tn, _ in non_visual)
        slept_for_sys = False
        abort_reason = None

        for v_pos, (idx, cid, tn, td) in enumerate(visual):
            if abort_reason is not None:
                results_by_idx[idx] = {
                    "id": cid,
                    "name": tn,
                    "observation": f"Observation: Skipped '{tn}' because an earlier visual action stopped ({abort_reason}).",
                    "images": [],
                    "raw_result": None,
                    "duration_s": 0.0,
                }
                continue

            if tn == "gui_controller":
                if had_sys_ctrl and not slept_for_sys:
                    time.sleep(0.85)
                    slept_for_sys = True
                sub_data = dict(td)
                next_is_gui = (v_pos + 1 < len(visual)) and (visual[v_pos + 1][2] == "gui_controller")
                if next_is_gui and "auto_observe" not in sub_data:
                    sub_data["auto_observe"] = False
                res_entry = _run_one(idx, cid, tn, sub_data)
                results_by_idx[idx] = res_entry
                head_slice = res_entry["observation"][:220]
                if "[GUI_ABORTED]" in head_slice or "[USER_CANCELLED]" in head_slice:
                    abort_reason = "user aborted"
                elif "[SAFETY_BRAKE]" in head_slice:
                    abort_reason = "safety brake triggered"
                elif "Observation: Error" in head_slice:
                    abort_reason = "GUI error"
            else:
                results_by_idx[idx] = _run_one(idx, cid, tn, td)

    return [results_by_idx[idx] for idx, _, _, _ in indexed_calls if idx in results_by_idx]
