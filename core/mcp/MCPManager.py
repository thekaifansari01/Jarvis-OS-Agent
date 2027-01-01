from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import json
import os
import re
import threading
import time

from core.logger.logger import logger


class MCPManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self._bridge = None
        self._clients = {}
        self._tool_declarations = []
        self._servers_config = {}
        self._enabled = False
        self._started = False
        self._syncing = False
        self._package_available = False
        self._init_thread = None
        self._watcher_thread = None
        self._stop_event = threading.Event()
        self._init_done_event = threading.Event()
        self._last_sig = None

    @staticmethod
    def get_config_path():
        base_dir = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        return os.path.join(base_dir, "Data", "mcp_servers.json")

    @classmethod
    def _get_config_signature(cls):
        path = cls.get_config_path()
        try:
            if os.path.exists(path):
                st = os.stat(path)
                return (st.st_mtime_ns, st.st_size)
        except Exception:
            pass
        return None

    @classmethod
    def ensure_config_file(cls):
        path = cls.get_config_path()
        if os.path.exists(path):
            return False
        try:
            cls.save_raw_config({"mcpServers": {}})
            logger.info(f"MCP: created default config file at {path}")
            return True
        except Exception as e:
            logger.warning(f"MCP: could not create default config file at {path}: {e}")
            return False

    @classmethod
    def load_raw_config(cls):
        path = cls.get_config_path()
        if not os.path.exists(path):
            cls.ensure_config_file()
        if not os.path.exists(path):
            return {"mcpServers": {}}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"mcpServers": {}}
            if not isinstance(data.get("mcpServers"), dict):
                data["mcpServers"] = {}
            return data
        except Exception as e:
            raise RuntimeError(f"Failed to read {path}: {e}")

    @classmethod
    def save_raw_config(cls, data):
        path = cls.get_config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)

    @staticmethod
    def _extract_active_servers(config_dict):
        raw_servers = config_dict.get("mcpServers") if isinstance(config_dict, dict) else None
        if not isinstance(raw_servers, dict):
            return {}
        active = {}
        for name, cfg in raw_servers.items():
            if not isinstance(cfg, dict):
                continue
            if cfg.get("disabled") is True or cfg.get("enabled") is False:
                continue
            active[name] = copy.deepcopy(cfg)
        return active

    @staticmethod
    def _is_mcp_package_available():
        try:
            import mcp
            _ = mcp
            return True
        except ImportError:
            return False

    @staticmethod
    def _update_ui_status(status, detail=""):
        try:
            from core.ui.terminalUi import terminal_ui
            terminal_ui.set_service_status("mcp", status, detail)
        except Exception:
            pass

    @staticmethod
    def _format_ready_detail(client_count, total_configured, total_decls):
        tool_word = "tool" if total_decls == 1 else "tools"
        if total_configured > client_count:
            return f"{client_count}/{total_configured} servers · {total_decls} {tool_word}"
        srv_word = "server" if client_count == 1 else "servers"
        return f"{client_count} {srv_word} · {total_decls} {tool_word}"

    def _publish_runtime_ui_status(self):
        with self._lock:
            total_configured = len(self._servers_config)
            client_count = sum(1 for c in self._clients.values() if c.is_connected())
            total_decls = len(self._tool_declarations)
        if total_configured == 0:
            self._update_ui_status("skipped", "standby")
        elif client_count > 0:
            self._update_ui_status(
                "ready",
                self._format_ready_detail(client_count, total_configured, total_decls),
            )
        else:
            self._update_ui_status("failed", f"0/{total_configured} servers connected")

    def _ensure_watcher_running(self):
        with self._lock:
            if not self._started or self._stop_event.is_set():
                return
            if self._watcher_thread is not None and self._watcher_thread.is_alive():
                return
            self._watcher_thread = threading.Thread(
                target=self._watch_loop,
                daemon=True,
                name="MCPWatcher",
            )
            self._watcher_thread.start()

    def start(self):
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stop_event.clear()
            self._init_done_event.clear()

        if not self._is_mcp_package_available():
            logger.warning("MCP: 'mcp' package not installed. Run 'pip install mcp'.")
            with self._lock:
                self._package_available = False
                self._started = False
                self._enabled = False
                self._syncing = False
                self._init_done_event.set()
            self._update_ui_status("skipped", "mcp not installed")
            return

        with self._lock:
            self._package_available = True

        self.ensure_config_file()
        self._last_sig = self._get_config_signature()
        load_state = self._load_config_and_validate()

        if load_state == "active":
            with self._lock:
                srv_count = len(self._servers_config)
                self._syncing = True
            self._update_ui_status("starting", f"connecting {srv_count} server(s)")
            self._init_thread = threading.Thread(
                target=self._init_servers,
                daemon=True,
                name="MCPInit",
            )
            self._init_thread.start()
        elif load_state == "invalid":
            self._init_done_event.set()
            self._update_ui_status("failed", "invalid config")
        else:
            self._init_done_event.set()
            self._update_ui_status("skipped", "standby")

        self._ensure_watcher_running()

    def _load_config_and_validate(self):
        config_path = self.get_config_path()

        if not os.path.exists(config_path):
            logger.info("MCP: config not found, standing by for hot-reload.")
            with self._lock:
                self._servers_config = {}
                self._enabled = False
            return "empty"

        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except Exception as e:
            logger.error(f"MCP: config read failed: {e}")
            with self._lock:
                self._servers_config = {}
                self._enabled = False
            return "invalid"

        active_servers = self._extract_active_servers(config)
        if not active_servers:
            logger.info("MCP: no active servers configured, standing by for hot-reload.")
            with self._lock:
                self._servers_config = {}
                self._enabled = False
            return "empty"

        with self._lock:
            self._servers_config = active_servers
            self._enabled = True
        return "active"

    def _ensure_bridge(self):
        with self._lock:
            if self._bridge is not None and self._bridge.is_started():
                return self._bridge

        from core.mcp.AsyncBridge import AsyncBridge

        bridge = AsyncBridge()
        bridge.start()
        with self._lock:
            self._bridge = bridge
        return bridge

    def _connect_single_server(self, name, cfg, bridge):
        from core.mcp.MCPClient import MCPClient
        from core.mcp.ToolBridge import clear_server_tool_routes, convert_mcp_tools

        client = MCPClient(name, cfg, bridge)
        client.connect()
        clear_server_tool_routes(name)
        decls = convert_mcp_tools(name, client.tools)
        safe_prefix = f"mcp__{re.sub(r'[^a-zA-Z0-9_-]', '_', str(name).strip())}__"

        with self._lock:
            old_client = self._clients.get(name)
            self._clients[name] = client
            self._tool_declarations = [
                d
                for d in self._tool_declarations
                if not getattr(d, "name", "").startswith(safe_prefix)
            ]
            self._tool_declarations.extend(decls)
            self._enabled = True

        if old_client is not None and old_client is not client:
            try:
                old_client.close()
            except Exception:
                pass

        logger.info(f"MCP: server '{name}' connected ({len(decls)} tools).")
        return name, len(decls)

    def _disconnect_single_server(self, name):
        from core.mcp.ToolBridge import clear_server_tool_routes

        with self._lock:
            client = self._clients.pop(name, None)

        removed_routes = clear_server_tool_routes(name)
        safe_prefix = f"mcp__{re.sub(r'[^a-zA-Z0-9_-]', '_', str(name).strip())}__"

        with self._lock:
            self._tool_declarations = [
                d
                for d in self._tool_declarations
                if getattr(d, "name", "") not in removed_routes
                and not getattr(d, "name", "").startswith(safe_prefix)
            ]
            if not self._clients:
                self._enabled = False

        if client is not None:
            try:
                client.close()
            except Exception:
                pass
            logger.info(f"MCP: server '{name}' disconnected and unloaded.")

    def _init_servers(self, servers_config=None):
        with self._sync_lock:
            with self._lock:
                self._syncing = True
            try:
                if servers_config is None:
                    with self._lock:
                        servers_config = copy.deepcopy(self._servers_config)
                if not servers_config:
                    with self._lock:
                        self._enabled = False
                    self._update_ui_status("skipped", "standby")
                    return

                try:
                    from core.mcp.ToolBridge import clear_tool_routes
                    clear_tool_routes()
                except Exception as e:
                    logger.error(f"MCP: ToolBridge import failed: {e}")
                    with self._lock:
                        self._enabled = False
                    self._update_ui_status("failed", "tool bridge error")
                    return

                try:
                    bridge = self._ensure_bridge()
                except Exception as e:
                    logger.error(f"MCP: bridge start failed: {e}")
                    with self._lock:
                        self._enabled = False
                    self._update_ui_status("failed", "bridge error")
                    return

                max_workers = min(max(len(servers_config), 1), 6)
                with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="MCPConnect") as pool:
                    future_map = {
                        pool.submit(self._connect_single_server, name, cfg, bridge): name
                        for name, cfg in servers_config.items()
                    }
                    for fut in as_completed(future_map):
                        srv_name = future_map[fut]
                        try:
                            fut.result()
                        except Exception as e:
                            logger.error(f"MCP: server '{srv_name}' connect failed: {e}")

                with self._lock:
                    client_count = sum(1 for c in self._clients.values() if c.is_connected())
                    total_decls = len(self._tool_declarations)
                    self._enabled = client_count > 0

                if client_count > 0:
                    logger.info(
                        f"MCP: ready with {total_decls} tools from {client_count} servers."
                    )
                else:
                    logger.warning("MCP: no servers connected successfully.")

                self._publish_runtime_ui_status()
            finally:
                with self._lock:
                    self._syncing = False
                self._init_done_event.set()

    def _watch_loop(self):
        self._init_done_event.wait()
        while not self._stop_event.wait(timeout=2.0):
            if not self._started:
                break
            try:
                config_path = self.get_config_path()
                if not os.path.exists(config_path):
                    time.sleep(0.15)
                    if not os.path.exists(config_path):
                        logger.warning("MCP: Data/mcp_servers.json missing — recreating default config.")
                        self.ensure_config_file()
                        self._last_sig = self._get_config_signature()
                        self._sync_servers_from_disk()
                        continue

                current_sig = self._get_config_signature()
                if current_sig != self._last_sig:
                    time.sleep(0.15)
                    self._last_sig = self._get_config_signature()
                    self._sync_servers_from_disk()
            except Exception as e:
                logger.error(f"MCP hot-reload error: {e}")

    def _sync_servers_from_disk(self):
        with self._sync_lock:
            if not self._started:
                return

            config_path = self.get_config_path()
            if not os.path.exists(config_path):
                self.ensure_config_file()
                new_active = {}
            else:
                try:
                    with open(config_path, "r", encoding="utf-8") as f:
                        raw_cfg = json.load(f)
                    new_active = self._extract_active_servers(raw_cfg)
                except Exception as e:
                    logger.error(f"MCP hot-reload: failed to parse config: {e}")
                    return

            with self._lock:
                old_active = copy.deepcopy(self._servers_config)
                current_clients = dict(self._clients)

            all_known = set(old_active.keys()) | set(current_clients.keys())
            to_remove = [name for name in all_known if name not in new_active]
            to_add = [name for name in new_active if name not in all_known]
            to_restart = [
                name
                for name in new_active
                if name in all_known and old_active.get(name) != new_active.get(name)
            ]
            to_retry = [
                name
                for name in new_active
                if name not in to_add
                and name not in to_restart
                and (name not in current_clients or not current_clients[name].is_connected())
            ]

            if not to_remove and not to_add and not to_restart and not to_retry:
                with self._lock:
                    self._servers_config = copy.deepcopy(new_active)
                return

            with self._lock:
                self._syncing = True
            try:
                logger.info(
                    f"MCP (Hot-Reload): change detected | add={to_add} | remove={to_remove} | update={to_restart} | retry={to_retry}"
                )

                for name in to_remove + to_restart + to_retry:
                    self._disconnect_single_server(name)

                with self._lock:
                    self._servers_config = copy.deepcopy(new_active)

                connect_targets = to_add + to_restart + to_retry
                if connect_targets:
                    try:
                        bridge = self._ensure_bridge()
                    except Exception as e:
                        logger.error(f"MCP (Hot-Reload): bridge start failed: {e}")
                        self._publish_runtime_ui_status()
                        return

                    max_workers = min(max(len(connect_targets), 1), 6)
                    with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="MCPHotReload") as pool:
                        future_map = {
                            pool.submit(
                                self._connect_single_server,
                                name,
                                new_active[name],
                                bridge,
                            ): name
                            for name in connect_targets
                        }
                        for fut in as_completed(future_map):
                            srv_name = future_map[fut]
                            try:
                                fut.result()
                            except Exception as e:
                                logger.error(f"MCP (Hot-Reload): server '{srv_name}' failed: {e}")

                with self._lock:
                    client_count = sum(1 for c in self._clients.values() if c.is_connected())
                    total_decls = len(self._tool_declarations)
                    self._enabled = client_count > 0

                self._publish_runtime_ui_status()
                logger.info(
                    f"MCP (Hot-Reload): sync complete ({total_decls} tools active across {client_count} servers)."
                )
            finally:
                with self._lock:
                    self._syncing = False

    def recover(self):
        with self._lock:
            started = self._started
            pkg_ok = self._package_available

        if not started:
            self.start()
            return

        if not pkg_ok:
            return

        self._ensure_watcher_running()

        if not self._sync_lock.acquire(blocking=False):
            return

        try:
            with self._lock:
                self._syncing = True
                servers_config = copy.deepcopy(self._servers_config)
                bridge_alive = self._bridge is not None and self._bridge.is_started()
                current_clients = dict(self._clients)

            if not servers_config:
                return

            if not bridge_alive:
                down_servers = list(servers_config.keys())
            else:
                down_servers = [
                    name
                    for name in servers_config
                    if name not in current_clients or not current_clients[name].is_connected()
                ]

            if not down_servers:
                return

            logger.info(f"MCP (Recovery): reconnecting down server(s): {down_servers}")

            for name in down_servers:
                self._disconnect_single_server(name)

            try:
                bridge = self._ensure_bridge()
            except Exception as e:
                logger.error(f"MCP (Recovery): bridge restart failed: {e}")
                self._publish_runtime_ui_status()
                return

            max_workers = min(max(len(down_servers), 1), 6)
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="MCPRecover") as pool:
                future_map = {
                    pool.submit(
                        self._connect_single_server,
                        name,
                        servers_config[name],
                        bridge,
                    ): name
                    for name in down_servers
                }
                for fut in as_completed(future_map):
                    srv_name = future_map[fut]
                    try:
                        fut.result()
                    except Exception as e:
                        logger.error(f"MCP (Recovery): server '{srv_name}' failed: {e}")

            with self._lock:
                client_count = sum(1 for c in self._clients.values() if c.is_connected())
                self._enabled = client_count > 0

            self._publish_runtime_ui_status()
        finally:
            with self._lock:
                self._syncing = False
            self._sync_lock.release()

    def has_configured_servers(self):
        with self._lock:
            return bool(self._package_available and self._started and self._servers_config)

    def is_enabled(self):
        with self._lock:
            return bool(self._enabled)

    def is_alive(self):
        with self._lock:
            if not self._started or not self._package_available:
                return True
            if self._syncing:
                return True
            if self._init_thread is not None and self._init_thread.is_alive():
                return True
            if self._watcher_thread is None or not self._watcher_thread.is_alive():
                return False
            if not self._servers_config:
                return True
            if self._bridge is None or not self._bridge.is_started():
                return False
            configured_names = list(self._servers_config.keys())
            clients_snapshot = dict(self._clients)

        for name in configured_names:
            client = clients_snapshot.get(name)
            if client is None or not client.is_connected():
                return False
        return True

    def is_ready(self):
        with self._lock:
            if not self._started or not self._package_available:
                return True
            if self._syncing:
                return False
            thread = self._init_thread
        if thread is not None and thread.is_alive():
            return False
        return True

    def get_tool_declarations(self):
        with self._lock:
            has_cfg = bool(self._servers_config)
            has_decls = bool(self._tool_declarations)
        if has_cfg and not has_decls and not self._init_done_event.is_set():
            self._init_done_event.wait(timeout=8.0)
        with self._lock:
            return sorted(
                list(self._tool_declarations),
                key=lambda d: str(getattr(d, "name", "")),
            )

    def get_prompt_summary(self):
        decls = self.get_tool_declarations()
        if not decls:
            return ""
        server_counts = {}
        for d in decls:
            t_name = str(getattr(d, "name", "") or "")
            parts = t_name.split("__", 2)
            srv = parts[1] if len(parts) == 3 and parts[0] == "mcp" else "external"
            server_counts[srv] = server_counts.get(srv, 0) + 1
        summary_items = [
            f"{srv} ({cnt} tools, prefix 'mcp__{srv}__')"
            for srv, cnt in sorted(server_counts.items())
        ]
        return (
            "<connected_mcp_servers>\n"
            f"Active external MCP servers: {', '.join(summary_items)}.\n"
            "Full tool schemas are loaded natively in your tool definitions. "
            "Treat MCP tools as an isolated external environment separate from the user's visible desktop apps/browser — "
            "use them for headless data extraction, research, or their dedicated external domain, and do not mix them mid-task with desktop 'gui_controller' on the same workflow.\n"
            "</connected_mcp_servers>"
        )

    def get_router_hint(self):
        with self._lock:
            server_names = list(self._clients.keys())
            configured_names = list(self._servers_config.keys())
            decls = list(self._tool_declarations)
        all_names = list(dict.fromkeys(server_names + configured_names))
        if not all_names and not decls:
            return ""
        tool_names = [getattr(d, "name", "") for d in decls[:40] if getattr(d, "name", "")]
        if tool_names:
            return (
                f"Connected external MCP servers: {', '.join(all_names)}. "
                f"Available MCP tools: {', '.join(tool_names)}. "
                "If the user command asks to use MCP or any of these external servers/tools, ALWAYS route to 'AGENTIC'."
            )
        return (
            f"Configured external MCP servers (initializing): {', '.join(all_names)}. "
            "If the user command asks to use MCP or any of these external servers/tools, ALWAYS route to 'AGENTIC'."
        )

    def matches_command(self, command_text):
        if not command_text:
            return False
        cmd_lower = str(command_text).lower()
        if re.search(r"\bmcp\b", cmd_lower):
            return True
        with self._lock:
            server_names = list(dict.fromkeys(list(self._clients.keys()) + list(self._servers_config.keys())))
            clients = list(self._clients.values())
        for s_name in server_names:
            clean_s = s_name.lower().strip()
            if len(clean_s) >= 3 and re.search(rf"(?<![a-z0-9_]){re.escape(clean_s)}(?![a-z0-9_])", cmd_lower):
                return True
        for client in clients:
            for tool in getattr(client, "tools", []) or []:
                raw_t = str(getattr(tool, "name", "")).lower().strip()
                if len(raw_t) >= 4 and re.search(rf"(?<![a-z0-9_]){re.escape(raw_t)}(?![a-z0-9_])", cmd_lower):
                    return True
        return False

    def call_tool_from_full_name(self, full_name, arguments):
        if not isinstance(full_name, str):
            return "Observation: [ERROR] [MCP] Invalid tool name"
        try:
            from core.mcp.ToolBridge import resolve_mcp_tool_name
            server_name, tool_name = resolve_mcp_tool_name(full_name)
        except Exception:
            server_name, tool_name = None, None

        if not server_name or not tool_name:
            return f"Observation: [ERROR] [MCP] Invalid tool name: {full_name}"
        return self.call_tool(server_name, tool_name, arguments)

    def call_tool(self, server_name, tool_name, arguments):
        with self._lock:
            client = self._clients.get(server_name)
            cfg = copy.deepcopy(self._servers_config.get(server_name))

        if client is None and cfg is not None and not self._init_done_event.is_set():
            self._init_done_event.wait(timeout=15.0)
            with self._lock:
                client = self._clients.get(server_name)

        if client is None and cfg is not None:
            try:
                bridge = self._ensure_bridge()
                self._connect_single_server(server_name, cfg, bridge)
                with self._lock:
                    client = self._clients.get(server_name)
                self._publish_runtime_ui_status()
            except Exception as e:
                return f"Observation: [ERROR] [MCP:{server_name}] Server reconnect failed: {e}"

        if client is None:
            return f"Observation: [ERROR] [MCP:{server_name}] Server not connected"

        try:
            raw = client.call_tool(tool_name, arguments or {})
        except Exception as e:
            err_type = type(e).__name__.lower()
            if "timeout" in err_type:
                return (
                    f"Observation: [ERROR] [MCP:{server_name}] "
                    f"Tool '{tool_name}' timed out"
                )
            return (
                f"Observation: [ERROR] [MCP:{server_name}] "
                f"Tool '{tool_name}' failed: {e}"
            )
        try:
            from core.mcp.ToolBridge import format_tool_result
            return format_tool_result(raw, server_name)
        except Exception as e:
            return f"Observation: [ERROR] [MCP:{server_name}] Result format error: {e}"

    def stop(self):
        self._stop_event.set()
        with self._lock:
            if not self._started and not self._enabled and not self._clients:
                return
            self._started = False
            self._enabled = False
            self._syncing = False
            clients = list(self._clients.values())
            self._clients = {}
            self._tool_declarations = []
            self._servers_config = {}
            bridge = self._bridge
            self._bridge = None
            self._init_thread = None
            self._watcher_thread = None
            self._init_done_event.set()

        for client in clients:
            try:
                client.close()
            except Exception:
                pass

        if bridge is not None:
            try:
                bridge.stop()
            except Exception:
                pass

        try:
            from core.mcp.ToolBridge import clear_tool_routes
            clear_tool_routes()
        except Exception:
            pass

        logger.info("MCP: stopped.")


mcp_manager = MCPManager()