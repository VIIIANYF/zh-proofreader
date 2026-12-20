"""托管本地 zhproof HTTP 服务。

- 健康探测显式绕过系统代理（ProxyHandler({})），避免 127.0.0.1 被代理软件劫持。
- 端口占用判断使用 ``SO_EXCLUSIVEADDRUSE``（Windows），与服务端独占绑定一致。
- 外部已存在的 zhproof 服务只识别、不接管、不停止；只停止本控制器自己启动的实例。
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time
import urllib.request
from typing import Any

from .. import server as server_module
from ..ai.config import load_config

LOGGER = logging.getLogger("zhproof.desktop.service")

MAX_HEALTH_BODY_BYTES = 256 * 1024


def create_server(*args: Any, **kwargs: Any):
    """转发到 ``zhproof.server.create_server``（保留可替换的单一入口）。"""
    return server_module.create_server(*args, **kwargs)


def _url_host(host: str) -> str:
    text = str(host).strip()
    if ":" in text and not (text.startswith("[") and text.endswith("]")):
        return f"[{text}]"
    return text


def probe_health(host: str, port: int, timeout: float = 0.8) -> dict[str, Any] | None:
    """GET /health；仅当 HTTP 200 且响应 JSON 的 ``ok`` 为 True 时返回 dict。"""
    url = f"http://{_url_host(host)}:{int(port)}/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "Cache-Control": "no-store"},
        )
        with opener.open(request, timeout=float(timeout)) as response:
            status = getattr(response, "status", None) or response.getcode()
            if int(status) != 200:
                return None
            raw = response.read(MAX_HEALTH_BODY_BYTES + 1)
        if len(raw) > MAX_HEALTH_BODY_BYTES:
            return None
        data = json.loads(raw.decode("utf-8"))
    except Exception:  # 超时/拒绝连接/非 JSON/非法端口都视为不可用
        return None
    if isinstance(data, dict) and data.get("ok") is True:
        return data
    return None


def is_port_in_use(host: str, port: int) -> bool:
    """尝试独占绑定端口：成功即空闲，绑定失败（被占用/无权限）即视为占用。"""
    try:
        numeric_port = int(port)
    except (TypeError, ValueError):
        return True
    text_host = str(host).strip()
    if text_host.startswith("[") and text_host.endswith("]"):
        text_host = text_host[1:-1]
    family = socket.AF_INET6 if ":" in text_host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            try:
                sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
            except OSError:  # pragma: no cover - 个别系统/套接字不支持
                pass
        sock.bind((text_host, numeric_port))
        return False
    except OSError:
        return True
    finally:
        try:
            sock.close()
        except OSError:  # pragma: no cover
            pass


class ManagedServerController:
    """本地服务生命周期控制器：可重入、线程安全，只停止自己启动的 server。"""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        config_path: Any = None,
        prompts_path: Any = None,
        rag_db_path: Any = None,
        token: str = "",
    ) -> None:
        self.host = str(host)
        self.port = int(port)
        self.config_path = config_path
        self.prompts_path = prompts_path
        self.rag_db_path = rag_db_path
        self.token = str(token or "")
        self.status = "stopped"
        self.last_error: str | None = None
        self.server: Any = None
        self.thread: threading.Thread | None = None
        self.health: dict[str, Any] | None = None
        self._lock = threading.RLock()
        self._serve_error: str | None = None

    # -- 内部工具 -----------------------------------------------------------
    @property
    def managed(self) -> bool:
        return self.server is not None

    def _url(self) -> str:
        return f"http://{_url_host(self.host)}:{self.port}"

    def _effective_token(self) -> str:
        if self.token:
            return self.token
        try:
            data, _warnings = load_config(self.config_path)
            return str((data.get("server") or {}).get("token") or "")
        except Exception as exc:  # 配置损坏不应阻止服务尝试启动
            LOGGER.warning("读取配置中的服务 token 失败：%s", exc)
            return ""

    def _serve_forever(self, server: Any) -> None:
        try:
            server.serve_forever(poll_interval=0.25)
        except Exception as exc:  # pragma: no cover - 线程异常退出记录，便于排障
            self._serve_error = f"{type(exc).__name__}: {exc}"
            LOGGER.exception("zhproof 本地服务线程异常退出")

    def _wait_ready(self, timeout: float = 3.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while time.monotonic() < deadline:
            thread = self.thread
            if thread is not None and not thread.is_alive():
                return None
            health = probe_health(self.host, self.port, timeout=0.4)
            if isinstance(health, dict) and health.get("service") == "zhproof":
                return health
            time.sleep(0.05)
        return None

    def _shutdown_owned_locked(self, server: Any, thread: threading.Thread | None, timeout: float) -> bool:
        if thread is not None and thread.is_alive():
            try:
                server.shutdown()
            except Exception:  # pragma: no cover - 关闭时记录但不阻断后续清理
                LOGGER.debug("server.shutdown() 失败", exc_info=True)
            try:
                thread.join(timeout)
            except Exception:  # pragma: no cover
                LOGGER.debug("等待服务线程退出失败", exc_info=True)
        try:
            server.server_close()
        except Exception:  # pragma: no cover
            LOGGER.debug("server.server_close() 失败", exc_info=True)
        return not (thread is not None and thread.is_alive())

    # -- 公开 API -----------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "status": self.status,
                "host": self.host,
                "port": self.port,
                "url": self._url(),
                "managed": self.managed,
                "health": dict(self.health) if isinstance(self.health, dict) else None,
                "last_error": self.last_error,
            }

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self.server is not None and self.thread is not None and self.thread.is_alive():
                self.status = "running"
                result = self.snapshot()
                result.update(ok=True, message="zhproof 本地服务已在运行（由本程序托管）。")
                return result

            if self.server is not None or self.thread is not None:
                # 线程意外退出留下的句柄/引用：先清理干净再重试。
                self._shutdown_owned_locked(self.server, self.thread, timeout=2.0)
                self.server = None
                self.thread = None
                self.health = None

            # 1) 已有 zhproof 服务（用户手动启动的终端等）：识别为外部服务，不接管。
            existing = probe_health(self.host, self.port) if self.port != 0 else None
            if isinstance(existing, dict) and existing.get("service") == "zhproof":
                self.status = "external"
                self.last_error = None
                self.health = existing
                self.server = None
                self.thread = None
                result = self.snapshot()
                result.update(
                    ok=True,
                    message=(
                        f"检测到外部 zhproof 服务（{self._url()}），本程序不会接管或停止它；"
                        "如需停止请在启动它的终端中操作。"
                    ),
                )
                return result

            # 2) 端口被其他程序占用。
            if self.port != 0 and is_port_in_use(self.host, self.port):
                self.status = "port_conflict"
                self.last_error = (
                    f"端口 {self.host}:{self.port} 已被其他程序占用，无法启动 zhproof 本地服务。"
                    "请关闭占用程序或更换端口。"
                )
                self.health = None
                result = self.snapshot()
                result.update(ok=False, message=self.last_error)
                return result

            # 3) 创建并启动自己的服务器。
            self.status = "starting"
            self.last_error = None
            self.health = None
            self._serve_error = None
            server: Any = None
            thread: threading.Thread | None = None
            try:
                token = self._effective_token()
                server = create_server(
                    self.host,
                    self.port,
                    config_path=self.config_path,
                    token=token,
                    prompts_path=self.prompts_path,
                    rag_db_path=self.rag_db_path,
                )
                self.server = server
                try:
                    actual_port = int(server.server_address[1])
                    if actual_port > 0:
                        self.port = actual_port
                except Exception:  # pragma: no cover - 非常规 server 对象
                    LOGGER.debug("无法读取实际监听端口", exc_info=True)
                thread = threading.Thread(
                    target=self._serve_forever,
                    args=(server,),
                    name="zhproof-desktop-http",
                    daemon=True,
                )
                self.thread = thread
                thread.start()
                ready = self._wait_ready(3.0)
                if isinstance(ready, dict) and ready.get("service") == "zhproof":
                    self.status = "running"
                    self.health = ready
                    self.last_error = None
                    result = self.snapshot()
                    result.update(ok=True, message=f"zhproof 本地服务已启动：{self._url()}")
                    return result
                if thread.is_alive():
                    raise RuntimeError("zhproof 本地服务未能在 3 秒内通过健康检查")
                raise RuntimeError(self._serve_error or "zhproof 本地服务线程提前退出")
            except Exception as exc:
                LOGGER.exception("启动 zhproof 本地服务失败")
                if isinstance(exc, OSError) and self.port != 0:
                    try:
                        occupied = is_port_in_use(self.host, self.port)
                    except Exception:
                        occupied = False
                else:
                    occupied = False
                if server is not None:
                    try:
                        self._shutdown_owned_locked(server, thread, timeout=3.0)
                    except Exception:  # pragma: no cover
                        LOGGER.debug("清理启动失败的服务时出错", exc_info=True)
                self.server = None
                self.thread = None
                self.health = None
                self.last_error = str(exc) or type(exc).__name__
                self.status = "port_conflict" if occupied else "error"
                result = self.snapshot()
                result.update(ok=False, message=self.last_error)
                return result

    def stop(self, timeout: float = 5.0) -> dict[str, Any]:
        with self._lock:
            if self.server is None:
                if self.status == "external":
                    probe = probe_health(self.host, self.port) if self.port != 0 else None
                    if isinstance(probe, dict) and probe.get("service") == "zhproof":
                        self.health = probe
                        result = self.snapshot()
                        result.update(
                            ok=True,
                            message=(
                                f"检测到外部 zhproof 服务（{self._url()}），它不由本程序启动，未执行停止。"
                            ),
                        )
                        return result
                    self.health = None
                    self.status = "stopped"
                    result = self.snapshot()
                    result.update(ok=True, message="外部 zhproof 服务已不在运行。")
                    return result
                self.status = "stopped"
                self.health = None
                self.last_error = None
                result = self.snapshot()
                result.update(ok=True, message="没有由本程序托管、正在运行的服务。")
                return result

            server = self.server
            thread = self.thread
            exited = self._shutdown_owned_locked(server, thread, timeout)
            self.server = None
            self.thread = None
            self.health = None
            if exited:
                self.status = "stopped"
                self.last_error = None
                message = "zhproof 本地服务已停止。"
            else:
                self.status = "error"
                self.last_error = "zhproof 本地服务线程未在超时时间内退出。"
                message = self.last_error
            result = self.snapshot()
            result.update(ok=bool(exited), exited=bool(exited), message=message)
            return result

    def restart(self) -> dict[str, Any]:
        with self._lock:
            if self.server is not None and self.thread is not None and self.thread.is_alive():
                self.stop()
                result = self.start()
                result["message"] = f"服务已重启：{result.get('message') or ''}"
                return result

            if self.status == "external":
                probe = probe_health(self.host, self.port) if self.port != 0 else None
                if isinstance(probe, dict) and probe.get("service") == "zhproof":
                    self.health = probe
                    result = self.snapshot()
                    result.update(
                        ok=True,
                        message=(
                            f"检测到外部 zhproof 服务（{self._url()}），本程序不会重启外部服务。"
                        ),
                    )
                    return result
                # 外部服务已消失：按当前配置启动自己的托管服务。
                self.health = None
                self.status = "stopped"
                result = self.start()
                result["message"] = f"外部服务已不可用，已由本程序启动：{result.get('message') or ''}"
                return result

            if self.server is not None or self.thread is not None:
                self.stop()
            return self.start()
