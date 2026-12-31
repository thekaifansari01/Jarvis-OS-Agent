import os
import sys
import time
import socket
import subprocess
import platform
import logging
import threading
import urllib.request
from dotenv import load_dotenv
from core.utils.ProcessManager import proc_manager
from core.utils.shutdown import is_shutdown
from core.voice.stt_status import exit_stt_popup
from core.ui.terminalUi import terminal_ui
from core.main.TelegramRemoteBot import (
    start_telegram_remote_listener,
    stop_telegram_remote_listener,
    is_telegram_remote_running
)

load_dotenv()

_panel_process = None
_stt_popup_process = None
_baileys_process = None
_mobile_bridge_process = None
_mobile_bridge_start_time = 0.0
_mobile_bridge_unhealthy_since = 0.0
_rag_engine_initialized = False
_rag_dashboard_active = False
_rag_engine_init_started = False
_telegram_remote_init_started = False
_portal_process = None
_portal_lock = threading.Lock()


def _get_base_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _build_subprocess_env() -> dict:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["JARVIS_DISABLE_FILE_LOG"] = "1"
    env["JARVIS_PLAIN_CONSOLE"] = "1"
    return env


def _open_service_log(filename: str, max_bytes: int = 2 * 1024 * 1024):
    try:
        log_dir = os.path.join(_get_base_dir(), "Data", "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, filename)
        if os.path.exists(log_path):
            try:
                if os.path.getsize(log_path) >= max_bytes:
                    os.replace(log_path, f"{log_path}.1")
            except (PermissionError, OSError):
                pass
        return open(log_path, "a", encoding="utf-8", errors="replace")
    except Exception:
        return None


def _spawn_with_log(cmd, log_filename: str, cwd: str = None, use_python_env: bool = True):
    creation_flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
    log_fp = _open_service_log(log_filename)
    out_stream = log_fp if log_fp is not None else subprocess.DEVNULL
    kwargs = {
        "stdout": out_stream,
        "stderr": out_stream,
        "creationflags": creation_flags,
    }
    if cwd:
        kwargs["cwd"] = cwd
    if use_python_env:
        kwargs["env"] = _build_subprocess_env()
    try:
        return proc_manager.spawn(cmd, **kwargs)
    finally:
        if log_fp is not None:
            try:
                log_fp.close()
            except Exception:
                pass


def start_agent_panel():
    global _panel_process
    stop_agent_panel()
    terminal_ui.set_service_status("agent_panel", "starting", "launching")
    try:
        base_dir = _get_base_dir()
        panel_module_file = os.path.join(base_dir, "core", "ui", "AgentPanel", "AgentPanel.py")
        if not os.path.exists(panel_module_file):
            logging.warning(f"AgentPanel.py not found at {panel_module_file} — skipping start.")
            terminal_ui.set_service_status("agent_panel", "skipped", "missing")
            return
        _panel_process = _spawn_with_log(
            [sys.executable, "-m", "core.ui.AgentPanel.AgentPanel"],
            "agent_panel.log",
            cwd=base_dir,
            use_python_env=True,
        )
        logging.info("Agent panel started successfully (module mode).")
        terminal_ui.set_service_status("agent_panel", "ready", "active")
    except Exception as e:
        logging.error(f"Agent panel start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("agent_panel", "failed", "start error")


def stop_agent_panel():
    global _panel_process
    if _panel_process:
        try:
            proc_manager.kill_process_tree(_panel_process.pid)
            _panel_process.wait(timeout=2)
            logging.info("Agent panel stopped successfully.")
        except Exception as e:
            logging.error(f"Error stopping Agent panel: {e}")
        _panel_process = None


def is_agent_panel_running() -> bool:
    global _panel_process
    if _panel_process is None:
        return False
    return _panel_process.poll() is None


def start_stt_popup():
    global _stt_popup_process
    try:
        from core.voice import stt
        if not getattr(stt.engine, "mic_available", False):
            logging.info("Mic not available — skipping STT popup.")
            terminal_ui.set_service_status("stt_popup", "skipped", "standby")
            return
    except Exception as e:
        logging.warning(f"Could not verify mic status, skipping STT popup: {e}")
        terminal_ui.set_service_status("stt_popup", "skipped", "standby")
        return

    stop_stt_popup()
    terminal_ui.set_service_status("stt_popup", "starting", "launching")
    try:
        base_dir = _get_base_dir()
        popup_script = os.path.join(base_dir, "core", "ui", "SttPopup", "SttPopup.py")
        if os.path.exists(popup_script):
            _stt_popup_process = _spawn_with_log(
                [sys.executable, popup_script],
                "stt_popup.log",
                cwd=base_dir,
                use_python_env=True,
            )
            logging.info("STT popup started successfully.")
            terminal_ui.set_service_status("stt_popup", "ready", "active")
        else:
            logging.warning("SttPopup.py not found. Skipping STT popup.")
            terminal_ui.set_service_status("stt_popup", "skipped", "missing")
    except Exception as e:
        logging.error(f"STT popup start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("stt_popup", "failed", "start error")


def stop_stt_popup():
    global _stt_popup_process
    try:
        exit_stt_popup()
    except Exception:
        pass
    if _stt_popup_process:
        try:
            proc_manager.kill_process_tree(_stt_popup_process.pid)
            _stt_popup_process.wait(timeout=2)
            logging.info("STT popup stopped successfully.")
        except Exception as e:
            logging.error(f"Error stopping STT popup: {e}")
        _stt_popup_process = None


def is_stt_popup_running() -> bool:
    global _stt_popup_process
    if _stt_popup_process is None:
        return False
    return _stt_popup_process.poll() is None


def start_baileys_server():
    global _baileys_process
    stop_baileys_server()
    try:
        base_dir = _get_base_dir()
        baileys_dir = os.path.join(base_dir, "tools", "Messanger", "whatsapp", "BaileysServer")
        script_path = os.path.join(baileys_dir, "baileys_service.js")
        session_creds_path = os.path.join(base_dir, "Data", "SessionCookies", "auth_info_baileys", "creds.json")
        if os.path.exists(script_path):
            if not os.path.exists(session_creds_path):
                logging.info("WhatsApp not logged in. Skipping server start.")
                terminal_ui.set_service_status("baileys", "skipped", "not logged in")
                return
            terminal_ui.set_service_status("baileys", "starting", "connecting")
            _baileys_process = _spawn_with_log(
                ["node", script_path],
                "baileys.log",
                cwd=baileys_dir,
                use_python_env=False,
            )
            logging.info("Baileys server started successfully.")
            terminal_ui.set_service_status("baileys", "ready", "connected")
        else:
            terminal_ui.set_service_status("baileys", "skipped", "missing")
    except Exception as e:
        logging.error(f"Baileys server start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("baileys", "failed", "start error")


def stop_baileys_server():
    global _baileys_process
    if _baileys_process:
        try:
            proc_manager.kill_process_tree(_baileys_process.pid)
            _baileys_process.wait(timeout=2)
            logging.info("Baileys server stopped successfully.")
        except Exception as e:
            logging.error(f"Error stopping Baileys server: {e}")
        _baileys_process = None


def is_baileys_running() -> bool:
    global _baileys_process
    if _baileys_process is None:
        return False
    return _baileys_process.poll() is None


def start_mobile_bridge():
    global _mobile_bridge_process, _mobile_bridge_start_time, _mobile_bridge_unhealthy_since
    stop_mobile_bridge()
    terminal_ui.set_service_status("mobile_bridge", "starting", "launching")
    try:
        base_dir = _get_base_dir()
        bridge_script = os.path.join(base_dir, "tools", "MobileBridge", "server.py")
        if os.path.exists(bridge_script):
            _mobile_bridge_process = _spawn_with_log(
                [sys.executable, bridge_script],
                "mobile_bridge.log",
                cwd=base_dir,
                use_python_env=True,
            )
            _mobile_bridge_start_time = time.time()
            _mobile_bridge_unhealthy_since = 0.0
            logging.info("Mobile Bridge server started successfully.")
            terminal_ui.set_service_status("mobile_bridge", "ready", ":8090")
        else:
            logging.warning(f"Mobile Bridge script not found at {bridge_script}")
            terminal_ui.set_service_status("mobile_bridge", "skipped", "missing")
    except Exception as e:
        logging.error(f"Mobile Bridge server start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("mobile_bridge", "failed", "start error")


def stop_mobile_bridge():
    global _mobile_bridge_process, _mobile_bridge_start_time, _mobile_bridge_unhealthy_since
    if _mobile_bridge_process:
        try:
            proc_manager.kill_process_tree(_mobile_bridge_process.pid)
            _mobile_bridge_process.wait(timeout=2)
            logging.info("Mobile Bridge server stopped successfully.")
        except Exception as e:
            logging.error(f"Error stopping Mobile Bridge server: {e}")
        _mobile_bridge_process = None
        _mobile_bridge_start_time = 0.0
        _mobile_bridge_unhealthy_since = 0.0
    try:
        state_file = os.path.join(_get_base_dir(), "Data", "SessionCookies", "connected_devices.json")
        if os.path.exists(state_file):
            with open(state_file, "w", encoding="utf-8") as f:
                f.write("[]")
    except Exception:
        pass


def is_mobile_bridge_running() -> bool:
    global _mobile_bridge_process, _mobile_bridge_start_time, _mobile_bridge_unhealthy_since
    if _mobile_bridge_process is None or _mobile_bridge_process.poll() is not None:
        _mobile_bridge_unhealthy_since = 0.0
        return False
    now = time.time()
    if now - _mobile_bridge_start_time < 35.0:
        return True
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://127.0.0.1:8090/api/health", timeout=3.5) as resp:
            if 200 <= resp.status < 400:
                _mobile_bridge_unhealthy_since = 0.0
                return True
    except Exception:
        pass
    if _mobile_bridge_unhealthy_since == 0.0:
        _mobile_bridge_unhealthy_since = now
        return True
    return (now - _mobile_bridge_unhealthy_since) < 18.0


def start_unified_portal():
    global _portal_process
    if is_shutdown():
        return
    if not _portal_lock.acquire(blocking=False):
        return
    try:
        if is_unified_portal_running():
            return

        stop_unified_portal()

        rag_port = None
        deadline = time.time() + 20.0
        while time.time() < deadline:
            if is_shutdown():
                return
            try:
                from core.brain.Indexer.dashboard import get_dashboard_port
                p = get_dashboard_port()
                if p:
                    rag_port = p
                    break
            except Exception:
                pass
            time.sleep(0.5)

        if is_shutdown():
            return

        if not rag_port:
            logging.warning("Unified portal: RAG dashboard port unavailable — skipping start.")
            terminal_ui.set_service_status("unified_portal", "skipped", "rag unavailable")
            return

        mobile_port = 8090
        terminal_ui.set_service_status("unified_portal", "starting", "binding :8000")

        try:
            base_dir = _get_base_dir()
            portal_module_file = os.path.join(base_dir, "core", "ui", "UnifiedPortal", "portal.py")
            if not os.path.exists(portal_module_file):
                logging.warning(f"Unified portal: portal.py not found at {portal_module_file}")
                terminal_ui.set_service_status("unified_portal", "skipped", "missing")
                return

            if is_shutdown():
                return

            _portal_process = _spawn_with_log(
                [
                    sys.executable, "-m", "core.ui.UnifiedPortal.portal",
                    "--rag-port", str(rag_port),
                    "--mobile-port", str(mobile_port),
                    "--portal-port", "8000",
                ],
                "portal.log",
                cwd=base_dir,
                use_python_env=True,
            )
            logging.info(f"Unified portal started at http://127.0.0.1:8000 (RAG: {rag_port}, Mobile: {mobile_port})")
            terminal_ui.set_portal_url("http://127.0.0.1:8000")
            terminal_ui.set_service_status("unified_portal", "ready", "http://127.0.0.1:8000")
        except Exception as e:
            logging.error(f"Unified portal start failed: {e}", extra={"ui_shown": True})
            terminal_ui.set_service_status("unified_portal", "failed", "start error")
    finally:
        _portal_lock.release()


def stop_unified_portal():
    global _portal_process
    if _portal_process:
        try:
            proc_manager.kill_process_tree(_portal_process.pid)
            _portal_process.wait(timeout=2)
            logging.info("Unified portal stopped successfully.")
        except Exception as e:
            logging.error(f"Error stopping Unified portal: {e}")
        _portal_process = None


def is_unified_portal_running() -> bool:
    global _portal_process
    if _portal_process is None:
        return False
    if _portal_process.poll() is not None:
        return False
    try:
        with socket.create_connection(("127.0.0.1", 8000), timeout=1.5):
            return True
    except Exception:
        return _portal_process.poll() is None


def start_rag_engine():
    global _rag_engine_init_started, _rag_engine_initialized
    if is_shutdown():
        return
    terminal_ui.set_service_status("rag_engine", "starting", "indexing")
    try:
        from core.brain.RagEngine import rag_engine
        if is_shutdown():
            return
        _rag_engine_initialized = True
        logging.info("RAG Engine initialized successfully.")
        terminal_ui.set_service_status("rag_engine", "ready", "loaded")
        start_indexer_dashboard()
        start_unified_portal()
        if not is_shutdown():
            _rag_engine_init_started = True
    except Exception as e:
        _rag_engine_init_started = False
        _rag_engine_initialized = False
        logging.error(f"RAG Engine initialization failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("rag_engine", "failed", "init error")
        terminal_ui.set_service_status("indexer", "skipped", "rag offline")
        terminal_ui.set_service_status("unified_portal", "skipped", "rag offline")


def stop_rag_engine():
    global _rag_engine_initialized, _rag_engine_init_started
    stop_indexer_dashboard()
    if _rag_engine_initialized:
        try:
            from core.brain.RagEngine import rag_engine
            rag_engine.shutdown()
        except Exception as e:
            logging.error(f"RAG Engine stop error: {e}")
        finally:
            _rag_engine_initialized = False
            _rag_engine_init_started = False
            logging.info("RAG Engine stopped successfully.")


def start_indexer_dashboard():
    global _rag_dashboard_active
    terminal_ui.set_service_status("indexer", "starting", "starting")
    try:
        from core.brain.Indexer.dashboard import start_dashboard, is_dashboard_running
        if is_dashboard_running():
            _rag_dashboard_active = True
            logging.info("Indexer Dashboard already running.")
            terminal_ui.set_service_status("indexer", "ready", "active")
            return
        port = start_dashboard()
        if port:
            _rag_dashboard_active = True
            logging.info(f"Indexer Dashboard started at http://127.0.0.1:{port}")
            terminal_ui.set_service_status("indexer", "ready", f":{port}")
        else:
            logging.warning("Indexer Dashboard failed to start.")
            terminal_ui.set_service_status("indexer", "failed", "start failed")
    except ImportError as e:
        logging.warning(f"Indexer Dashboard not available (missing dependency): {e}")
        terminal_ui.set_service_status("indexer", "skipped", "missing dep")
    except Exception as e:
        logging.error(f"Indexer Dashboard start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("indexer", "failed", "start error")


def stop_indexer_dashboard():
    global _rag_dashboard_active
    if not _rag_dashboard_active:
        return
    try:
        from core.brain.Indexer.dashboard import stop_dashboard
        stop_dashboard()
        logging.info("Indexer Dashboard stopped successfully.")
    except Exception as e:
        logging.error(f"Indexer Dashboard stop failed: {e}")
    finally:
        _rag_dashboard_active = False


def is_indexer_dashboard_running() -> bool:
    try:
        from core.brain.Indexer.dashboard import is_dashboard_running
        return is_dashboard_running()
    except Exception:
        return False


def is_rag_engine_init_started() -> bool:
    return _rag_engine_init_started


def is_telegram_remote_init_started() -> bool:
    return _telegram_remote_init_started


def is_stt_mic_available() -> bool:
    try:
        from core.voice import stt
        return bool(getattr(stt.engine, "mic_available", False))
    except Exception:
        return False


def start_telegram_remote_service():
    global _telegram_remote_init_started
    _telegram_remote_init_started = True
    try:
        session_dir = os.path.join(_get_base_dir(), "Data", "SessionCookies")
        token_file = os.path.join(session_dir, "telegram_bot_token.enc")
        if not os.path.exists(token_file):
            terminal_ui.set_service_status("telegram", "skipped", "not configured")
            return
        if is_telegram_remote_running():
            terminal_ui.set_service_status("telegram", "ready", "active")
            return
        terminal_ui.set_service_status("telegram", "starting", "connecting")
        if start_telegram_remote_listener():
            logging.info("Telegram Remote Bot Service started successfully.")
            terminal_ui.set_service_status("telegram", "ready", "active")
        else:
            terminal_ui.set_service_status("telegram", "failed", "start failed")
    except Exception as e:
        logging.error(f"Telegram Remote Bot Service start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("telegram", "failed", "start error")


def stop_telegram_remote_service():
    global _telegram_remote_init_started
    _telegram_remote_init_started = False
    try:
        stop_telegram_remote_listener()
    except Exception as e:
        logging.error(f"Error stopping Telegram Remote Bot Service: {e}")


def is_telegram_remote_service_running() -> bool:
    return is_telegram_remote_running()


def start_mcp_service():
    try:
        from core.mcp.MCPManager import mcp_manager
        mcp_manager.start()
    except Exception as e:
        logging.error(f"MCP service start failed: {e}", extra={"ui_shown": True})
        terminal_ui.set_service_status("mcp", "failed", "start error")


def recover_mcp_service():
    def _run_recovery():
        try:
            from core.mcp.MCPManager import mcp_manager
            mcp_manager.recover()
        except Exception as e:
            logging.error(f"MCP service recovery failed: {e}", extra={"ui_shown": True})

    threading.Thread(target=_run_recovery, daemon=True, name="MCPRecovery").start()


def stop_mcp_service():
    try:
        from core.mcp.MCPManager import mcp_manager
        mcp_manager.stop()
    except Exception as e:
        logging.error(f"MCP service stop failed: {e}")


def has_mcp_servers() -> bool:
    try:
        from core.mcp.MCPManager import mcp_manager
        return mcp_manager.has_configured_servers()
    except Exception:
        return False


def is_mcp_enabled() -> bool:
    try:
        from core.mcp.MCPManager import mcp_manager
        return mcp_manager.is_enabled()
    except Exception:
        return False


def is_mcp_running() -> bool:
    try:
        from core.mcp.MCPManager import mcp_manager
        return mcp_manager.is_alive()
    except Exception:
        return True


def is_mcp_ready() -> bool:
    try:
        from core.mcp.MCPManager import mcp_manager
        return mcp_manager.is_ready()
    except Exception:
        return True


def recover_after_sleep():
    if is_shutdown():
        return
    base_dir = _get_base_dir()
    try:
        if has_mcp_servers():
            recover_mcp_service()
    except Exception as e:
        logging.warning(f"MCP sleep recovery skipped: {e}")

    try:
        creds_path = os.path.join(base_dir, "Data", "SessionCookies", "auth_info_baileys", "creds.json")
        if os.path.exists(creds_path) and not is_baileys_running():
            start_baileys_server()
    except Exception as e:
        logging.warning(f"Baileys sleep recovery skipped: {e}")

    try:
        token_path = os.path.join(base_dir, "Data", "SessionCookies", "telegram_bot_token.enc")
        if os.path.exists(token_path) and not is_telegram_remote_service_running():
            start_telegram_remote_service()
    except Exception as e:
        logging.warning(f"Telegram remote sleep recovery skipped: {e}")


def stop_all_services():
    logging.info("Initiating shutdown of all background services.")
    stop_tasks = [
        stop_unified_portal,
        stop_agent_panel,
        stop_stt_popup,
        stop_baileys_server,
        stop_mobile_bridge,
        stop_telegram_remote_service,
        stop_rag_engine,
        stop_mcp_service
    ]
    threads = []
    for task in stop_tasks:
        t = threading.Thread(target=task, daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=2.5)