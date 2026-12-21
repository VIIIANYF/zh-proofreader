"""zhproof 桌面托盘守护 CLI。

支持 ``--no-tray`` 无界面守护（自动化测试/无桌面环境）、系统托盘模式，以及
``--status`` / ``--install-addin`` / ``--uninstall-addin`` / ``--stop-running`` 等管理命令。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from .. import __version__
from . import paths, win_utils, wps_addin
from .service import ManagedServerController, probe_health

LOGGER = logging.getLogger("zhproof.desktop")

STATUS_LABELS = {
    "running": "运行中",
    "external": "外部服务",
    "port_conflict": "端口冲突",
    "stopped": "已停止",
    "starting": "启动中",
    "error": "启动失败",
}


def _status_label(status: str) -> str:
    return STATUS_LABELS.get(status, "已停止")


def _print_json(payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        print(text)
        sys.stdout.flush()
    except UnicodeEncodeError:
        # 终端编码不支持中文时的兜底，保持 JSON 可解析。
        print(json.dumps(payload, ensure_ascii=True, indent=2))
        sys.stdout.flush()
    except Exception:  # pragma: no cover - stdout 被关闭等极端情况
        LOGGER.debug("输出 JSON 失败", exc_info=True)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zhproof-desktop",
        description="zhproof 桌面托盘守护：本地校对服务 + WPS 加载项安全管理运行时",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--background",
        action="store_true",
        help="静默启动；已有实例运行时不弹出提示框，直接返回 0",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="无 GUI 托盘模式运行托管服务，监听命名停止事件（自动化测试使用）",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--install-addin", action="store_true", help="安装/更新 WPS 加载项并输出 JSON")
    group.add_argument("--uninstall-addin", action="store_true", help="卸载 WPS 加载项并输出 JSON")
    group.add_argument("--stop-running", action="store_true", help="停止正在运行的 zhproof 实例并输出 JSON")
    group.add_argument("--status", action="store_true", help="输出运行状态 JSON")
    parser.add_argument("--mutex-name", default=win_utils.DEFAULT_MUTEX_NAME)
    parser.add_argument("--stop-event-name", default=win_utils.DEFAULT_STOP_EVENT_NAME)
    parser.add_argument("--pid-file", default=None)
    parser.add_argument("--source-dir", default=None, help="WPS 加载项源目录（默认随包分发的目录）")
    parser.add_argument("--jsaddons-dir", default=None, help="WPS jsaddons 目录（默认 %%APPDATA%% 下目录）")
    parser.add_argument("--version", default=None, help="配合 addin 命令/自动检查使用的加载项版本")
    parser.add_argument("--config", default=None, help="provider 配置文件")
    parser.add_argument("--prompts", default=None, help="提示词预设文件")
    parser.add_argument("--rag-db", default=None, help="知识库 SQLite 文件")
    parser.add_argument("--token", default="", help="可选的本地 API token")
    parser.add_argument("--verbose", action="store_true")
    return parser


def _optional_path(value: str | None) -> Path | None:
    if value is None or str(value).strip() == "":
        return None
    return Path(str(value)).expanduser()


# ---------------------------------------------------------------------------
# 管理命令
# ---------------------------------------------------------------------------
def _cmd_install_addin(args: argparse.Namespace) -> int:
    try:
        result = wps_addin.install_addin(
            source_dir=_optional_path(args.source_dir),
            jsaddons_dir=_optional_path(args.jsaddons_dir),
            version=args.version or __version__,
        )
    except Exception as exc:
        result = {"ok": False, "name": wps_addin.ADDIN_NAME, "error": str(exc)}
    ok = bool(result.get("ok"))
    _print_json(result)
    return 0 if ok else 1


def _cmd_uninstall_addin(args: argparse.Namespace) -> int:
    try:
        result = wps_addin.uninstall_addin(jsaddons_dir=_optional_path(args.jsaddons_dir))
    except Exception as exc:
        result = {"ok": False, "name": wps_addin.ADDIN_NAME, "error": str(exc)}
    ok = bool(result.get("ok"))
    _print_json(result)
    return 0 if ok else 1


def _cmd_stop_running(args: argparse.Namespace) -> int:
    pid_file = _optional_path(args.pid_file) or paths.default_pid_file()
    try:
        result = win_utils.stop_running_instance(args.stop_event_name, pid_file)
    except Exception as exc:
        result = {
            "ok": False,
            "signaled": False,
            "pid": None,
            "exited": False,
            "forced": False,
            "message": str(exc),
        }
    _print_json(result)
    return 0 if result.get("ok") else 1


def _cmd_status(args: argparse.Namespace) -> int:
    jsaddons_dir = _optional_path(args.jsaddons_dir)
    health = probe_health(args.host, args.port)
    try:
        addin = wps_addin.get_addin_status(jsaddons_dir, version=args.version)
    except Exception as exc:  # pragma: no cover - 状态命令永不因检测失败而崩溃
        addin = {"installed": False, "error": str(exc)}
    try:
        autostart = bool(win_utils.is_autostart_enabled())
    except Exception:  # pragma: no cover
        autostart = False
    payload = {
        "version": __version__,
        "frozen": paths.is_frozen(),
        "host": args.host,
        "port": args.port,
        "server_running": bool(isinstance(health, dict) and health.get("service") == "zhproof"),
        "health": health,
        "addin": addin,
        "autostart": autostart,
        "log_file": str(paths.log_file_path()),
    }
    _print_json(payload)
    return 0


# ---------------------------------------------------------------------------
# 正常启动 / 托盘
# ---------------------------------------------------------------------------
def _wait_for_stop(stop_event: win_utils.StopEvent) -> None:
    while not stop_event.wait(0.5):
        pass


def _open_in_shell(target: Path) -> None:
    if hasattr(os, "startfile"):
        os.startfile(str(target))  # type: ignore[attr-defined]
        return
    import subprocess

    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([opener, str(target)])  # pragma: no cover - 非 Windows 桌面


def _run_tray(controller: ManagedServerController, stop_event: win_utils.StopEvent, args: argparse.Namespace) -> int:
    """在调用线程（主线程）运行 pystray 事件循环。"""
    try:
        import pystray
        from .icon import create_app_image
    except Exception as exc:
        LOGGER.error("无法加载托盘组件（pystray/Pillow），退回无托盘后台模式：%s", exc)
        _wait_for_stop(stop_event)
        return 0

    jsaddons_dir = _optional_path(args.jsaddons_dir)
    source_dir = _optional_path(args.source_dir)
    icon_holder: dict[str, Any] = {"icon": None}

    def refresh(icon: Any = None) -> None:
        target = icon or icon_holder.get("icon")
        if target is None:
            return
        try:
            target.update_menu()
        except Exception:  # pragma: no cover - 菜单刷新失败不影响服务
            LOGGER.debug("刷新托盘菜单失败", exc_info=True)
        try:
            target.title = f"zhproof v{__version__}（{_status_label(controller.status)}）"
        except Exception:  # pragma: no cover
            pass

    def status_text(item: Any = None) -> str:
        return f"zhproof v{__version__}（{_status_label(controller.status)}）"

    def on_restart(icon: Any, item: Any) -> None:
        try:
            result = controller.restart()
            LOGGER.info("托盘操作：启动/重启服务 -> %s", result.get("status"))
            if result.get("status") in {"port_conflict", "error"}:
                win_utils.show_info_message(
                    "zhproof",
                    str(result.get("message") or result.get("last_error") or "服务启动失败。"),
                )
        except Exception as exc:  # pragma: no cover - UI 回调兜底
            LOGGER.exception("启动/重启服务失败")
            win_utils.show_info_message("zhproof", f"启动服务失败：{exc}")
        refresh(icon)

    def on_stop(icon: Any, item: Any) -> None:
        try:
            result = controller.stop()
            LOGGER.info("托盘操作：停止服务 -> %s", result.get("status"))
            if result.get("status") == "external":
                win_utils.show_info_message(
                    "zhproof",
                    str(result.get("message") or "检测到外部 zhproof 服务，本程序不会停止它。"),
                )
        except Exception as exc:  # pragma: no cover
            LOGGER.exception("停止服务失败")
            win_utils.show_info_message("zhproof", f"停止服务失败：{exc}")
        refresh(icon)

    def on_open_config(icon: Any, item: Any) -> None:
        try:
            home = paths.user_home_dir()
            home.mkdir(parents=True, exist_ok=True)
            _open_in_shell(home)
        except Exception as exc:  # pragma: no cover
            LOGGER.exception("打开配置目录失败")
            win_utils.show_info_message("zhproof", f"无法打开配置目录：{exc}")

    def on_open_log(icon: Any, item: Any) -> None:
        try:
            log_file = paths.log_file_path()
            if log_file.is_file():
                _open_in_shell(log_file)
            else:
                log_dir = paths.log_dir()
                log_dir.mkdir(parents=True, exist_ok=True)
                _open_in_shell(log_dir)
        except Exception as exc:  # pragma: no cover
            LOGGER.exception("打开运行日志失败")
            win_utils.show_info_message("zhproof", f"无法打开运行日志：{exc}")

    def on_repair_addin(icon: Any, item: Any) -> None:
        try:
            result = wps_addin.install_addin(
                source_dir=source_dir,
                jsaddons_dir=jsaddons_dir,
                version=args.version or __version__,
            )
            LOGGER.info("托盘操作：修复/重新安装 WPS 加载项 -> %s", result.get("install_dir"))
            if result.get("ok"):
                win_utils.show_info_message(
                    "zhproof",
                    f"已安装 zhproof WPS 加载项 v{result.get('version')}。\n请完全退出并重启 WPS 后使用。",
                )
            else:
                win_utils.show_info_message("zhproof", str(result.get("error") or "安装 WPS 加载项失败。"))
        except Exception as exc:  # pragma: no cover
            LOGGER.exception("修复 WPS 加载项失败")
            hint = ""
            err_text = str(exc)
            if isinstance(exc, PermissionError) or "WinError 5" in err_text or "拒绝访问" in err_text:
                hint = (
                    "\n\n请先完全退出 WPS（含任务栏托盘后台），"
                    "并确认杀毒/安全软件未拦截 %APPDATA%\\kingsoft\\wps\\jsaddons 目录写入后重试。"
                )
            win_utils.show_info_message("zhproof", f"修复 WPS 加载项失败：{exc}{hint}")

    def safe_autostart_enabled() -> bool:
        try:
            return bool(win_utils.is_autostart_enabled())
        except Exception:  # pragma: no cover
            return False

    def on_toggle_autostart(icon: Any, item: Any) -> None:
        try:
            currently = bool(win_utils.is_autostart_enabled())
            if not win_utils.set_autostart_enabled(not currently):
                win_utils.show_info_message("zhproof", "设置开机自动启动失败。")
        except Exception as exc:  # pragma: no cover
            LOGGER.exception("切换开机自动启动失败")
            win_utils.show_info_message("zhproof", f"设置开机自动启动失败：{exc}")
        refresh(icon)

    def on_exit(icon: Any, item: Any) -> None:
        try:
            stop_event.set()
        except Exception:  # pragma: no cover
            LOGGER.debug("触发停止事件失败", exc_info=True)
        try:
            icon.stop()
        except Exception:  # pragma: no cover
            LOGGER.debug("停止托盘图标失败", exc_info=True)

    try:
        image = create_app_image(64)
    except Exception:  # pragma: no cover - 图标绘制失败时用纯色兜底
        LOGGER.exception("生成托盘图标失败，使用纯色占位图")
        from PIL import Image

        image = Image.new("RGBA", (64, 64), (37, 99, 235, 255))

    menu = pystray.Menu(
        pystray.MenuItem(status_text, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("启动 / 重启服务", on_restart),
        pystray.MenuItem("停止服务", on_stop),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("打开本地配置目录", on_open_config),
        pystray.MenuItem("查看运行日志", on_open_log),
        pystray.MenuItem("修复 / 重新安装 WPS 加载项", on_repair_addin),
        pystray.MenuItem("开机自动启动", on_toggle_autostart, checked=lambda item: safe_autostart_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出 zhproof", on_exit),
    )
    icon = pystray.Icon("zhproof", image, f"zhproof v{__version__}", menu)
    icon_holder["icon"] = icon

    def watch_stop() -> None:
        try:
            while not stop_event.wait(0.25):
                pass
        except Exception:  # pragma: no cover - 事件句柄关闭等情况
            LOGGER.debug("停止事件监听线程异常", exc_info=True)
            return
        try:
            icon.stop()
        except Exception:  # pragma: no cover
            LOGGER.debug("停止托盘图标失败", exc_info=True)

    listener = threading.Thread(target=watch_stop, name="zhproof-stop-watcher", daemon=True)
    listener.start()
    try:
        # pystray 要求 icon.run() 在主线程执行。
        icon.run()
    finally:
        try:
            stop_event.set()
        except Exception:  # pragma: no cover
            pass
        listener.join(timeout=2.0)
    return 0


def _run_desktop(args: argparse.Namespace) -> int:
    try:
        log_file = paths.configure_logging(verbose=args.verbose)
        LOGGER.info("zhproof 桌面运行时 v%s 启动，日志：%s", __version__, log_file)
    except Exception as exc:  # pragma: no cover - 日志目录不可写时退回标准错误
        logging.basicConfig(
            level=logging.DEBUG if args.verbose else logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        LOGGER.warning("配置文件日志失败，改用标准错误输出：%s", exc)

    mutex = win_utils.SingleInstanceMutex(args.mutex_name)
    try:
        acquired = mutex.acquire()
    except Exception as exc:
        LOGGER.exception("申请单实例互斥体失败：%s", exc)
        return 1
    if not acquired:
        LOGGER.info("已有 zhproof 实例在运行，忽略本次启动")
        if not args.background and not args.no_tray:
            try:
                win_utils.show_info_message("zhproof", "zhproof 已在后台运行，请在系统托盘查看。")
            except Exception:  # pragma: no cover
                LOGGER.debug("显示重复实例提示失败", exc_info=True)
        try:
            mutex.release()
        except Exception:  # pragma: no cover
            pass
        return 0

    controller: ManagedServerController | None = None
    stop_event: win_utils.StopEvent | None = None
    pid_file = _optional_path(args.pid_file) or paths.default_pid_file()
    pid_written = False
    try:
        stop_event = win_utils.StopEvent(args.stop_event_name)
        stop_event.reset()
        win_utils.write_pid_file(
            pid_file,
            pid=os.getpid(),
            extra={
                "host": args.host,
                "port": args.port,
                "version": __version__,
                "pid": os.getpid(),
            },
        )
        pid_written = True

        if not args.no_tray:
            try:
                addin_result = wps_addin.ensure_addin_installed(
                    version=args.version,
                    jsaddons_dir=_optional_path(args.jsaddons_dir),
                    source_dir=_optional_path(args.source_dir),
                )
                LOGGER.info(
                    "WPS 加载项检查：%s（version=%s）",
                    addin_result.get("action"),
                    addin_result.get("version"),
                )
            except Exception:
                # 加载项安装失败不应阻断本地服务与托盘启动。
                LOGGER.exception("自动检查/安装 WPS 加载项失败（不阻断启动）")

        controller = ManagedServerController(
            host=args.host,
            port=args.port,
            config_path=args.config,
            prompts_path=args.prompts,
            rag_db_path=args.rag_db,
            token=args.token or "",
        )
        start_result = controller.start()
        LOGGER.info(
            "zhproof 本地服务状态：%s（%s）",
            start_result.get("status"),
            start_result.get("url"),
        )
        if args.no_tray:
            assert stop_event is not None
            _wait_for_stop(stop_event)
            LOGGER.info("收到停止事件，准备退出")
            return 0
        return _run_tray(controller, stop_event, args)
    except KeyboardInterrupt:
        LOGGER.info("收到中断信号，正在退出")
        return 0
    except Exception as exc:
        LOGGER.exception("zhproof 桌面运行时异常")
        if not args.background and not args.no_tray:
            try:
                win_utils.show_info_message("zhproof", f"zhproof 运行失败：{exc}")
            except Exception:  # pragma: no cover
                pass
        return 1
    finally:
        if controller is not None:
            try:
                controller.stop()
            except Exception:  # pragma: no cover
                LOGGER.exception("退出时停止本地服务失败")
        try:
            if pid_written:
                win_utils.remove_pid_file(pid_file, expected_pid=os.getpid())
        except Exception:  # pragma: no cover
            LOGGER.debug("退出时清理 PID 文件失败", exc_info=True)
        if stop_event is not None:
            try:
                stop_event.close()
            except Exception:  # pragma: no cover
                LOGGER.debug("关闭停止事件失败", exc_info=True)
        try:
            mutex.release()
        except Exception:  # pragma: no cover
            LOGGER.debug("释放单实例互斥体失败", exc_info=True)


def main(argv: list[str] | None = None) -> int:
    # PyInstaller console=False 下 stdout/stderr 可能为 None；必须第一时间兜底，
    # 但只替换 None，绝不破坏正常终端或测试中捕获的 stdout/stderr。
    paths.ensure_stdio_streams()
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.install_addin:
        return _cmd_install_addin(args)
    if args.uninstall_addin:
        return _cmd_uninstall_addin(args)
    if args.stop_running:
        return _cmd_stop_running(args)
    if args.status:
        return _cmd_status(args)
    return _run_desktop(args)
