import atexit
import platform
import subprocess
import threading
import psutil
from typing import Optional


class SubprocessManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._lock = threading.Lock()
            cls._instance._children = []
            atexit.register(cls._instance.cleanup)
        return cls._instance

    def spawn(self, args, **kwargs) -> Optional[subprocess.Popen]:
        if platform.system() == "Windows":
            existing_flags = kwargs.get("creationflags", 0) or 0
            kwargs["creationflags"] = existing_flags | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(args, **kwargs)
        with self._lock:
            self._children = [p for p in self._children if p.poll() is None]
            self._children.append(proc)
        return proc

    def kill_process_tree(self, pid: int):
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for child in children:
                try:
                    child.terminate()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            _, alive = psutil.wait_procs(children, timeout=2.5)
            for p in alive:
                try:
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            try:
                parent.terminate()
                parent.wait(2)
            except psutil.TimeoutExpired:
                try:
                    parent.kill()
                    parent.wait(1)
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
                    pass
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    def cleanup(self):
        with self._lock:
            snapshot = list(self._children)
            self._children.clear()
        for proc in snapshot:
            try:
                if proc.poll() is None:
                    self.kill_process_tree(proc.pid)
            except Exception:
                pass


proc_manager = SubprocessManager()