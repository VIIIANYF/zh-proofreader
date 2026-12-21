"""Windows 平台辅助：单实例互斥体、命名停止事件、PID 文件、进程校验与开机自启。

所有 Win32/注册表调用都有异常保护；非 Windows 环境或测试 mock 时可优雅降级。
PID 复用防护：强制结束前必须通过进程映像名校验（``is_expected_process``）。
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger("zhproof.desktop.win_utils")

DEFAULT_MUTEX_NAME = r"Local\zhproof_desktop_singleton"
DEFAULT_STOP_EVENT_NAME = r"Local\zhproof_desktop_stop_event"
RUN_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "zhproof"

ERROR_ALREADY_EXISTS = 183
ERROR_ACCESS_DENIED = 5

PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002
STILL_ACTIVE = 259
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
WAIT_FAILED = 0xFFFFFFFF
INFINITE = 0xFFFFFFFF

MB_OK = 0x00000000
MB_ICONINFORMATION = 0x00000040

PYTHON_EXPECTED_IMAGES = ("python.exe", "pythonw.exe")
DEFAULT_EXPECTED_IMAGES = ("zhproof-desktop.exe",) + PYTHON_EXPECTED_IMAGES

try:  # pragma: no cover - 平台相关导入
    import winreg as _winreg
except Exception:  # pragma: no cover - 非 Windows
    _winreg = None  # type: ignore[assignment]

# 测试可替换：既可传 reg_module 参数，也可 monkeypatch 本模块的 _reg_module。
_reg_module: Any = None


def _is_windows() -> bool:
    return os.name == "nt"


# ---------------------------------------------------------------------------
# kernel32 加载（延迟导入，避免非 Windows 环境导入失败）
# ---------------------------------------------------------------------------
_KERNEL32: Any = None
_KERNEL32_LOCK = threading.Lock()


def _kernel32() -> Any:
    global _KERNEL32
    if _KERNEL32 is None:
        with _KERNEL32_LOCK:
            if _KERNEL32 is None:
                lib = ctypes.WinDLL("kernel32", use_last_error=True)
                HANDLE = ctypes.c_void_p
                DWORD = ctypes.c_uint32
                BOOL = ctypes.c_int

                lib.CreateMutexW.argtypes = [ctypes.c_void_p, BOOL, ctypes.c_wchar_p]
                lib.CreateMutexW.restype = HANDLE
                lib.CreateEventW.argtypes = [ctypes.c_void_p, BOOL, BOOL, ctypes.c_wchar_p]
                lib.CreateEventW.restype = HANDLE
                lib.OpenEventW.argtypes = [DWORD, BOOL, ctypes.c_wchar_p]
                lib.OpenEventW.restype = HANDLE
                lib.SetEvent.argtypes = [HANDLE]
                lib.SetEvent.restype = BOOL
                lib.ResetEvent.argtypes = [HANDLE]
                lib.ResetEvent.restype = BOOL
                lib.WaitForSingleObject.argtypes = [HANDLE, DWORD]
                lib.WaitForSingleObject.restype = DWORD
                lib.CloseHandle.argtypes = [HANDLE]
                lib.CloseHandle.restype = BOOL
                lib.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
                lib.OpenProcess.restype = HANDLE
                lib.GetExitCodeProcess.argtypes = [HANDLE, ctypes.POINTER(DWORD)]
                lib.GetExitCodeProcess.restype = BOOL
                lib.QueryFullProcessImageNameW.argtypes = [
                    HANDLE,
                    DWORD,
                    ctypes.c_void_p,
                    ctypes.POINTER(DWORD),
                ]
                lib.QueryFullProcessImageNameW.restype = BOOL
                lib.TerminateProcess.argtypes = [HANDLE, ctypes.c_uint]
                lib.TerminateProcess.restype = BOOL
                _KERNEL32 = lib
    return _KERNEL32


def _close_handle(handle: Any) -> None:
    if not handle:
        return
    try:
        _kernel32().CloseHandle(handle)
    except Exception:  # pragma: no cover - 已退出进程或 mock 环境
        LOGGER.debug("CloseHandle 失败", exc_info=True)


def _win_error(error_code: int) -> OSError:
    try:
        return ctypes.WinError(error_code)
    except Exception:  # pragma: no cover
        return OSError(error_code, "Win32 error")


# ---------------------------------------------------------------------------
# 进程内命名事件兜底（非 Windows，或 CreateEventW 失败时）
# ---------------------------------------------------------------------------
_LOCAL_EVENTS: dict[str, list[Any]] = {}
_LOCAL_EVENTS_LOCK = threading.Lock()


def _local_event_register(name: str) -> threading.Event:
    with _LOCAL_EVENTS_LOCK:
        entry = _LOCAL_EVENTS.get(name)
        if entry is None:
            entry = [threading.Event(), 0]
            _LOCAL_EVENTS[name] = entry
        entry[1] += 1
        return entry[0]


def _local_event_unregister(name: str) -> None:
    with _LOCAL_EVENTS_LOCK:
        entry = _LOCAL_EVENTS.get(name)
        if entry is None:
            return
        entry[1] -= 1
        if entry[1] <= 0:
            _LOCAL_EVENTS.pop(name, None)


def _local_event_signal(name: str) -> bool:
    with _LOCAL_EVENTS_LOCK:
        entry = _LOCAL_EVENTS.get(name)
        if entry is None or entry[1] <= 0:
            return False
        entry[0].set()
        return True


# ---------------------------------------------------------------------------
# 单实例互斥体
# ---------------------------------------------------------------------------
class SingleInstanceMutex:
    """命名互斥体：首个实例获得，重复实例被拒绝；release 后可重新获得。"""

    def __init__(self, name: str = DEFAULT_MUTEX_NAME) -> None:
        self.name = str(name)
        self.acquired = False
        self.last_error: int | None = None
        self._handle: Any = None
        self._lock_fd: int | None = None
        self._lock = threading.RLock()

    def acquire(self) -> bool:
        with self._lock:
            if self.acquired:
                return True
            if not _is_windows():
                return self._acquire_posix()
            k32 = _kernel32()
            ctypes.set_last_error(0)
            handle = k32.CreateMutexW(None, False, self.name)
            error_code = ctypes.get_last_error()
            self.last_error = error_code or None
            if not handle:
                raise _win_error(error_code or 1)
            if error_code == ERROR_ALREADY_EXISTS:
                # 名称已存在：本进程不是首个实例，立即关闭自己的句柄。
                _close_handle(handle)
                self._handle = None
                self.acquired = False
                return False
            self._handle = handle
            self.acquired = True
            return True

    def _acquire_posix(self) -> bool:
        """POSIX 降级：用 /tmp 下的 flock 文件实现跨进程互斥。"""
        try:
            import fcntl
        except ImportError:  # pragma: no cover
            self.acquired = True
            return True
        digest = hashlib.sha256(self.name.encode("utf-8")).hexdigest()[:20]
        lock_path = Path(tempfile.gettempdir()) / f"zhproof_mutex_{digest}.lock"
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                os.close(fd)
            except OSError:
                pass
            self.acquired = False
            return False
        self._lock_fd = fd
        self.acquired = True
        return True

    def release(self) -> None:
        with self._lock:
            if self._handle:
                _close_handle(self._handle)
                self._handle = None
            if self._lock_fd is not None:
                try:
                    import fcntl

                    fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
                except Exception:  # pragma: no cover
                    pass
                try:
                    os.close(self._lock_fd)
                except OSError:  # pragma: no cover
                    pass
                self._lock_fd = None
            self.acquired = False

    close = release

    def __enter__(self) -> "SingleInstanceMutex":
        if not self.acquired:
            self.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()

    def __del__(self) -> None:  # pragma: no cover - 解释器退出路径
        try:
            self.release()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 命名停止事件
# ---------------------------------------------------------------------------
class StopEvent:
    """可被其它进程触发的命名事件，支持手动重置、等待与关闭。"""

    def __init__(self, name: str = DEFAULT_STOP_EVENT_NAME, manual_reset: bool = True) -> None:
        self.name = str(name)
        self.manual_reset = bool(manual_reset)
        self.last_error: int | None = None
        self._handle: Any = None
        self._closed = False
        self._local: threading.Event
        self._uses_local = False
        self._lock = threading.RLock()
        if _is_windows():
            try:
                k32 = _kernel32()
                ctypes.set_last_error(0)
                handle = k32.CreateEventW(None, self.manual_reset, False, self.name)
                error_code = ctypes.get_last_error()
                if handle:
                    # 名称已存在（ERROR_ALREADY_EXISTS）属正常情况：打开的是同一事件对象。
                    self._handle = handle
                    self._local = threading.Event()
                    self.last_error = error_code or None
                    return
                self.last_error = error_code or None
                LOGGER.warning("CreateEventW 失败，退化为进程内事件：%s", error_code)
            except Exception:  # pragma: no cover - Win32 不可用
                LOGGER.warning("创建命名停止事件异常，退化为进程内事件", exc_info=True)
        self._uses_local = True
        self._local = _local_event_register(self.name)

    # -- 操作 ---------------------------------------------------------------
    def set(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._handle:
                try:
                    return bool(_kernel32().SetEvent(self._handle))
                except Exception:  # pragma: no cover
                    LOGGER.debug("SetEvent 失败", exc_info=True)
                    return False
            self._local.set()
            return True

    signal = set

    def reset(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._handle:
                try:
                    return bool(_kernel32().ResetEvent(self._handle))
                except Exception:  # pragma: no cover
                    LOGGER.debug("ResetEvent 失败", exc_info=True)
                    return False
            self._local.clear()
            return True

    def is_set(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._handle:
                try:
                    return _kernel32().WaitForSingleObject(self._handle, 0) == WAIT_OBJECT_0
                except Exception:  # pragma: no cover
                    return False
            return self._local.is_set()

    def wait(self, timeout: float | None = None) -> bool:
        if self._closed:
            return False
        if self._handle:
            if timeout is None:
                milliseconds = INFINITE
            else:
                try:
                    milliseconds = max(0, int(float(timeout) * 1000))
                except (TypeError, ValueError):
                    milliseconds = 0
            try:
                result = _kernel32().WaitForSingleObject(self._handle, milliseconds)
            except Exception:  # pragma: no cover
                LOGGER.debug("WaitForSingleObject 失败", exc_info=True)
                return False
            return result == WAIT_OBJECT_0
        try:
            return self._local.wait(timeout)
        except Exception:  # pragma: no cover
            return False

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._handle:
                _close_handle(self._handle)
                self._handle = None
            if self._uses_local:
                _local_event_unregister(self.name)

    def __enter__(self) -> "StopEvent":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:  # pragma: no cover - 解释器退出路径
        try:
            self.close()
        except Exception:
            pass


def signal_stop_event(name: str = DEFAULT_STOP_EVENT_NAME) -> bool:
    """触发已存在的命名停止事件；事件不存在时返回 False（不会新建）。"""
    if _is_windows():
        try:
            k32 = _kernel32()
            handle = k32.OpenEventW(EVENT_MODIFY_STATE | SYNCHRONIZE, False, str(name))
            if handle:
                try:
                    return bool(k32.SetEvent(handle))
                finally:
                    _close_handle(handle)
        except Exception:  # pragma: no cover
            LOGGER.debug("OpenEventW/SetEvent 失败", exc_info=True)
    return _local_event_signal(str(name))


# ---------------------------------------------------------------------------
# PID 文件
# ---------------------------------------------------------------------------
def write_pid_file(pid_file: Path, pid: int | None = None, extra: dict | None = None) -> dict[str, Any]:
    path = Path(pid_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    value = int(pid if pid is not None else os.getpid())
    if value <= 0:
        raise ValueError(f"无效的 PID：{value}")
    payload: dict[str, Any] = {"pid": value, "started_at": time.time()}
    if extra:
        for key, item in dict(extra).items():
            if key != "pid":
                payload[key] = item
    payload["pid"] = value
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            try:
                os.unlink(temp_name)
            except OSError:  # pragma: no cover
                pass
    return payload


def read_pid_file(pid_file: Path) -> dict | None:
    path = Path(pid_file)
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if isinstance(data, int) and not isinstance(data, bool):
        data = {"pid": data}
    if not isinstance(data, dict):
        return None
    try:
        value = int(data.get("pid"))
    except (TypeError, ValueError):
        return None
    if isinstance(data.get("pid"), bool) or value <= 0:
        return None
    payload = dict(data)
    payload["pid"] = value
    return payload


def remove_pid_file(pid_file: Path, expected_pid: int | None = None) -> bool:
    """删除 PID 文件；传入 expected_pid 时只有内容匹配才删除（防误删他人文件）。"""
    path = Path(pid_file)
    if expected_pid is not None:
        data = read_pid_file(path)
        if data is None or int(data.get("pid", 0)) != int(expected_pid):
            return False
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        LOGGER.warning("删除 PID 文件失败：%s", path, exc_info=True)
        return False


# ---------------------------------------------------------------------------
# 进程校验 / 结束
# ---------------------------------------------------------------------------
def is_pid_running(pid: int) -> bool:
    try:
        value = int(pid)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    if value == os.getpid():
        return True
    if not _is_windows():
        try:
            os.kill(value, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True
    k32 = _kernel32()
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, value)
    if not handle:
        return ctypes.get_last_error() == ERROR_ACCESS_DENIED
    try:
        exit_code = ctypes.c_uint32(0)
        if k32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return int(exit_code.value) == STILL_ACTIVE
        return True
    finally:
        _close_handle(handle)


def _query_process_image_name(pid: int) -> str | None:
    if not _is_windows():
        try:
            return Path(f"/proc/{int(pid)}/exe").resolve().name
        except OSError:
            return None
    k32 = _kernel32()
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_uint32(len(buffer))
        ok = k32.QueryFullProcessImageNameW(
            handle,
            0,
            ctypes.cast(buffer, ctypes.c_void_p),
            ctypes.byref(size),
        )
        if not ok:
            return None
        return buffer.value or None
    finally:
        _close_handle(handle)


def is_expected_process(pid: int, expected_image_names: tuple[str, ...]) -> bool:
    """PID 的映像名是否在预期集合内（大小写不敏感），防止 PID 复用误杀。"""
    expected = {str(name).strip().lower() for name in expected_image_names if str(name).strip()}
    if not expected:
        return False
    image = _query_process_image_name(pid)
    if not image:
        return False
    normalized = str(image).replace("/", "\\")
    basename = normalized.rsplit("\\", 1)[-1].lower()
    return basename in expected or normalized.lower() in expected


def _terminate_process(pid: int) -> bool:
    if not _is_windows():
        try:
            os.kill(int(pid), 15)
            return True
        except OSError:
            return False
    k32 = _kernel32()
    handle = k32.OpenProcess(
        PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
        False,
        int(pid),
    )
    if not handle:
        return False
    try:
        return bool(k32.TerminateProcess(handle, 1))
    finally:
        _close_handle(handle)


def _wait_for_pid_exit(pid: int, timeout_seconds: float) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout_seconds))
    while True:
        if not is_pid_running(pid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _cleanup_stale_pid_file(pid_path: Path | None) -> None:
    """删除损坏或指向已退出进程的 PID 文件；仍指向运行中进程时保留。"""
    if pid_path is None or not pid_path.exists():
        return
    current = read_pid_file(pid_path)
    if current is None:
        remove_pid_file(pid_path)
        return
    value = int(current.get("pid", 0))
    if not is_pid_running(value):
        remove_pid_file(pid_path, expected_pid=value)


def stop_running_instance(
    stop_event_name: str = DEFAULT_STOP_EVENT_NAME,
    pid_file: Path | None = None,
    timeout_seconds: float = 5.0,
    expected_images: tuple[str, ...] = DEFAULT_EXPECTED_IMAGES,
) -> dict[str, Any]:
    """优雅停止运行中的实例；超时且映像校验通过时才允许强制结束该 PID。"""
    pid_path = Path(pid_file) if pid_file is not None else None
    data = read_pid_file(pid_path) if pid_path is not None else None
    pid: int | None = int(data["pid"]) if data else None
    signaled = bool(signal_stop_event(stop_event_name))
    timeout = max(0.0, float(timeout_seconds))
    result: dict[str, Any] = {
        "ok": False,
        "signaled": signaled,
        "pid": pid,
        "exited": False,
        "forced": False,
        "message": "",
    }

    if pid is None or not is_pid_running(pid):
        if pid is None and signaled:
            # 没有 PID 文件但事件确实触发了：短暂等待实例自行退出；
            # 期间实例若写出 PID 文件则继续跟踪它的退出。
            deadline = time.monotonic() + 0.3
            while time.monotonic() < deadline:
                time.sleep(0.05)
                if pid_path is not None:
                    late = read_pid_file(pid_path)
                    if late and is_pid_running(int(late.get("pid", 0))):
                        pid = int(late["pid"])
                        result["pid"] = pid
                        break
            if pid is None:
                _cleanup_stale_pid_file(pid_path)
                result.update(
                    ok=True,
                    exited=True,
                    message="已发送停止信号；未找到 PID 文件，无法进一步确认退出状态。",
                )
                return result
        else:
            if pid is not None:
                if pid_path is not None:
                    remove_pid_file(pid_path, expected_pid=pid)
                result.update(
                    ok=True,
                    exited=True,
                    message="zhproof 实例已退出，已清理过期 PID 文件。",
                )
            else:
                _cleanup_stale_pid_file(pid_path)
                result.update(ok=True, exited=True, message="未发现正在运行的 zhproof 实例。")
            return result

    # 有运行中的目标 PID：等待停止事件生效。
    if _wait_for_pid_exit(pid, timeout):
        if pid_path is not None:
            remove_pid_file(pid_path, expected_pid=pid)
        result.update(ok=True, exited=True, message="zhproof 实例已优雅停止。")
        return result

    # 超时：只有通过映像名校验才允许强制结束，避免 PID 复用误杀无关进程。
    if not is_expected_process(pid, expected_images):
        result.update(
            exited=not is_pid_running(pid),
            message="PID 与 zhproof 预期进程映像不符或无法校验，已拒绝强制结束以防误杀。",
        )
        return result
    if not _terminate_process(pid):
        result.update(
            exited=not is_pid_running(pid),
            message="停止信号超时，且强制结束进程失败。",
        )
        return result
    result["forced"] = True
    exited = _wait_for_pid_exit(pid, max(1.0, min(timeout if timeout > 0 else 1.0, 5.0)))
    if exited and pid_path is not None:
        remove_pid_file(pid_path, expected_pid=pid)
    result.update(
        ok=bool(exited),
        exited=bool(exited),
        message=(
            "停止信号超时，已强制结束通过映像校验的 zhproof 实例。"
            if exited
            else "已终止目标进程，但未能在等待时间内确认其退出。"
        ),
    )
    return result


# ---------------------------------------------------------------------------
# 开机自启（HKCU\...\Run）
# ---------------------------------------------------------------------------
def _resolve_reg_module(reg_module: Any = None) -> Any:
    if reg_module is not None:
        return reg_module
    if _reg_module is not None:
        return _reg_module
    return _winreg


def build_autostart_command(executable: Path | None = None) -> str:
    """生成开机自启命令行：冻结态直接运行 exe，源码态用 pythonw/python -m。"""
    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        exe = Path(executable) if executable is not None else Path(sys.executable)
        return f'"{exe}" --background'
    if executable is not None:
        interpreter = Path(executable)
    else:
        current = Path(sys.executable)
        candidate = current.with_name("pythonw.exe")
        interpreter = candidate if candidate.is_file() else current
    return f'"{interpreter}" -m zhproof.desktop --background'


def _reg_open_key(reg: Any, access: int) -> Any:
    try:
        return reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, access)
    except TypeError:  # 兼容只接受 (root, path) 的简化假注册表
        return reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_REG_KEY)


def _reg_close_key(reg: Any, key: Any) -> None:
    if key is None:
        return
    try:
        reg.CloseKey(key)
    except Exception:  # pragma: no cover - 句柄关闭失败无需中断流程
        pass


def is_autostart_enabled(value_name: str = RUN_VALUE_NAME, reg_module: Any = None) -> bool:
    reg = _resolve_reg_module(reg_module)
    if reg is None:
        return False
    key = None
    try:
        key = _reg_open_key(reg, getattr(reg, "KEY_READ", 0x20019))
        value, _value_type = reg.QueryValueEx(key, value_name)
        return bool(str(value).strip())
    except FileNotFoundError:
        return False
    except OSError as exc:
        LOGGER.debug("查询开机自启失败：%s", exc)
        return False
    except Exception as exc:  # pragma: no cover - 假注册表/异常环境兜底
        LOGGER.debug("查询开机自启异常：%s", exc)
        return False
    finally:
        _reg_close_key(reg, key)


def set_autostart_enabled(
    enabled: bool,
    command: str | None = None,
    value_name: str = RUN_VALUE_NAME,
    reg_module: Any = None,
) -> bool:
    reg = _resolve_reg_module(reg_module)
    if reg is None:
        return False
    key = None
    try:
        if enabled:
            text = str(command if command is not None else build_autostart_command()).strip()
            if not text:
                return False
            set_access = getattr(reg, "KEY_SET_VALUE", 0x0002)
            try:
                key = _reg_open_key(reg, set_access)
            except FileNotFoundError:
                creator = getattr(reg, "CreateKeyEx", None) or getattr(reg, "CreateKey", None)
                if creator is None:  # pragma: no cover
                    return False
                try:
                    key = creator(reg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, set_access)
                except TypeError:  # 兼容简化假注册表
                    key = creator(reg.HKEY_CURRENT_USER, RUN_REG_KEY)
            reg.SetValueEx(key, value_name, 0, getattr(reg, "REG_SZ", 1), text)
            return True
        try:
            key = _reg_open_key(reg, getattr(reg, "KEY_SET_VALUE", 0x0002))
        except FileNotFoundError:
            return True
        try:
            reg.DeleteValue(key, value_name)
        except FileNotFoundError:
            pass
        return True
    except OSError as exc:
        LOGGER.warning("设置开机自启失败：%s", exc)
        return False
    except Exception as exc:  # pragma: no cover - 假注册表异常兜底
        LOGGER.warning("设置开机自启异常：%s", exc)
        return False
    finally:
        _reg_close_key(reg, key)


# ---------------------------------------------------------------------------
# 消息框
# ---------------------------------------------------------------------------
def _show_message_box(title: str, message: str) -> int:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
    user32.MessageBoxW.restype = ctypes.c_int
    return int(user32.MessageBoxW(None, str(message), str(title), MB_OK | MB_ICONINFORMATION))


def show_info_message(title: str, message: str) -> None:
    """弹出信息提示框；任何异常都吞掉，绝不阻断后台启动流程。"""
    try:
        if not _is_windows():
            return
        _show_message_box(title, message)
    except Exception:  # pragma: no cover - 无桌面/无权限环境
        LOGGER.debug("显示提示框失败", exc_info=True)


# ---------------------------------------------------------------------------
# 原生文件 / 文件夹资源管理器选择对话框（纯 Win32 ctypes，不依赖 tkinter）
# ---------------------------------------------------------------------------
_VALID_PICK_MODES = {"file", "files", "folder", "save"}

OFN_OVERWRITEPROMPT = 0x00000002
OFN_NOCHANGEDIR = 0x00000008
OFN_ALLOWMULTISELECT = 0x00000200
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_EXPLORER = 0x00080000

COINIT_APARTMENTTHREADED = 0x02
COINIT_DISABLE_OLE1DDE = 0x04
CLSCTX_INPROC_SERVER = 0x01
FOS_PICKFOLDERS = 0x00000020
FOS_FORCEFILESYSTEM = 0x00000040
FOS_NOCHANGEDIR = 0x00000008
SIGDN_FILESYSPATH = 0x80058000
HRESULT_CANCELLED = 0x800704C7
S_OK = 0
S_FALSE = 1

BIF_RETURNONLYFSDIRS = 0x0001
BIF_NEWDIALOGSTYLE = 0x0040


def _parse_ofn_multiselect_buffer(raw_chars: str) -> list[str]:
    """解析 GetOpenFileNameW(OFN_EXPLORER) 返回的以 NUL 分隔、双 NUL 结尾的缓冲区。"""
    if not raw_chars:
        return []
    parts: list[str] = []
    start = 0
    length = len(raw_chars)
    while start < length:
        end = raw_chars.find("\0", start)
        if end == -1:
            token = raw_chars[start:]
            if token:
                parts.append(token)
            break
        if end == start:
            break
        parts.append(raw_chars[start:end])
        start = end + 1
    if not parts:
        return []
    if len(parts) == 1:
        return [parts[0]]
    base_dir = Path(parts[0])
    return [str(base_dir / name) for name in parts[1:] if name]


def _normalize_filters(filters: list[tuple[str, str]] | None) -> list[tuple[str, str]]:
    normalized: list[tuple[str, str]] = []
    if filters:
        for item in filters:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            label = str(item[0] or "").strip()
            pattern = str(item[1] or "").strip()
            if label and pattern:
                normalized.append((label, pattern))
    if not normalized:
        normalized.append(("所有文件 (*.*)", "*.*"))
    return normalized


def _build_filter_string(filters: list[tuple[str, str]] | None) -> str:
    pairs = _normalize_filters(filters)
    chunks: list[str] = []
    for label, pattern in pairs:
        chunks.append(label)
        chunks.append(pattern)
    return "\0".join(chunks) + "\0\0"


def _run_common_file_dialog(
    mode: str,
    hwnd_owner: Any,
    title: str,
    initial_dir: str,
    filters: list[tuple[str, str]] | None,
    default_name: str,
    default_ext: str,
) -> dict[str, Any]:
    from ctypes import wintypes

    class OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD),
            ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", ctypes.c_void_p),
            ("lpstrCustomFilter", ctypes.c_void_p),
            ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD),
            ("lpstrFile", ctypes.c_void_p),
            ("nMaxFile", wintypes.DWORD),
            ("lpstrFileTitle", ctypes.c_void_p),
            ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR),
            ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD),
            ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p),
            ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD),
        ]

    buf_size = 65536
    file_buf = ctypes.create_unicode_buffer(buf_size)
    if default_name:
        file_buf.value = str(default_name)[: buf_size - 1]
    filter_buf = ctypes.create_unicode_buffer(_build_filter_string(filters))
    title_buf = ctypes.create_unicode_buffer(str(title)) if title else None
    init_dir_str = str(initial_dir or "").strip()
    if init_dir_str:
        init_candidate = Path(init_dir_str).expanduser()
        if init_candidate.is_file():
            init_candidate = init_candidate.parent
        init_dir_buf = ctypes.create_unicode_buffer(str(init_candidate)) if init_candidate.is_dir() else None
    else:
        init_dir_buf = None
    ext_clean = str(default_ext or "").strip().lstrip(".")
    def_ext_buf = ctypes.create_unicode_buffer(ext_clean) if ext_clean else None

    flags = OFN_EXPLORER | OFN_NOCHANGEDIR | OFN_PATHMUSTEXIST
    if mode in ("file", "files"):
        flags |= OFN_FILEMUSTEXIST
    if mode == "files":
        flags |= OFN_ALLOWMULTISELECT
    elif mode == "save":
        flags |= OFN_OVERWRITEPROMPT

    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = hwnd_owner or None
    ofn.lpstrFilter = ctypes.addressof(filter_buf)
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.addressof(file_buf)
    ofn.nMaxFile = buf_size
    ofn.lpstrInitialDir = init_dir_buf.value if init_dir_buf is not None else None
    ofn.lpstrTitle = title_buf.value if title_buf is not None else None
    ofn.Flags = flags
    ofn.lpstrDefExt = def_ext_buf.value if def_ext_buf is not None else None

    comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
    comdlg32.GetOpenFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
    comdlg32.GetOpenFileNameW.restype = wintypes.BOOL
    comdlg32.GetSaveFileNameW.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
    comdlg32.GetSaveFileNameW.restype = wintypes.BOOL
    comdlg32.CommDlgExtendedError.argtypes = []
    comdlg32.CommDlgExtendedError.restype = wintypes.DWORD

    if mode == "save":
        ok = bool(comdlg32.GetSaveFileNameW(ctypes.byref(ofn)))
    else:
        ok = bool(comdlg32.GetOpenFileNameW(ctypes.byref(ofn)))

    if not ok:
        err = int(comdlg32.CommDlgExtendedError())
        if err == 0:
            return {"ok": True, "canceled": True, "path": "", "paths": []}
        raise RuntimeError(f"打开系统文件对话框失败（错误码 0x{err:04X}）。")

    if mode == "files":
        paths = _parse_ofn_multiselect_buffer(file_buf[:buf_size])
    else:
        single = file_buf.value.strip()
        paths = [single] if single else []
    return {
        "ok": True,
        "canceled": not paths,
        "path": paths[0] if paths else "",
        "paths": paths,
    }


def _guid_from_string(text: str) -> ctypes.Structure:
    import uuid

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    parsed = uuid.UUID(text)
    raw = parsed.bytes_le
    guid = GUID()
    ctypes.memmove(ctypes.byref(guid), raw, 16)
    return guid


def _com_vtable_call(obj_ptr: Any, index: int, restype: Any, argtypes: list[Any], *args: Any) -> Any:
    vtable = ctypes.cast(obj_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    fn = fn_type(vtable[index])
    return fn(obj_ptr, *args)


def _run_folder_dialog_com(hwnd_owner: Any, title: str, initial_dir: str) -> dict[str, Any]:
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    clsid = _guid_from_string("{DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7}")
    iid_dialog = _guid_from_string("{d57c7288-d4ad-4768-be02-9d969532d960}")
    iid_item = _guid_from_string("{43826d1e-e718-42ee-bc55-a1e261c37bfe}")

    dialog_ptr = ctypes.c_void_p()
    ole32.CoCreateInstance.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_int32
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None

    hr = int(
        ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            CLSCTX_INPROC_SERVER,
            ctypes.byref(iid_dialog),
            ctypes.byref(dialog_ptr),
        )
    )
    if hr < 0 or not dialog_ptr.value:
        raise RuntimeError(f"CoCreateInstance(IFileOpenDialog) failed: 0x{hr & 0xFFFFFFFF:08X}")

    item_ptr = ctypes.c_void_p()
    init_item_ptr = ctypes.c_void_p()
    name_ptr = ctypes.c_void_p()
    try:
        opts = ctypes.c_uint32(0)
        # GetOptions (vtable index 10)
        hr_opts = int(_com_vtable_call(dialog_ptr, 10, ctypes.c_int32, [ctypes.POINTER(ctypes.c_uint32)], ctypes.byref(opts)))
        new_opts = (opts.value if hr_opts >= 0 else 0) | FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR
        # SetOptions (vtable index 9)
        _com_vtable_call(dialog_ptr, 9, ctypes.c_int32, [ctypes.c_uint32], new_opts)
        if title:
            # SetTitle (vtable index 17)
            _com_vtable_call(dialog_ptr, 17, ctypes.c_int32, [ctypes.c_wchar_p], str(title))
        init_dir_str = str(initial_dir or "").strip()
        if init_dir_str:
            init_candidate = Path(init_dir_str).expanduser()
            if init_candidate.is_file():
                init_candidate = init_candidate.parent
            if init_candidate.is_dir():
                shell32.SHCreateItemFromParsingName.argtypes = [
                    ctypes.c_wchar_p,
                    ctypes.c_void_p,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ]
                shell32.SHCreateItemFromParsingName.restype = ctypes.c_int32
                hr_init = int(
                    shell32.SHCreateItemFromParsingName(
                        str(init_candidate),
                        None,
                        ctypes.byref(iid_item),
                        ctypes.byref(init_item_ptr),
                    )
                )
                if hr_init >= 0 and init_item_ptr.value:
                    # SetFolder (vtable index 12)
                    _com_vtable_call(dialog_ptr, 12, ctypes.c_int32, [ctypes.c_void_p], init_item_ptr)

        # Show (vtable index 3)
        hr_show = int(_com_vtable_call(dialog_ptr, 3, ctypes.c_int32, [ctypes.c_void_p], hwnd_owner or None))
        if hr_show < 0:
            if (hr_show & 0xFFFFFFFF) == HRESULT_CANCELLED:
                return {"ok": True, "canceled": True, "path": "", "paths": []}
            raise RuntimeError(f"IFileOpenDialog.Show failed: 0x{hr_show & 0xFFFFFFFF:08X}")

        # GetResult (vtable index 20)
        hr_res = int(_com_vtable_call(dialog_ptr, 20, ctypes.c_int32, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(item_ptr)))
        if hr_res < 0 or not item_ptr.value:
            return {"ok": True, "canceled": True, "path": "", "paths": []}

        # IShellItem::GetDisplayName (vtable index 5)
        hr_name = int(
            _com_vtable_call(
                item_ptr,
                5,
                ctypes.c_int32,
                [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
                SIGDN_FILESYSPATH,
                ctypes.byref(name_ptr),
            )
        )
        if hr_name < 0 or not name_ptr.value:
            raise RuntimeError(f"IShellItem.GetDisplayName failed: 0x{hr_name & 0xFFFFFFFF:08X}")
        selected = ctypes.wstring_at(name_ptr.value).strip()
        return {
            "ok": True,
            "canceled": not selected,
            "path": selected,
            "paths": [selected] if selected else [],
        }
    finally:
        if name_ptr.value:
            ole32.CoTaskMemFree(name_ptr)
        if item_ptr.value:
            _com_vtable_call(item_ptr, 2, ctypes.c_uint32, [])
        if init_item_ptr.value:
            _com_vtable_call(init_item_ptr, 2, ctypes.c_uint32, [])
        if dialog_ptr.value:
            _com_vtable_call(dialog_ptr, 2, ctypes.c_uint32, [])


def _run_folder_dialog_legacy(hwnd_owner: Any, title: str) -> dict[str, Any]:
    from ctypes import wintypes

    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wintypes.HWND),
            ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", ctypes.c_void_p),
            ("lpszTitle", wintypes.LPCWSTR),
            ("ulFlags", wintypes.UINT),
            ("lpfn", ctypes.c_void_p),
            ("lParam", wintypes.LPARAM),
            ("iImage", ctypes.c_int),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None

    display_buf = ctypes.create_unicode_buffer(1024)
    bi = BROWSEINFOW()
    bi.hwndOwner = hwnd_owner or None
    bi.pszDisplayName = ctypes.addressof(display_buf)
    bi.lpszTitle = str(title or "请选择文件夹")
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE

    pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
    if not pidl:
        return {"ok": True, "canceled": True, "path": "", "paths": []}
    try:
        path_buf = ctypes.create_unicode_buffer(32768)
        ok = bool(shell32.SHGetPathFromIDListW(pidl, ctypes.addressof(path_buf)))
        selected = path_buf.value.strip() if ok else ""
        return {
            "ok": True,
            "canceled": not selected,
            "path": selected,
            "paths": [selected] if selected else [],
        }
    finally:
        ole32.CoTaskMemFree(pidl)


def pick_path(
    mode: str = "file",
    *,
    title: str = "",
    initial_dir: str = "",
    filters: list[tuple[str, str]] | None = None,
    default_name: str = "",
    default_ext: str = "",
) -> dict[str, Any]:
    """弹出 Windows 原生文件/目录/保存资源管理器对话框，返回选中的真实路径。"""
    normalized_mode = str(mode or "file").strip().lower()
    if normalized_mode not in _VALID_PICK_MODES:
        raise ValueError(f"不支持的对话框模式：{mode!r}（可选：{sorted(_VALID_PICK_MODES)}）")
    if not _is_windows():
        raise RuntimeError("原生文件选择对话框仅支持 Windows。")

    outcome: dict[str, Any] = {}
    error_holder: list[BaseException] = []

    def _worker() -> None:
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_int32
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None

        hr_com = int(ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE))
        need_uninit = hr_com in (S_OK, S_FALSE)
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.argtypes = []
            user32.GetForegroundWindow.restype = ctypes.c_void_p
            hwnd_owner = user32.GetForegroundWindow()

            if normalized_mode == "folder":
                try:
                    result = _run_folder_dialog_com(hwnd_owner, title, initial_dir)
                except Exception as exc:
                    LOGGER.warning("IFileOpenDialog 失败，回退至 SHBrowseForFolderW：%s", exc)
                    result = _run_folder_dialog_legacy(hwnd_owner, title)
            else:
                result = _run_common_file_dialog(
                    normalized_mode,
                    hwnd_owner,
                    title,
                    initial_dir,
                    filters,
                    default_name,
                    default_ext,
                )
            outcome.update(result)
        except BaseException as exc:  # pragma: no cover - GUI 线程异常回传
            error_holder.append(exc)
        finally:
            if need_uninit:
                ole32.CoUninitialize()

    thread = threading.Thread(target=_worker, name="zhproof-file-picker", daemon=True)
    thread.start()
    thread.join()
    if error_holder:
        raise error_holder[0]
    return outcome
