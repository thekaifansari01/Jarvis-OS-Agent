import asyncio
from contextlib import AsyncExitStack
import os
import re
import shlex
import shutil
import sys
import tempfile
import threading
import time

from core.logger.logger import logger

_PACKAGE_RUNNERS = frozenset({"npx", "uvx", "npm", "pnpm", "bunx", "yarn"})
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


class MCPClient:
    def __init__(self, name, config, bridge):
        self.name = name
        self.config = config or {}
        self.bridge = bridge
        self.session = None
        self.tools = []
        self._connected = False
        self._task = None
        self._command_queue = None
        self._close_event = None
        self._ready_event = None
        self._start_error = None
        self._err_path = None
        self._connect_lock = threading.RLock()

    def _is_package_runner(self):
        raw_cmd = str(self.config.get("command", "")).strip()
        if not raw_cmd:
            return False
        raw_args = self.config.get("args") or []
        if not isinstance(raw_args, list):
            raw_args = []
        if not raw_args and " " in raw_cmd and not os.path.exists(raw_cmd):
            try:
                parts = shlex.split(raw_cmd, posix=(sys.platform != "win32"))
                if parts:
                    raw_cmd = parts[0]
                    raw_args = parts[1:]
            except Exception:
                pass
        stem = os.path.splitext(os.path.basename(raw_cmd))[0].lower()
        if stem in _PACKAGE_RUNNERS:
            return True
        if stem == "uv":
            arg_list = [str(a).strip().lower() for a in raw_args if str(a).strip()]
            if arg_list and arg_list[0] in ("tool", "run", "x"):
                return True
        return False

    def _compute_startup_timeouts(self, timeout_override=None, max_timeout_override=None):
        is_runner = self._is_package_runner()
        if timeout_override is not None:
            idle_timeout = max(5.0, float(timeout_override))
            if max_timeout_override is not None:
                max_timeout = max(idle_timeout, float(max_timeout_override))
            else:
                max_timeout = idle_timeout
            return idle_timeout, max_timeout

        cfg_timeout = self.config.get("timeout")
        cfg_max = self.config.get("max_timeout")

        if cfg_timeout is not None:
            idle_timeout = max(5.0, float(cfg_timeout))
        else:
            idle_timeout = 90.0 if is_runner else 60.0

        if max_timeout_override is not None:
            max_timeout = max(idle_timeout, float(max_timeout_override))
        elif cfg_max is not None:
            max_timeout = max(idle_timeout, float(cfg_max))
        else:
            max_timeout = max(idle_timeout, 300.0 if is_runner else 120.0)

        return idle_timeout, max_timeout

    def connect(self, timeout_override=None, max_timeout_override=None, on_progress=None):
        with self._connect_lock:
            if not isinstance(self.config, dict):
                raise RuntimeError(f"Invalid config for server '{self.name}'")
            has_command = bool(self.config.get("command"))
            has_url = bool(self.config.get("url"))
            if not has_command and not has_url:
                raise RuntimeError(f"Server '{self.name}' missing 'command' or 'url'")

            idle_timeout, max_timeout = self._compute_startup_timeouts(
                timeout_override=timeout_override,
                max_timeout_override=max_timeout_override,
            )
            bridge_timeout = max_timeout + 15.0

            self.bridge.run_coro(
                self._start_task(
                    idle_timeout=idle_timeout,
                    max_timeout=max_timeout,
                    on_progress=on_progress,
                ),
                timeout=bridge_timeout,
            )

            if self._start_error is not None:
                raise self._start_error

            if not self._connected:
                raise RuntimeError(f"Server '{self.name}' failed to initialize")

    async def _start_task(self, idle_timeout=60.0, max_timeout=120.0, on_progress=None):
        if self._task is not None and not self._task.done():
            await self._stop_existing_task()

        loop = asyncio.get_running_loop()
        self._command_queue = asyncio.Queue()
        self._close_event = asyncio.Event()
        self._ready_event = asyncio.Event()
        self._start_error = None
        self._connected = False

        self._task = loop.create_task(self._owner_loop(), name=f"MCPClient-{self.name}")

        start_ts = time.monotonic()
        last_activity_ts = start_ts
        last_stderr_size = 0
        last_reported_line = ""
        last_progress_ts = 0.0

        while not self._ready_event.is_set() and not self._task.done():
            try:
                await asyncio.wait_for(self._ready_event.wait(), timeout=1.0)
                break
            except asyncio.TimeoutError:
                pass

            now = time.monotonic()
            elapsed = now - start_ts
            size, latest_line = self._inspect_stderr_file(self._err_path)

            if size > last_stderr_size:
                last_stderr_size = size
                last_activity_ts = now

            if callable(on_progress):
                if (latest_line and latest_line != last_reported_line) or (now - last_progress_ts) >= 2.0:
                    last_reported_line = latest_line
                    last_progress_ts = now
                    try:
                        on_progress(elapsed, latest_line)
                    except Exception:
                        pass

            idle_for = now - last_activity_ts
            if elapsed >= max_timeout or idle_for >= idle_timeout:
                stderr_tail = self._read_stderr_tail(self._err_path)
                stderr_suffix = f" | stderr: {stderr_tail}" if stderr_tail else ""
                if elapsed >= max_timeout:
                    self._start_error = RuntimeError(
                        f"Server '{self.name}' timed out after {int(elapsed)}s (max {int(max_timeout)}s){stderr_suffix}"
                    )
                else:
                    self._start_error = RuntimeError(
                        f"Server '{self.name}' did not become ready within {int(idle_timeout)}s of inactivity{stderr_suffix}"
                    )
                self._close_event.set()
                if self._task is not None and not self._task.done():
                    self._task.cancel()
                    try:
                        await asyncio.wait_for(self._task, timeout=4.0)
                    except BaseException:
                        pass
                return

        if self._start_error is not None:
            raise self._start_error

    async def _stop_existing_task(self):
        if self._close_event is not None:
            self._close_event.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=3.0)
            except BaseException:
                if not self._task.done():
                    self._task.cancel()
                    try:
                        await asyncio.wait_for(self._task, timeout=2.0)
                    except BaseException:
                        pass
            self._task = None

    def _drain_pending_commands(self, exc):
        if self._command_queue is None:
            return
        while True:
            try:
                item = self._command_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            except Exception:
                break
            if item is None:
                continue
            try:
                _, _, future = item
                if future is not None and not future.done():
                    future.set_exception(exc)
            except Exception:
                pass

    def _build_environment(self):
        merged_env = dict(os.environ)
        merged_env["PYTHONUNBUFFERED"] = "1"
        merged_env.setdefault("NPM_CONFIG_YES", "true")
        merged_env.setdefault("CI", "true")

        env_override = self.config.get("env")
        if isinstance(env_override, dict):
            for k, v in env_override.items():
                if isinstance(k, str) and v is not None:
                    val_str = os.path.expandvars(str(v))
                    merged_env[k] = val_str
        return merged_env

    def _resolve_stdio_command(self, merged_env):
        raw_cmd = str(self.config.get("command", "")).strip()
        raw_args = self.config.get("args") or []
        if not isinstance(raw_args, list):
            raw_args = []
        args = [os.path.expandvars(str(a)) for a in raw_args]

        if not args and " " in raw_cmd and not os.path.exists(raw_cmd):
            parts = shlex.split(raw_cmd, posix=(sys.platform != "win32"))
            if parts:
                raw_cmd = parts[0]
                args = parts[1:]

        base_lower = os.path.basename(raw_cmd).lower()
        if base_lower in ("npx", "npx.cmd", "npx.exe"):
            if "-y" not in args and "--yes" not in args:
                args = ["-y"] + args

        path_env = merged_env.get("PATH") or os.environ.get("PATH")
        resolved = shutil.which(raw_cmd, path=path_env)

        if base_lower in ("python", "python3", "python.exe"):
            if not resolved or "windowsapps" in resolved.lower():
                resolved = sys.executable

        if sys.platform == "win32" and resolved:
            res_lower = resolved.lower()
            if res_lower.endswith("npx.cmd") or res_lower.endswith("npx.ps1"):
                node_dir = os.path.dirname(resolved)
                node_exe = os.path.join(node_dir, "node.exe")
                npx_cli = os.path.join(
                    node_dir, "node_modules", "npm", "bin", "npx-cli.js"
                )
                if os.path.isfile(node_exe) and os.path.isfile(npx_cli):
                    return node_exe, [npx_cli] + args

        return (resolved or raw_cmd), args

    @staticmethod
    def _inspect_stderr_file(err_path):
        if not err_path or not os.path.exists(err_path):
            return 0, ""
        try:
            size = os.path.getsize(err_path)
            if size <= 0:
                return 0, ""
            with open(err_path, "rb") as f:
                if size > 4096:
                    f.seek(size - 4096)
                raw = f.read()
            text = raw.decode("utf-8", errors="replace")
            cleaned = _ANSI_RE.sub("", text).replace("\r", "\n")
            for line in reversed(cleaned.splitlines()):
                stripped = line.strip()
                if stripped:
                    return size, stripped[:160]
            return size, ""
        except Exception:
            return 0, ""

    @staticmethod
    def _read_stderr_tail(err_path, max_chars=600):
        if not err_path or not os.path.exists(err_path):
            return ""
        try:
            size = os.path.getsize(err_path)
            if size <= 0:
                return ""
            with open(err_path, "rb") as f:
                read_window = max_chars * 4
                if size > read_window:
                    f.seek(size - read_window)
                raw = f.read()
            content = _ANSI_RE.sub("", raw.decode("utf-8", errors="replace")).strip()
            if not content:
                return ""
            if len(content) > max_chars:
                content = "..." + content[-max_chars:]
            return content
        except Exception:
            return ""

    async def _owner_loop(self):
        err_path = None
        err_file = None
        try:
            safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", str(self.name or "mcp"))[:32]
            fd, err_path = tempfile.mkstemp(prefix=f"jarvis_mcp_{safe_name}_", suffix=".err")
            os.close(fd)
            err_file = open(err_path, "a", encoding="utf-8", errors="replace")
            self._err_path = err_path
        except Exception:
            if err_path:
                try:
                    os.remove(err_path)
                except OSError:
                    pass
            err_path = None
            err_file = None
            self._err_path = None

        try:
            await self._run_connection(err_file)
        except asyncio.CancelledError:
            if not self._ready_event.is_set() and self._start_error is None:
                self._start_error = RuntimeError(
                    f"Server '{self.name}' connection cancelled"
                )
        except BaseException as e:
            if err_file is not None:
                try:
                    err_file.flush()
                except Exception:
                    pass
            stderr_tail = self._read_stderr_tail(err_path)
            if stderr_tail:
                detailed_msg = f"{e} | stderr: {stderr_tail}"
                if not self._ready_event.is_set() and self._start_error is None:
                    self._start_error = RuntimeError(detailed_msg)
                logger.error(f"MCP client '{self.name}' owner loop error: {detailed_msg}")
            else:
                if not self._ready_event.is_set() and self._start_error is None:
                    self._start_error = e if isinstance(e, Exception) else RuntimeError(str(e))
                logger.error(f"MCP client '{self.name}' owner loop error: {e}")
        finally:
            self._connected = False
            self.session = None
            self._drain_pending_commands(
                RuntimeError(f"MCP client '{self.name}' disconnected")
            )
            if not self._ready_event.is_set():
                self._ready_event.set()
            if err_file is not None:
                try:
                    err_file.close()
                except Exception:
                    pass
            self._err_path = None
            if err_path:
                try:
                    os.remove(err_path)
                except OSError:
                    pass

    async def _enter_transport(self, stack, err_file):
        url = self.config.get("url")
        if url:
            headers = self.config.get("headers") if isinstance(self.config.get("headers"), dict) else None
            transport_type = str(self.config.get("transport", "")).lower().strip()
            if transport_type == "sse" or str(url).rstrip("/").endswith("/sse"):
                from mcp.client.sse import sse_client
                streams = await stack.enter_async_context(
                    sse_client(str(url), headers=headers)
                )
                return streams[0], streams[1]
            try:
                from mcp.client.streamable_http import streamablehttp_client
                streams = await stack.enter_async_context(
                    streamablehttp_client(str(url), headers=headers)
                )
                return streams[0], streams[1]
            except ImportError:
                from mcp.client.sse import sse_client
                streams = await stack.enter_async_context(
                    sse_client(str(url), headers=headers)
                )
                return streams[0], streams[1]

        from mcp import StdioServerParameters
        from mcp.client.stdio import stdio_client

        merged_env = self._build_environment()
        command, args = self._resolve_stdio_command(merged_env)
        cwd = self.config.get("cwd")

        params_kwargs = {
            "command": command,
            "args": args,
            "env": merged_env,
        }
        if cwd and os.path.isdir(str(cwd)):
            params_kwargs["cwd"] = str(cwd)

        try:
            params = StdioServerParameters(**params_kwargs)
        except TypeError:
            params_kwargs.pop("cwd", None)
            params = StdioServerParameters(**params_kwargs)

        if err_file is not None:
            try:
                return await stack.enter_async_context(
                    stdio_client(params, errlog=err_file)
                )
            except TypeError:
                return await stack.enter_async_context(stdio_client(params))
        return await stack.enter_async_context(stdio_client(params))

    async def _run_connection(self, err_file=None):
        from mcp import ClientSession

        async with AsyncExitStack() as stack:
            read_stream, write_stream = await self._enter_transport(stack, err_file)
            session = await stack.enter_async_context(
                ClientSession(read_stream, write_stream)
            )
            self.session = session
            await session.initialize()
            tools_result = await session.list_tools()
            self.tools = list(getattr(tools_result, "tools", []) or [])
            self._connected = True
            self._ready_event.set()

            while not self._close_event.is_set():
                try:
                    command = await asyncio.wait_for(
                        self._command_queue.get(), timeout=0.5
                    )
                except asyncio.TimeoutError:
                    continue

                if command is None:
                    break

                tool_name, arguments, future = command
                if future.cancelled():
                    continue
                try:
                    result = await session.call_tool(tool_name, arguments)
                    if not future.done():
                        future.set_result(result)
                except BaseException as e:
                    err_str = str(e).lower()
                    if any(
                        marker in err_str
                        for marker in (
                            "connection closed",
                            "endofstream",
                            "closedresourceerror",
                            "broken pipe",
                        )
                    ):
                        self._connected = False
                        if not future.done():
                            future.set_exception(
                                RuntimeError(f"MCP connection lost: {e}")
                            )
                        break
                    if not future.done():
                        future.set_exception(
                            e if isinstance(e, Exception) else RuntimeError(str(e))
                        )

    async def _call_async(self, tool_name, arguments, timeout=120.0):
        if not self._connected or self.session is None:
            raise RuntimeError(f"MCP client '{self.name}' not connected")

        loop = asyncio.get_running_loop()
        future = loop.create_future()
        await self._command_queue.put((tool_name, arguments, future))
        return await asyncio.wait_for(future, timeout=timeout)

    def _compute_call_timeout(self, tool_name):
        base_timeout = max(5.0, float(self.config.get("call_timeout", 120)))
        name_lower = str(tool_name or "").lower()
        if "install" in name_lower or "download" in name_lower:
            return max(base_timeout, 240.0)
        return base_timeout

    def call_tool(self, tool_name, arguments):
        if not self.is_connected():
            with self._connect_lock:
                if not self.is_connected():
                    self.connect()

        timeout = self._compute_call_timeout(tool_name)
        try:
            return self.bridge.run_coro(
                self._call_async(tool_name, arguments, timeout=timeout),
                timeout=timeout + 5.0,
            )
        except Exception as first_err:
            err_lower = str(first_err).lower()
            should_retry = (
                not self.is_connected()
                or "connection lost" in err_lower
                or "not connected" in err_lower
                or "disconnected" in err_lower
            )
            if should_retry:
                with self._connect_lock:
                    if not self.is_connected():
                        logger.warning(
                            f"MCP: reconnecting server '{self.name}' and retrying tool '{tool_name}'..."
                        )
                        self.connect()
                return self.bridge.run_coro(
                    self._call_async(tool_name, arguments, timeout=timeout),
                    timeout=timeout + 5.0,
                )
            raise

    def close(self):
        with self._connect_lock:
            self._connected = False
            if self._task is not None and self.bridge.is_started():
                try:
                    self.bridge.run_coro(self._stop_existing_task(), timeout=5)
                except Exception:
                    pass
            self._task = None
            self.session = None

    def is_connected(self):
        return bool(
            self._connected
            and self.session is not None
            and self._task is not None
            and not self._task.done()
        )