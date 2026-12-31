import atexit
import ctypes
import platform
import subprocess
import threading
from ctypes import wintypes
from typing import Optional
import psutil

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS = 9
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class SubprocessManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._lock = threading.Lock()
            cls._instance._children = []
            cls._instance._job_handle = None
            cls._instance._kernel32 = None
            cls._instance._init_win32_job_api()
            cls._instance._ensure_job_object()
            atexit.register(cls._instance.cleanup)
        return cls._instance

    def _init_win32_job_api(self):
        if platform.system() != "Windows":
            return
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE,
                ctypes.c_int,
                wintypes.LPVOID,
                wintypes.DWORD,
            ]
            k32.SetInformationJobObject.restype = wintypes.BOOL
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k32.AssignProcessToJobObject.restype = wintypes.BOOL
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.restype = wintypes.BOOL
            self._kernel32 = k32
        except Exception:
            self._kernel32 = None

    def _ensure_job_object(self):
        if not self._kernel32 or self._job_handle:
            return
        try:
            h_job = self._kernel32.CreateJobObjectW(None, None)
            if not h_job or h_job == wintypes.HANDLE(-1).value:
                return
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = self._kernel32.SetInformationJobObject(
                h_job,
                JOB_OBJECT_EXTENDED_LIMIT_INFO_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self._job_handle = h_job
            else:
                self._kernel32.CloseHandle(h_job)
        except Exception:
            pass

    def assign_process(self, pid: int) -> bool:
        if not self._kernel32 or not pid:
            return False
        with self._lock:
            if not self._job_handle:
                self._ensure_job_object()
            h_job = self._job_handle
        if not h_job:
            return False
        h_proc = None
        try:
            h_proc = self._kernel32.OpenProcess(
                PROCESS_SET_QUOTA | PROCESS_TERMINATE,
                False,
                int(pid),
            )
            if not h_proc:
                return False
            return bool(self._kernel32.AssignProcessToJobObject(h_job, h_proc))
        except Exception:
            return False
        finally:
            if h_proc:
                try:
                    self._kernel32.CloseHandle(h_proc)
                except Exception:
                    pass

    def spawn(self, args, **kwargs) -> Optional[subprocess.Popen]:
        if platform.system() == "Windows":
            existing_flags = kwargs.get("creationflags", 0) or 0
            kwargs["creationflags"] = existing_flags | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(args, **kwargs)
        if platform.system() == "Windows" and proc and proc.pid:
            self.assign_process(proc.pid)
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
            h_job = self._job_handle
            self._job_handle = None
        for proc in snapshot:
            try:
                if proc.poll() is None:
                    self.kill_process_tree(proc.pid)
            except Exception:
                pass
        if h_job and self._kernel32:
            try:
                self._kernel32.CloseHandle(h_job)
            except Exception:
                pass


proc_manager = SubprocessManager()