import time
import logging
import threading
import os
import platform
from core.ui.terminalUi import terminal_ui
from core.utils.shutdown import is_shutdown
from core.main.BackgroundServices import (
    start_agent_panel,
    start_baileys_server,
    start_stt_popup,
    start_telegram_remote_service,
    start_indexer_dashboard,
    start_mobile_bridge,
    recover_mcp_service,
    start_unified_portal,
    is_agent_panel_running,
    is_baileys_running,
    is_stt_popup_running,
    is_telegram_remote_service_running,
    is_indexer_dashboard_running,
    is_mobile_bridge_running,
    is_unified_portal_running,
    is_rag_engine_init_started,
    is_telegram_remote_init_started,
    is_stt_mic_available,
    is_mcp_running,
    is_mcp_ready,
    has_mcp_servers
)

class ServiceWatchdog:
    def __init__(self, check_interval=5, max_retries=3, cooldown=15):
        self.check_interval = check_interval
        self.max_retries = max_retries
        self.cooldown = cooldown
        self._is_running = False
        self._stop_event = threading.Event()
        self._thread = None
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self._creds_path = os.path.join(base_dir, "Data", "SessionCookies", "auth_info_baileys", "creds.json")
        self._telegram_token_path = os.path.join(base_dir, "Data", "SessionCookies", "telegram_bot_token.enc")
        self._skip_log_times = {}
        self.services = {
            "agent_panel": {
                "is_running_check": is_agent_panel_running,
                "start_func": start_agent_panel,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": lambda: True
            },
            "baileys": {
                "is_running_check": is_baileys_running,
                "start_func": start_baileys_server,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": lambda: os.path.exists(self._creds_path)
            },
            "stt_popup": {
                "is_running_check": is_stt_popup_running,
                "start_func": start_stt_popup,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": is_stt_mic_available
            },
            "mobile_bridge": {
                "is_running_check": is_mobile_bridge_running,
                "start_func": start_mobile_bridge,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": lambda: True
            },
            "telegram_remote": {
                "is_running_check": is_telegram_remote_service_running,
                "start_func": start_telegram_remote_service,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": lambda: os.path.exists(self._telegram_token_path),
                "ready_check": is_telegram_remote_init_started
            },
            "indexer_dashboard": {
                "is_running_check": is_indexer_dashboard_running,
                "start_func": start_indexer_dashboard,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": lambda: True,
                "ready_check": is_rag_engine_init_started
            },
            "mcp_manager": {
                "is_running_check": is_mcp_running,
                "start_func": recover_mcp_service,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": has_mcp_servers,
                "ready_check": is_mcp_ready
            },
            "unified_portal": {
                "is_running_check": is_unified_portal_running,
                "start_func": start_unified_portal,
                "retries": 0,
                "last_restart": 0,
                "next_retry_time": 0,
                "has_creds": lambda: is_indexer_dashboard_running() and is_mobile_bridge_running(),
                "ready_check": is_rag_engine_init_started
            }
        }

    def start(self):
        if self._is_running:
            return
        self._is_running = True
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
        logging.info("Service Watchdog started.")

    def stop(self):
        self._is_running = False
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        logging.info("Service Watchdog stopped.")

    def _monitor_loop(self):
        if self._stop_event.wait(timeout=10) or is_shutdown():
            return
        while self._is_running and not self._stop_event.is_set() and not is_shutdown():
            current_time = time.time()
            for service_name, service_data in self.services.items():
                if not self._is_running or self._stop_event.is_set() or is_shutdown():
                    break
                if current_time < service_data["next_retry_time"]:
                    continue
                if current_time - service_data["last_restart"] < self.cooldown:
                    continue
                ready_check = service_data.get("ready_check")
                if ready_check and not ready_check():
                    continue
                try:
                    if not service_data["has_creds"]():
                        last_log = self._skip_log_times.get(service_name, 0)
                        if current_time - last_log > 60:
                            self._skip_log_times[service_name] = current_time
                        continue
                    is_active = service_data["is_running_check"]()
                    if not self._is_running or self._stop_event.is_set() or is_shutdown():
                        break
                    if not is_active:
                        if service_data["retries"] >= self.max_retries:
                            logging.warning(
                                f"Watchdog: {service_name} failed {self.max_retries} times. Backing off for 120 seconds.",
                                extra={"ui_shown": True},
                            )
                            terminal_ui.show_notice(
                                "Watchdog",
                                f"{service_name} failed {self.max_retries}x — backing off 120s",
                                level="error",
                            )
                            service_data["next_retry_time"] = current_time + 120
                            service_data["retries"] = 0
                            continue
                        logging.warning(
                            f"Watchdog: {service_name} is down. Restarting ({service_data['retries'] + 1}/{self.max_retries}).",
                            extra={"ui_shown": True},
                        )
                        terminal_ui.show_notice(
                            "Watchdog",
                            f"{service_name} is down — restarting ({service_data['retries'] + 1}/{self.max_retries})",
                            level="warning",
                        )
                        service_data["start_func"]()
                        service_data["retries"] += 1
                        service_data["last_restart"] = current_time
                    else:
                        if current_time - service_data["last_restart"] > (self.cooldown * 2):
                            service_data["retries"] = 0
                except Exception as e:
                    logging.error(f"Watchdog error monitoring {service_name}: {e}")
            if self._stop_event.wait(timeout=self.check_interval):
                break

watchdog_instance = ServiceWatchdog()

def start_watchdog():
    watchdog_instance.start()

def stop_watchdog():
    watchdog_instance.stop()