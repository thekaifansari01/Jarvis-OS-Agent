import os
import platform
import queue
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from core.logger.logger import logger
from core.utils.ProcessManager import proc_manager
from core.utils.shutdown import is_shutdown

_MARKER_CODE_RE = re.compile(r"^-?\d+$")

_ALWAYS_BLOCKED_CMDS = {
    "format",
    "diskpart",
    "mkfs",
    "fdisk",
    "parted",
    "bcdedit",
    "vssadmin",
    "clear-disk",
    "format-volume",
    "initialize-disk",
}

_HEAVY_KEYWORDS = (
    "pip install",
    "npm install",
    "npm i ",
    "git clone",
    "yarn add",
    "pnpm install",
    "apt-get install",
    "winget install",
)

_MAX_OUTPUT_LENGTH = 50000


def _popen_hidden_kwargs() -> dict:
    if platform.system() == "Windows":
        return {
            "creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        }
    return {"start_new_session": True}


def _is_protected_target(target: str, base_cwd: str, is_windows: bool) -> bool:
    clean_target = target.strip().strip('\'"').rstrip("*").strip()
    if not clean_target or clean_target in ("/", "\\", ".", ".."):
        return True

    expanded = os.path.expanduser(os.path.expandvars(clean_target))
    if not expanded or expanded in ("/", "\\", ".", ".."):
        return True

    try:
        candidate = expanded if os.path.isabs(expanded) else os.path.join(base_cwd, expanded)
        abs_path = os.path.normcase(os.path.realpath(candidate))
    except Exception:
        return False

    home_norm = os.path.normcase(os.path.realpath(os.path.expanduser("~")))

    if is_windows:
        norm_trimmed = abs_path.rstrip("\\")
        home_trimmed = home_norm.rstrip("\\")
        if re.match(r"^[a-z]:$", norm_trimmed):
            return True
        if norm_trimmed == home_trimmed:
            return True
        sys_drive = os.environ.get("SystemDrive", "C:").lower().rstrip("\\")
        sys_root = os.path.normcase(
            os.path.realpath(os.environ.get("SystemRoot", f"{sys_drive}\\Windows"))
        ).rstrip("\\")
        protected_exact = {
            sys_root,
            f"{sys_root}\\system32",
            f"{sys_drive}\\program files",
            f"{sys_drive}\\program files (x86)",
            f"{sys_drive}\\programdata",
            f"{sys_drive}\\users",
        }
        if norm_trimmed in protected_exact:
            return True
        if norm_trimmed.startswith(sys_root + "\\"):
            return True
        return False

    norm_trimmed = abs_path.rstrip("/") or "/"
    home_trimmed = home_norm.rstrip("/") or "/"
    protected_unix = {
        "/",
        "/boot",
        "/etc",
        "/usr",
        "/bin",
        "/sbin",
        "/lib",
        "/lib64",
        "/dev",
        "/var",
        "/root",
        "/home",
        home_trimmed,
    }
    return norm_trimmed in protected_unix


def _is_single_cmd_destroyer(sub_command: str, base_cwd: str) -> bool:
    sub_command = sub_command.strip()
    if not sub_command:
        return False

    cmd_lower = sub_command.lower()
    if (
        re.search(r"\brm\s+-[rf]+\s+(/+|\*+|/\*+)\s*$", cmd_lower)
        or re.search(r"\bdel\s+/[fsq]+\s+[a-z]:\\(\*+)?\s*$", cmd_lower)
        or re.search(r"\b(rd|rmdir)\s+/[sq]+\s+[a-z]:\\(\*+)?\s*$", cmd_lower)
        or re.search(r"\b(clear-disk|format-volume|initialize-disk|diskpart|vssadmin|bcdedit)\b", cmd_lower)
    ):
        return True

    is_windows = platform.system() == "Windows"

    if re.search(r"\b(remove-item|ri)\b", cmd_lower) and re.search(
        r"(?:^|\s)-(?:recurse|r|force|fo)\b", cmd_lower
    ):
        try:
            ps_tokens = shlex.split(sub_command, posix=False)
        except ValueError:
            ps_tokens = sub_command.split()
        for tok in ps_tokens:
            clean_tok = tok.strip('\'"')
            t_low = clean_tok.lower()
            if (
                not clean_tok
                or clean_tok.startswith("-")
                or t_low in ("powershell", "powershell.exe", "pwsh", "pwsh.exe", "remove-item", "ri")
            ):
                continue
            if _is_protected_target(clean_tok, base_cwd, is_windows):
                return True

    try:
        tokens = shlex.split(sub_command, posix=not is_windows)
    except ValueError:
        tokens = sub_command.split()

    tokens = [t.strip('\'"') for t in tokens if t.strip('\'"')]
    if not tokens:
        return False

    if not is_windows and tokens[0].lower() == "sudo" and len(tokens) > 1:
        tokens = tokens[1:]

    cmd = os.path.basename(tokens[0]).lower()
    if cmd.endswith(".exe"):
        cmd = cmd[:-4]

    if cmd in _ALWAYS_BLOCKED_CMDS:
        return True

    if cmd == "dd":
        for token in tokens[1:]:
            t_low = token.lower()
            if t_low.startswith("of=") or t_low.startswith("if="):
                if any(dev in t_low for dev in ("/dev/sd", "/dev/nvme", "/dev/hd", "\\\\.\\physicaldrive")):
                    return True
        return False

    if cmd in ("rm", "del", "rd", "rmdir", "erase"):
        tokens_lower = [t.lower() for t in tokens[1:]]
        has_force_recursive = False

        if is_windows:
            for t_low in tokens_lower:
                if t_low in ("/s", "/q", "/f") or re.match(r"^/[sqf]+$", t_low):
                    has_force_recursive = True
                    break
        else:
            if (
                "-rf" in tokens_lower
                or "-fr" in tokens_lower
                or ("--recursive" in tokens_lower and "--force" in tokens_lower)
                or ("-r" in tokens_lower and "-f" in tokens_lower)
                or "-r" in tokens_lower
            ):
                has_force_recursive = True

        if not has_force_recursive:
            return False

        targets = []
        for token in tokens[1:]:
            if token.startswith("-"):
                continue
            if is_windows and re.match(r"^/[a-zA-Z?]+$", token):
                continue
            targets.append(token)

        if not targets:
            if sub_command.endswith(("/", "/*", "\\", "\\*")):
                return True
            return False

        for target in targets:
            if _is_protected_target(target, base_cwd, is_windows):
                return True

        return False

    return False


def _is_system_destroyer(command: str, cwd: str = None) -> bool:
    if not command or not command.strip():
        return False

    base_cwd = cwd if (cwd and os.path.isdir(cwd)) else os.path.expanduser("~")
    sub_commands = re.split(r"\s*(?:&&|\|\||;|\||\n|(?<![>&])&(?![>&]))\s*", command.strip())

    for sub_cmd in sub_commands:
        if _is_single_cmd_destroyer(sub_cmd, base_cwd):
            return True
    return False


def is_python_code_safe(code: str) -> bool:
    if not code or not code.strip():
        return True

    always_blocked = [
        r"\bwinreg\b",
        r"__import__\s*\(\s*['\"]os['\"]\s*\)\s*\.\s*system",
        r"ctypes\.windll\.(?:kernel32|user32)\.ExitWindows(?:Ex)?\b",
    ]
    for pattern in always_blocked:
        if re.search(pattern, code):
            return False

    code_lower = code.lower()

    if re.search(
        r"rmtree\s*\(\s*(?:path\.home\s*\(\s*\)|os\.path\.expanduser\s*\(\s*['\"]~['\"]\s*\)|['\"][a-z]:[/\\]{1,2}['\"]|['\"]/['\"])\s*(?:,|\))",
        code_lower,
    ):
        return False

    lethal_system_targets = [
        r"c:[/\\]+windows",
        r"system32",
        r"\\\\\.\\physicaldrive",
        r"/dev/sd[a-z]",
        r"/dev/nvme",
        r"/boot\b",
        r"/etc/passwd",
        r"/etc/shadow",
    ]

    file_delete_patterns = [
        r"shutil\.rmtree",
        r"os\.remove",
        r"os\.unlink",
        r"os\.rmdir",
        r"os\.chmod",
        r"os\.chown",
        r"\.unlink\s*\(",
        r"\.rmdir\s*\(",
    ]
    if any(re.search(p, code) for p in file_delete_patterns):
        if any(re.search(t, code_lower) for t in lethal_system_targets):
            return False

    os_exec_patterns = [r"\bsubprocess\b", r"os\.system", r"os\.popen", r"os\.spawn"]
    if any(re.search(p, code) for p in os_exec_patterns):
        risky_shell_commands = [
            r"\brm\s+-[rf]+\s+/",
            r"\bformat\s+[a-z]:",
            r"\bfdisk\b",
            r"\bmkfs\b",
            r"\bparted\b",
            r"\bshutdown\b",
            r"\breboot\b",
            r"\bpoweroff\b",
            r"\bdiskpart\b",
            r"\bvssadmin\b",
            r"\bbcdedit\b",
            r"\bclear-disk\b",
            r"\bformat-volume\b",
        ]
        if any(re.search(r_cmd, code_lower) for r_cmd in risky_shell_commands):
            return False
        if any(re.search(t, code_lower) for t in lethal_system_targets):
            return False

    return True


def _truncate_output(text: str) -> str:
    if len(text) <= _MAX_OUTPUT_LENGTH:
        return text
    half = _MAX_OUTPUT_LENGTH // 2
    return (
        text[:half]
        + "\n\n... [OUTPUT TRUNCATED BY SYSTEM TO SAVE CONTEXT] ...\n\n"
        + text[-half:]
    )


def _format_python_output(stdout: str, stderr: str) -> str:
    out_clean = (stdout or "").strip()
    err_clean = (stderr or "").strip()
    parts = []
    if out_clean:
        parts.append(f"Output:\n{out_clean}")
    if err_clean:
        parts.append(f"Error:\n{err_clean}")
    return _truncate_output("\n".join(parts))


class StatefulTerminal:
    def __init__(self):
        self.is_windows = platform.system() == "Windows"
        self.cwd = os.path.expanduser("~")
        self.lock = threading.Lock()
        self.process = None
        self.output_queue = queue.Queue()
        self.reader_thread = None
        self._start_process()

    def _start_process(self):
        if not self.cwd or not os.path.isdir(self.cwd):
            self.cwd = os.path.expanduser("~")

        shell_cmd = ["cmd.exe", "/Q"] if self.is_windows else ["/bin/bash", "--noprofile", "--norc"]
        custom_env = {
            **os.environ,
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "PYTHONUNBUFFERED": "1",
            "PIP_PROGRESS_BAR": "off",
            "CI": "true",
            "NPM_CONFIG_PROGRESS": "false",
            "JARVIS_DISABLE_FILE_LOG": "1",
            "JARVIS_PLAIN_CONSOLE": "1",
        }

        self.output_queue = queue.Queue()
        popen_kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "shell": False,
            "cwd": self.cwd,
            "env": custom_env,
        }
        if self.is_windows:
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        self.process = proc_manager.spawn(shell_cmd, **popen_kwargs)
        self.reader_thread = threading.Thread(
            target=self._read_output,
            args=(self.process.stdout, self.output_queue),
            daemon=True,
        )
        self.reader_thread.start()

        if self.is_windows and self.process and self.process.stdin:
            try:
                self.process.stdin.write("@echo off\n@chcp 65001 >nul\n")
                self.process.stdin.flush()
            except Exception:
                pass
        self._read_until_empty(timeout=0.25)

    @staticmethod
    def _read_output(pipe, out_queue):
        try:
            for line in iter(pipe.readline, ""):
                out_queue.put(line)
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    def _kill_process(self):
        if self.process is None:
            return
        proc = self.process
        self.process = None
        try:
            if proc.stdin and not proc.stdin.closed:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            if proc.poll() is None:
                proc_manager.kill_process_tree(proc.pid)
                try:
                    proc.wait(timeout=2)
                except Exception:
                    pass
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _drain_queue(self):
        while True:
            try:
                self.output_queue.get_nowait()
            except queue.Empty:
                break

    def _read_until_empty(self, timeout=0.2):
        lines = []
        end_time = time.monotonic() + timeout
        while time.monotonic() < end_time:
            try:
                line = self.output_queue.get(timeout=0.05)
                if line:
                    lines.append(line)
                    end_time = time.monotonic() + timeout
            except queue.Empty:
                pass
        return "".join(lines)

    def execute(self, command: str, timeout: int = 30):
        with self.lock:
            if is_shutdown():
                return "", False, -1

            if self.process is None or self.process.poll() is not None or self.process.stdin is None:
                self._kill_process()
                self._start_process()

            self._drain_queue()
            marker = f"__CMD_END_{uuid.uuid4().hex[:12]}__"
            marker_prefix = f"{marker}:"
            clean_cmd = command.strip("\r\n")

            if self.is_windows:
                full_command = (
                    f"@echo off\n"
                    f"{clean_cmd}\n"
                    f"@set \"_J_RC=%ERRORLEVEL%\"\n"
                    f"@echo.\n"
                    f"@echo {marker}:%_J_RC%:%CD%\n"
                )
            else:
                full_command = (
                    f"{clean_cmd}\n"
                    f"__j_rc=$?\n"
                    f"printf '\\n{marker}:%s:%s\\n' \"$__j_rc\" \"$PWD\"\n"
                )

            try:
                self.process.stdin.write(full_command)
                self.process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                self._kill_process()
                self._start_process()
                self.process.stdin.write(full_command)
                self.process.stdin.flush()

            lines = []
            exit_code = 0
            timed_out = True
            aborted = False
            end_time = time.monotonic() + max(1, int(timeout))

            while time.monotonic() < end_time:
                if is_shutdown():
                    aborted = True
                    timed_out = False
                    break
                try:
                    line = self.output_queue.get(timeout=0.1)
                    if marker_prefix in line:
                        before, _, after = line.partition(marker_prefix)
                        after_clean = after.strip()
                        parts = after_clean.split(":", 1)
                        code_str = parts[0].strip() if parts else ""
                        if _MARKER_CODE_RE.fullmatch(code_str):
                            if before:
                                lines.append(before)
                            exit_code = int(code_str)
                            if len(parts) == 2:
                                new_cwd = parts[1].strip()
                                if new_cwd and os.path.isdir(new_cwd):
                                    self.cwd = new_cwd
                            timed_out = False
                            break
                        continue
                    lines.append(line)
                except queue.Empty:
                    if self.process is not None and self.process.poll() is not None and self.output_queue.empty():
                        rc = self.process.returncode
                        exit_code = rc if (rc is not None and rc != 0) else 1
                        timed_out = False
                        self._kill_process()
                        break
                    continue

            if aborted:
                self._kill_process()
                return "Terminal command aborted due to Jarvis shutdown.", False, -1

            if timed_out:
                self._kill_process()
                if not is_shutdown():
                    self._start_process()

            output = _truncate_output("".join(lines).strip())
            return output, timed_out, exit_code


_terminal_session = None
_session_init_lock = threading.Lock()


def get_terminal_session() -> StatefulTerminal:
    global _terminal_session
    if _terminal_session is None:
        with _session_init_lock:
            if _terminal_session is None:
                _terminal_session = StatefulTerminal()
    return _terminal_session


def shutdown_terminal_session() -> None:
    global _terminal_session
    with _session_init_lock:
        if _terminal_session is not None:
            try:
                _terminal_session._kill_process()
            except Exception:
                pass
            _terminal_session = None


def _run_direct_ssh(command: str, timeout_seconds: int) -> str:
    logger.info(f"[DIRECT SSH EXECUTION]: {command}")
    proc = None
    try:
        proc = subprocess.Popen(
            command,
            shell=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **_popen_hidden_kwargs(),
        )
        deadline = time.monotonic() + timeout_seconds
        stdout = ""
        stderr = ""
        while True:
            if is_shutdown():
                proc_manager.kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                return "Observation: [ERROR] SSH command aborted due to Jarvis shutdown."
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                proc_manager.kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                return f"Observation: [ERROR] SSH command timed out after {timeout_seconds} seconds."
            try:
                stdout, stderr = proc.communicate(timeout=min(0.5, remaining))
                break
            except subprocess.TimeoutExpired:
                continue

        output = _truncate_output(f"{stdout}\n{stderr}".strip())
        if proc.returncode != 0:
            return f"Observation: [FAILED] SSH command exited with code {proc.returncode}.\nOutput:\n{output}"
        if output:
            return f"Observation: Command executed.\nOutput:\n{output}"
        return "Observation: Command executed successfully with no output."
    except Exception as e:
        if proc is not None and proc.poll() is None:
            proc_manager.kill_process_tree(proc.pid)
        return f"Observation: [ERROR] SSH execution crashed -> {str(e)}"


def execute_terminal_command(command: str, timeout_seconds: int = 30) -> str:
    if not command or not command.strip():
        return "Observation: [ERROR] Empty terminal command provided."

    if is_shutdown():
        return "Observation: [ERROR] Terminal command aborted due to Jarvis shutdown."

    try:
        timeout_seconds = max(1, int(timeout_seconds))
    except (ValueError, TypeError):
        timeout_seconds = 30

    current_cwd = _terminal_session.cwd if _terminal_session is not None else os.path.expanduser("~")
    if _is_system_destroyer(command, cwd=current_cwd):
        logger.error(f"[SYSTEM PROTECTION] Auto-blocked lethal command: {command}")
        return "Observation: [ERROR] CRITICAL SYSTEM PROTECTION ACTIVE. Command targets system core and was automatically blocked. No execution took place."

    if command.strip().lower().startswith("ssh "):
        return _run_direct_ssh(command, timeout_seconds)

    if any(kw in command.lower() for kw in _HEAVY_KEYWORDS) and timeout_seconds <= 30:
        timeout_seconds = 180
        logger.warning(f"[HEAVY COMMAND DETECTED]: Auto-extending terminal timeout to {timeout_seconds} seconds.")

    logger.info(f"[TERMINAL EXECUTION]: {command}")
    try:
        session = get_terminal_session()
        output, timed_out, exit_code = session.execute(command, timeout=timeout_seconds)

        if is_shutdown() and exit_code == -1:
            return "Observation: [ERROR] Terminal command aborted due to Jarvis shutdown."

        if timed_out:
            if output:
                return f"Observation: [ERROR] Terminal command timed out after {timeout_seconds} seconds and was terminated.\nPartial Output:\n{output}"
            return f"Observation: [ERROR] Terminal command timed out after {timeout_seconds} seconds and was terminated."

        if exit_code != 0:
            if output:
                return f"Observation: [FAILED] Command exited with code {exit_code}.\nOutput:\n{output}"
            return f"Observation: [FAILED] Command exited with code {exit_code} and produced no output."

        if output:
            return f"Observation: Command executed.\nOutput:\n{output}"
        return "Observation: Command executed successfully with no output."
    except Exception as e:
        return f"Observation: [ERROR] Terminal execution crashed -> {str(e)}"


def run_python_code(code_string: str) -> str:
    if not is_python_code_safe(code_string):
        logger.warning("[SECURITY] Unsafe Python code blocked.")
        return "Observation: [ERROR] Python code blocked for safety reasons. If you trust this code, modify the safety rules."

    if is_shutdown():
        return "Observation: [ERROR] Python execution aborted due to Jarvis shutdown."

    logger.info("[PYTHON EXECUTION]: Running Python script...")
    fd, temp_path = tempfile.mkstemp(suffix=".py")
    proc = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(code_string)

        run_cwd = (
            _terminal_session.cwd
            if (_terminal_session is not None and _terminal_session.cwd and os.path.isdir(_terminal_session.cwd))
            else os.path.expanduser("~")
        )

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["JARVIS_DISABLE_FILE_LOG"] = "1"
        env["JARVIS_PLAIN_CONSOLE"] = "1"

        proc = subprocess.Popen(
            [sys.executable, temp_path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=run_cwd,
            env=env,
            **_popen_hidden_kwargs(),
        )

        deadline = time.monotonic() + 120.0
        stdout = ""
        stderr = ""
        while True:
            if is_shutdown():
                proc_manager.kill_process_tree(proc.pid)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                return "Observation: [ERROR] Python execution aborted due to Jarvis shutdown."
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                proc_manager.kill_process_tree(proc.pid)
                try:
                    partial_out, partial_err = proc.communicate(timeout=2)
                except Exception:
                    partial_out, partial_err = "", ""
                partial = _format_python_output(partial_out, partial_err)
                if partial:
                    return f"Observation: [ERROR] Python script timed out after 120 seconds and was terminated.\n{partial}"
                return "Observation: [ERROR] Python script timed out after 120 seconds and was terminated."
            try:
                stdout, stderr = proc.communicate(timeout=min(0.5, remaining))
                break
            except subprocess.TimeoutExpired:
                continue

        full_output = _format_python_output(stdout, stderr)
        if proc.returncode == 0:
            return f"Observation: Python code executed successfully.\n{full_output}".strip()
        return f"Observation: [FAILED] Python script failed (exit code {proc.returncode}).\n{full_output}".strip()
    except Exception as e:
        if proc is not None and proc.poll() is None:
            proc_manager.kill_process_tree(proc.pid)
        return f"Observation: [ERROR] Python execution crashed -> {str(e)}"
    finally:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass