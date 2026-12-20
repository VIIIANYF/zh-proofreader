"""桌面版路径解析、标准流兜底与日志配置。

冻结态（PyInstaller）下资源位于 ``sys._MEIPASS``，用户数据位于 ``~/.zhproof``。
所有路径函数都要兼容源码运行、冻结运行与测试 monkeypatch 三种情况。
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import IO, Any

_DEVNULL_HANDLES: list[IO[str]] = []
_HANDLER_MARK = "_zhproof_desktop_file_handler"
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 3


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _frozen_meipass() -> Path | None:
    raw = getattr(sys, "_MEIPASS", None)
    if raw:
        return Path(raw)
    return None


def _exe_dir() -> Path:
    return Path(sys.executable).resolve().parent


def resource_root() -> Path:
    """只读资源根目录：冻结态为解包目录（无 ``_MEIPASS`` 时取 exe 所在目录）。"""
    if is_frozen():
        meipass = _frozen_meipass()
        if meipass is not None:
            return meipass
        return _exe_dir()
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    candidate = resource_root() / "zhproof" / "data"
    if candidate.is_dir():
        return candidate
    return Path(__file__).resolve().parents[1] / "data"


def bundled_addin_dir() -> Path:
    """随程序分发的 WPS 加载项目录。

    冻结态优先 ``_MEIPASS/wps-addin``，没有再找 exe 同级的 ``wps-addin``；
    非冻结态使用构建产物 ``wps-addin/dist``。
    """
    if is_frozen():
        meipass = _frozen_meipass()
        if meipass is not None:
            candidate = meipass / "wps-addin"
            if candidate.is_dir():
                return candidate
        exe_candidate = _exe_dir() / "wps-addin"
        if exe_candidate.is_dir():
            return exe_candidate
        if meipass is not None:
            return meipass / "wps-addin"
        return exe_candidate
    return Path(__file__).resolve().parents[2] / "wps-addin" / "dist"


def user_home_dir() -> Path:
    return Path.home() / ".zhproof"


def log_dir() -> Path:
    return user_home_dir() / "logs"


def log_file_path() -> Path:
    return log_dir() / "zhproof-desktop.log"


def default_pid_file() -> Path:
    return user_home_dir() / "zhproof-desktop.pid"


def default_jsaddons_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
    return base / "kingsoft" / "wps" / "jsaddons"


def ensure_stdio_streams() -> None:
    """PyInstaller ``console=False`` 下兜底为 devnull，绝不替换正常的 stdout/stderr。"""
    stdout_missing = sys.stdout is None
    stderr_missing = sys.stderr is None
    if not stdout_missing and not stderr_missing:
        return
    handle = open(os.devnull, "w", encoding="utf-8", errors="replace")
    # 模块级引用防止刚创建的句柄被 GC 关闭，导致后续 logging/print 写入失败。
    _DEVNULL_HANDLES.append(handle)
    if stdout_missing:
        sys.stdout = handle
    if stderr_missing:
        sys.stderr = handle


def configure_logging(verbose: bool = False, log_path: Path | None = None) -> Path:
    """配置滚动文件日志并返回日志文件路径；重复调用不会叠加 handler。"""
    target = Path(log_path) if log_path is not None else log_file_path()
    target = target.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger()
    root.setLevel(level)

    want = os.path.normcase(os.path.abspath(str(target)))
    kept: logging.Handler | None = None
    for handler in list(root.handlers):
        if not getattr(handler, _HANDLER_MARK, False):
            continue
        base = getattr(handler, "baseFilename", None)
        same = bool(base) and os.path.normcase(os.path.abspath(str(base))) == want
        if same and kept is None:
            kept = handler
            continue
        root.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # pragma: no cover - 关闭旧句柄失败不影响新日志
            pass

    if kept is None:
        kept = RotatingFileHandler(
            str(target),
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        setattr(kept, _HANDLER_MARK, True)
        kept.setFormatter(logging.Formatter(LOG_FORMAT))
        root.addHandler(kept)
    else:
        setattr(kept, _HANDLER_MARK, True)
    kept.setLevel(level)
    return target


def _reset_logging_for_tests() -> None:  # pragma: no cover - 仅测试辅助
    """移除本模块添加的 handler（测试清理用）。"""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            root.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass


def _debug_state() -> dict[str, Any]:  # pragma: no cover - 诊断辅助
    std = [s for s in (sys.stdout, sys.stderr) if s is not None]
    return {"is_frozen": is_frozen(), "resource_root": str(resource_root()), "stdio_ok": len(std) == 2}
