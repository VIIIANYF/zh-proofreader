"""桌面运行时（zhproof.desktop）打包相关单元测试。

覆盖：冻结路径与日志、多尺寸 ICO、WPS 加载项安全管理、Windows 互斥体/停止事件、
PID 文件与进程校验、开机自启、托管服务控制器（含代理绕过与独占端口）以及托盘 CLI。
全部测试只使用临时目录、随机端口、临时命名对象与假注册表，不触碰真实
``%APPDATA%``、``HKCU\\...\\Run`` 或真实 ``~/.zhproof``。
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path

import pytest
from PIL import Image

from zhproof import __version__
from zhproof.desktop import icon as icon_module
from zhproof.desktop import paths, service, tray, win_utils, wps_addin
from zhproof.server import ZhProofHTTPServer, create_server

WINDOWS = os.name == "nt"
REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------
def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _unique_name(prefix: str) -> str:
    return f"Local\\zhproof_test_{prefix}_{os.getpid()}_{uuid.uuid4().hex[:12]}"


def _make_addin_source(tmp_path: Path, name: str = "addin-src", version: str = "0.5.1") -> Path:
    source = tmp_path / name
    (source / "ui").mkdir(parents=True, exist_ok=True)
    (source / ".debugTemp").mkdir(parents=True, exist_ok=True)
    (source / "images").mkdir(parents=True, exist_ok=True)
    (source / "manifest.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<JsPlugin><ApiVersion>1.0.0</ApiVersion>'
        f"<Name>zhproof</Name><Version>{version}</Version></JsPlugin>\n",
        encoding="utf-8",
    )
    (source / "ribbon.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<customUI><ribbon/></customUI>\n',
        encoding="utf-8",
    )
    (source / "index.html").write_text("<!doctype html><html><body>zhproof</body></html>\n", encoding="utf-8")
    (source / "ui" / "taskpane.html").write_text("<!doctype html><html><body>taskpane</body></html>\n", encoding="utf-8")
    (source / "ui" / "taskpane.css").write_text("body { margin: 0; }\n", encoding="utf-8")
    (source / ".debugTemp" / "wpsjsrpcsdk.js").write_text("// wpsjsrpcsdk stub\n", encoding="utf-8")
    (source / "images" / "proof.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    return source


def _read_xml(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


def _zhproof_entries(root: ET.Element) -> list[ET.Element]:
    return [child for child in root if child.get("name") == "zhproof"]


class _FakeRegistry:
    """最小可用的 HKCU Run 假注册表。"""

    HKEY_CURRENT_USER = 0x80000001
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002
    REG_SZ = 1

    def __init__(self) -> None:
        self.values: dict[str, dict[str, tuple[str, int]]] = {}
        self.closed: list[dict] = []
        self.fail_on_set: Exception | None = None

    def OpenKey(self, root, path, reserved=0, access=0):
        if path not in self.values:
            raise FileNotFoundError(path)
        return {"path": path, "access": access}

    def CreateKeyEx(self, root, path, reserved=0, access=0):
        self.values.setdefault(path, {})
        return {"path": path, "access": access}

    CreateKey = CreateKeyEx

    def SetValueEx(self, key, name, reserved, value_type, value):
        if self.fail_on_set is not None:
            raise self.fail_on_set
        self.values[key["path"]][name] = (str(value), int(value_type))

    def QueryValueEx(self, key, name):
        bucket = self.values.get(key["path"], {})
        if name not in bucket:
            raise FileNotFoundError(name)
        return bucket[name]

    def DeleteValue(self, key, name):
        bucket = self.values.get(key["path"], {})
        if name not in bucket:
            raise FileNotFoundError(name)
        del bucket[name]

    def CloseKey(self, key):
        self.closed.append(key)


def _health_handler(payload: dict):
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            data = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            pass

    return _Handler


@contextlib.contextmanager
def _payload_server(payload: dict):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _health_handler(payload))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def _desktop_env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    appdata = tmp_path / "appdata"
    appdata.mkdir(exist_ok=True)
    env = os.environ.copy()
    # 子进程内的 Path.home() 指向临时目录，避免触碰真实 ~/.zhproof / %APPDATA%。
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    env["APPDATA"] = str(appdata)
    env["PYTHONPATH"] = os.fspath(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _server_kwargs(tmp_path: Path, prefix: str = "srv") -> dict[str, Path]:
    return {
        "config_path": tmp_path / f"{prefix}_providers.json",
        "prompts_path": tmp_path / f"{prefix}_prompts.json",
        "rag_db_path": tmp_path / f"{prefix}_rag.sqlite3",
    }


def _controller(tmp_path: Path, port: int, **overrides):
    options = _server_kwargs(tmp_path, "ctrl")
    options.update(overrides)
    return service.ManagedServerController("127.0.0.1", port, **options)


@pytest.fixture
def clean_desktop_logging():
    root = logging.getLogger()
    old_level = root.level
    try:
        yield
    finally:
        for handler in list(root.handlers):
            if getattr(handler, "_zhproof_desktop_file_handler", False):
                root.removeHandler(handler)
                try:
                    handler.close()
                except Exception:
                    pass
        root.setLevel(old_level)


# ---------------------------------------------------------------------------
# paths.py
# ---------------------------------------------------------------------------
def test_paths_non_frozen(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    repo = Path(paths.__file__).resolve().parents[2]
    assert paths.is_frozen() is False
    assert paths.resource_root() == repo
    assert paths.data_dir() == repo / "zhproof" / "data"
    assert paths.data_dir().is_dir()
    assert paths.bundled_addin_dir() == repo / "wps-addin" / "dist"

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    assert paths.user_home_dir() == fake_home / ".zhproof"
    assert paths.log_dir() == fake_home / ".zhproof" / "logs"
    assert paths.log_file_path() == fake_home / ".zhproof" / "logs" / "zhproof-desktop.log"
    assert paths.default_pid_file() == fake_home / ".zhproof" / "zhproof-desktop.pid"
    assert paths.default_jsaddons_dir() == tmp_path / "appdata" / "kingsoft" / "wps" / "jsaddons"

    monkeypatch.delenv("APPDATA", raising=False)
    assert paths.default_jsaddons_dir() == (
        fake_home / "AppData" / "Roaming" / "kingsoft" / "wps" / "jsaddons"
    )


def test_paths_frozen_meipass_and_fallbacks(monkeypatch, tmp_path):
    meipass = tmp_path / "meipass"
    (meipass / "zhproof" / "data").mkdir(parents=True)
    (meipass / "wps-addin").mkdir(parents=True)
    exe = tmp_path / "app" / "zhproof-desktop.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"stub")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

    assert paths.is_frozen() is True
    assert paths.resource_root() == meipass
    assert paths.data_dir() == meipass / "zhproof" / "data"
    assert paths.bundled_addin_dir() == meipass / "wps-addin"

    # _MEIPASS 中没有 wps-addin 时，回退到 exe 同级目录；数据目录回退到包内 data。
    other_meipass = tmp_path / "meipass2"
    (other_meipass / "zhproof" / "data").mkdir(parents=True)
    exe_addin = exe.parent / "wps-addin"
    exe_addin.mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(other_meipass), raising=False)
    assert paths.resource_root() == other_meipass
    assert paths.bundled_addin_dir() == exe_addin
    assert paths.data_dir() == other_meipass / "zhproof" / "data"

    # 冻结态 _MEIPASS 缺少 zhproof/data 时回退到源码包内 data。
    (other_meipass / "zhproof" / "data").rmdir()
    assert paths.data_dir() == Path(paths.__file__).resolve().parents[1] / "data"

    # 没有 _MEIPASS 时资源根为 exe 所在目录。
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert paths.resource_root() == exe.parent
    assert paths.data_dir() == Path(paths.__file__).resolve().parents[1] / "data"


def test_ensure_stdio_streams_only_guards_none(monkeypatch):
    saved_out, saved_err = sys.stdout, sys.stderr
    before_handles = len(paths._DEVNULL_HANDLES)
    try:
        normal = io.StringIO()
        monkeypatch.setattr(sys, "stdout", normal)
        paths.ensure_stdio_streams()
        assert sys.stdout is normal, "正常 stdout 不应被替换"

        monkeypatch.setattr(sys, "stdout", None)
        monkeypatch.setattr(sys, "stderr", None)
        paths.ensure_stdio_streams()
        out, err = sys.stdout, sys.stderr
        assert out is not None and err is not None
        assert out is err  # 共用同一个 devnull 句柄
        out.write("zhproof-stdio-ok")
        err.write("zhproof-stdio-ok")
        out.flush()
        err.flush()
        assert "utf-8" in (getattr(out, "encoding", "") or "").lower().replace("_", "-")

        # 再次调用保持同一对象，不会重复打开句柄。
        paths.ensure_stdio_streams()
        assert sys.stdout is out and sys.stderr is err
        assert len(paths._DEVNULL_HANDLES) == before_handles + 1
    finally:
        sys.stdout, sys.stderr = saved_out, saved_err
        while len(paths._DEVNULL_HANDLES) > before_handles:
            paths._DEVNULL_HANDLES.pop().close()


def test_configure_logging_rotating_and_no_duplicate_handlers(tmp_path, clean_desktop_logging):
    log_path = tmp_path / "logs" / "zhproof-desktop.log"
    returned = paths.configure_logging(verbose=False, log_path=log_path)
    assert returned == log_path
    assert log_path.is_file()

    paths.configure_logging(verbose=True, log_path=log_path)
    ours = [
        handler
        for handler in logging.getLogger().handlers
        if getattr(handler, "_zhproof_desktop_file_handler", False)
    ]
    assert len(ours) == 1, "重复 configure_logging 不应叠加 handler"
    handler = ours[0]
    assert isinstance(handler, RotatingFileHandler)
    assert handler.maxBytes == 2 * 1024 * 1024
    assert handler.backupCount == 3
    assert "utf-8" in (handler.encoding or "").lower().replace("_", "-")
    assert logging.getLogger().level == logging.DEBUG

    logging.getLogger("zhproof.test.desktop").debug("日志写入验证-桌面")
    handler.flush()
    text = log_path.read_text(encoding="utf-8")
    assert "日志写入验证-桌面" in text

    # 换一个日志路径：旧 handler 被替换，仍只有一个本模块 handler。
    other = tmp_path / "logs" / "other.log"
    paths.configure_logging(verbose=False, log_path=other)
    ours = [
        handler
        for handler in logging.getLogger().handlers
        if getattr(handler, "_zhproof_desktop_file_handler", False)
    ]
    assert len(ours) == 1
    assert Path(ours[0].baseFilename) == other.resolve()
    assert other.is_file()
    assert logging.getLogger().level == logging.INFO


# ---------------------------------------------------------------------------
# icon.py
# ---------------------------------------------------------------------------
def test_save_app_ico_generates_multisize_icon(tmp_path):
    output = tmp_path / "assets" / "zhproof.ico"
    returned = icon_module.save_app_ico(output)
    assert returned == output.resolve()
    assert output.is_file() and output.stat().st_size > 0

    with Image.open(output) as image:
        assert image.format == "ICO"
        sizes = set(image.ico.sizes())
        assert {(size, size) for size in (16, 24, 32, 48, 64, 128, 256)} <= sizes
        for size in (16, 32, 48, 256):
            frame = image.ico.getimage((size, size))
            assert frame.size == (size, size)
            assert frame.mode == "RGBA"
            colors = frame.getcolors(maxcolors=1 << 20)
            assert colors and len(colors) > 2, "图标不应该是纯色/空白"

    image_16 = icon_module.create_app_image(16)
    assert image_16.size == (16, 16)
    assert image_16.getchannel("A").getextrema()[0] == 0, "图标应保留透明背景"
    image_256 = icon_module.create_app_image()
    assert image_256.size == (256, 256)
    with pytest.raises(ValueError):
        icon_module.create_app_image(0)


# ---------------------------------------------------------------------------
# wps_addin.py
# ---------------------------------------------------------------------------
def test_install_fresh_copies_files_and_cleans_only_old_zhproof_dirs(tmp_path):
    source = _make_addin_source(tmp_path)
    jsaddons = tmp_path / "jsaddons"
    jsaddons.mkdir()
    (jsaddons / "zhproof_0.4.0").mkdir()
    (jsaddons / "zhproof_0.4.0" / "old.txt").write_text("old", encoding="utf-8")
    (jsaddons / "zhproof_0.3.0").mkdir()
    third_party = jsaddons / "third_party_addon"
    third_party.mkdir()
    (third_party / "keep.txt").write_text("keep", encoding="utf-8")
    lookalike = jsaddons / "zhproof_backup"
    lookalike.mkdir()
    (lookalike / "keep.txt").write_text("keep", encoding="utf-8")

    result = wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.1")
    target = jsaddons / "zhproof_0.5.1"
    assert result["ok"] is True
    assert result["installed"] is True
    assert result["name"] == "zhproof"
    assert result["version"] == "0.5.1"
    assert result["url"] == "zhproof_0.5.1"
    assert Path(result["install_dir"]) == target
    assert Path(result["publish_xml"]) == jsaddons / "publish.xml"
    assert sorted(result["removed_old_dirs"]) == ["zhproof_0.3.0", "zhproof_0.4.0"]
    assert result["preserved_plugins"] == []

    assert (target / "manifest.xml").is_file()
    assert (target / "ribbon.xml").is_file()
    assert (target / "ui" / "taskpane.html").is_file()
    assert (target / "images" / "proof.svg").is_file()
    assert (target / ".debugTemp" / "wpsjsrpcsdk.js").read_text(encoding="utf-8") == "// wpsjsrpcsdk stub\n"
    assert not (jsaddons / "zhproof_0.3.0").exists()
    assert not (jsaddons / "zhproof_0.4.0").exists()
    assert (third_party / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (lookalike / "keep.txt").is_file(), "非版本命名的 zhproof 相似目录不应被清理"

    publish = jsaddons / "publish.xml"
    raw = publish.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert raw.split(b"\n", 1)[0].lower().startswith(b"<?xml")
    root = _read_xml(publish)
    assert root.tag == "jsplugins"
    entries = _zhproof_entries(root)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.tag == "jsplugin"
    assert dict(entry.attrib) == {
        "name": "zhproof",
        "type": "wps",
        "url": "zhproof_0.5.1",
        "version": "0.5.1",
        "enable": "enable_dev",
        "install": "null",
        "customDomain": "",
    }

    status = wps_addin.get_addin_status(jsaddons)
    assert status["installed"] is True
    assert status["version"] == "0.5.1"
    assert status["url"] == "zhproof_0.5.1"
    assert Path(status["install_dir"]) == target
    assert Path(status["publish_xml"]) == publish
    assert status["files_ok"] is True
    assert wps_addin.get_addin_status(jsaddons, "0.5.1")["installed"] is True
    assert wps_addin.get_addin_status(jsaddons, "9.9.9")["installed"] is False
    assert wps_addin.get_addin_status(tmp_path / "missing-jsaddons")["installed"] is False


def test_install_preserves_third_party_entries_and_handles_bom(tmp_path):
    source = _make_addin_source(tmp_path)
    jsaddons = tmp_path / "jsaddons"
    third_dir = jsaddons / "other_plugin"
    third_dir.mkdir(parents=True)
    (third_dir / "keep.txt").write_text("keep", encoding="utf-8")
    old_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<jsplugins>\n"
        '  <jsplugin name="other-plugin" type="wps" url="other_plugin" version="1.2.3" enable="enable_dev" install="null" customDomain=""/>\n'
        '  <jspluginonline name="debug-remote" url="http://127.0.0.1:3889" version="0.1.0" enable="enable_dev"/>\n'
        '  <jsplugin name="another" type="wps" url="another_dir" version="2.0"/>\n'
        '  <jsplugin name="zhproof" type="wps" url="zhproof_0.4.0" version="0.4.0" enable="enable_dev" install="null" customDomain=""/>\n'
        '  <jspluginonline name="zhproof" url="http://127.0.0.1:3889" version="0.4.0" enable="enable_dev"/>\n'
        '  <jsplugin name="zhproof" type="wps" url="zhproof_0.3.0" version="0.3.0" enable="enable_dev"/>\n'
        "</jsplugins>\n"
    )
    old_bytes = b"\xef\xbb\xbf" + old_xml.encode("utf-8")
    publish = jsaddons / "publish.xml"
    publish.write_bytes(old_bytes)

    result = wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.1")
    assert result["ok"] is True
    assert result["preserved_plugins"] == ["other-plugin", "debug-remote", "another"]
    assert result["removed_entries"] == 3
    root = _read_xml(publish)
    summary = [(child.tag, child.get("name"), child.get("url")) for child in root]
    assert summary == [
        ("jsplugin", "other-plugin", "other_plugin"),
        ("jspluginonline", "debug-remote", "http://127.0.0.1:3889"),
        ("jsplugin", "another", "another_dir"),
        ("jsplugin", "zhproof", "zhproof_0.5.1"),
    ]
    assert root[0].get("version") == "1.2.3"
    assert root[1].get("enable") == "enable_dev"
    assert (third_dir / "keep.txt").is_file()
    # 原始 publish.xml（含 BOM）必须原样备份。
    assert (jsaddons / "publish.xml.bak").read_bytes() == old_bytes
    new_raw = publish.read_bytes()
    assert not new_raw.startswith(b"\xef\xbb\xbf")
    assert b"http://127.0.0.1:3889" in new_raw
    assert new_raw.count(b'name="zhproof"') == 1

    # 再次安装同版本：幂等覆盖，不残留旧条目，也不误删第三方。
    (jsaddons / "zhproof_0.5.1" / "stale.txt").write_text("stale", encoding="utf-8")
    again = wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.1")
    assert again["ok"] is True
    assert again["removed_old_dirs"] == []
    assert not (jsaddons / "zhproof_0.5.1" / "stale.txt").exists()
    assert len(_zhproof_entries(_read_xml(publish))) == 1
    assert (jsaddons / "zhproof_0.5.1" / "ui" / "taskpane.html").is_file()
    assert (third_dir / "keep.txt").is_file()


def test_install_recovers_corrupt_and_empty_publish_xml(tmp_path):
    source = _make_addin_source(tmp_path)
    cases = [
        (b"<jsplugins><jsplugin name='broken'", "corrupt"),
        (b"", "empty"),
        (b"\xef\xbb\xbf", "empty"),
        (b"<not-jsplugins/>", "corrupt"),
    ]
    for index, (content, expected_status) in enumerate(cases):
        jsaddons = tmp_path / f"jsaddons-case-{index}"
        jsaddons.mkdir()
        publish = jsaddons / "publish.xml"
        publish.write_bytes(content)
        result = wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.1")
        assert result["ok"] is True
        assert result["publish_status"] == expected_status
        root = _read_xml(publish)
        entries = _zhproof_entries(root)
        assert len(entries) == 1 and entries[0].get("version") == "0.5.1"
        assert (jsaddons / "publish.xml.bak").read_bytes() == content
        assert not publish.read_bytes().startswith(b"\xef\xbb\xbf")
        assert wps_addin.get_addin_status(jsaddons, "0.5.1")["installed"] is True


def test_install_validation_and_clean_old_versions_switch(tmp_path):
    jsaddons = tmp_path / "jsaddons"
    with pytest.raises(FileNotFoundError):
        wps_addin.install_addin(source_dir=tmp_path / "missing-source", jsaddons_dir=jsaddons)
    assert not (jsaddons / "zhproof_0.5.1").exists()

    source_without_ribbon = _make_addin_source(tmp_path, name="no-ribbon")
    (source_without_ribbon / "ribbon.xml").unlink()
    with pytest.raises(ValueError, match="ribbon.xml"):
        wps_addin.install_addin(source_dir=source_without_ribbon, jsaddons_dir=jsaddons)

    source_without_manifest = _make_addin_source(tmp_path, name="no-manifest")
    (source_without_manifest / "manifest.xml").unlink()
    with pytest.raises(ValueError, match="manifest.xml"):
        wps_addin.install_addin(source_dir=source_without_manifest, jsaddons_dir=jsaddons)

    source = _make_addin_source(tmp_path)
    with pytest.raises(ValueError):
        wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="../escape")
    assert not (jsaddons / "publish.xml").exists()

    jsaddons.mkdir(parents=True, exist_ok=True)
    (jsaddons / "zhproof_0.4.0").mkdir()
    result = wps_addin.install_addin(
        source_dir=source,
        jsaddons_dir=jsaddons,
        version="0.5.1",
        clean_old_versions=False,
    )
    assert result["ok"] is True
    assert result["removed_old_dirs"] == []
    assert (jsaddons / "zhproof_0.4.0").is_dir(), "clean_old_versions=False 时旧版本目录应保留"


def test_uninstall_removes_only_zhproof_and_keeps_other_plugins(tmp_path):
    source = _make_addin_source(tmp_path)
    jsaddons = tmp_path / "jsaddons"
    third_dir = jsaddons / "other_plugin"
    third_dir.mkdir(parents=True)
    (third_dir / "keep.txt").write_text("keep", encoding="utf-8")
    old_dir = jsaddons / "zhproof_0.4.0"
    old_dir.mkdir()
    (jsaddons / "publish.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<jsplugins>\n'
        '  <jsplugin name="other-plugin" type="wps" url="other_plugin" version="1"/>\n'
        '  <jspluginonline name="debug-remote" url="http://127.0.0.1:3889"/>\n'
        '  <jsplugin name="zhproof" type="wps" url="zhproof_0.4.0" version="0.4.0"/>\n'
        "</jsplugins>\n",
        encoding="utf-8",
    )
    wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.1")
    publish = jsaddons / "publish.xml"
    before = publish.read_bytes()
    # 安装时已清理旧版本；这里重新放一个旧版本目录，验证卸载会清理全部 zhproof_* 目录。
    old_dir.mkdir()
    (jsaddons / "zhproof_0.3.9").mkdir()
    # 模拟用户数据目录：卸载绝不能触碰 ~/.zhproof。
    fake_home = tmp_path / "home" / ".zhproof"
    fake_home.mkdir(parents=True)
    sentinel = fake_home / "user_dict.json"
    sentinel.write_text('{"words": []}', encoding="utf-8")

    result = wps_addin.uninstall_addin(jsaddons)
    assert result["ok"] is True
    assert result["removed_entries"] == 1
    assert sorted(result["removed_dirs"]) == ["zhproof_0.3.9", "zhproof_0.4.0", "zhproof_0.5.1"]
    assert result["preserved_plugins"] == ["other-plugin", "debug-remote"]
    assert Path(result["publish_xml"]) == publish
    root = _read_xml(publish)
    assert [child.get("name") for child in root] == ["other-plugin", "debug-remote"]
    assert root[0].get("url") == "other_plugin"
    assert (jsaddons / "publish.xml.bak").read_bytes() == before
    assert not (jsaddons / "zhproof_0.5.1").exists()
    assert not old_dir.exists()
    assert (third_dir / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert sentinel.read_text(encoding="utf-8") == '{"words": []}'
    assert wps_addin.get_addin_status(jsaddons)["installed"] is False

    # 没有 zhproof 条目时：不改写 publish.xml、不产生新备份。
    unchanged = publish.read_bytes()
    (jsaddons / "publish.xml.bak").unlink()
    again = wps_addin.uninstall_addin(jsaddons)
    assert again["ok"] is True and again["removed_entries"] == 0
    assert publish.read_bytes() == unchanged
    assert not (jsaddons / "publish.xml.bak").exists()


def test_uninstall_missing_or_corrupt_publish_is_graceful(tmp_path):
    jsaddons = tmp_path / "jsaddons-missing"
    jsaddons.mkdir()
    (jsaddons / "zhproof_0.5.1").mkdir()
    result = wps_addin.uninstall_addin(jsaddons)
    assert result["ok"] is True
    assert result["removed_entries"] == 0
    assert result["removed_dirs"] == ["zhproof_0.5.1"]
    assert not (jsaddons / "publish.xml").exists()
    assert not (jsaddons / "publish.xml.bak").exists()

    corrupt_dir = tmp_path / "jsaddons-corrupt"
    corrupt_dir.mkdir()
    corrupt = corrupt_dir / "publish.xml"
    corrupt_bytes = b"<jsplugins><oops"
    corrupt.write_bytes(corrupt_bytes)
    (corrupt_dir / "zhproof_0.4.0").mkdir()
    result = wps_addin.uninstall_addin(corrupt_dir)
    assert result["ok"] is True
    assert result["publish_status"] == "corrupt"
    assert result["removed_entries"] == 0
    assert result["removed_dirs"] == ["zhproof_0.4.0"]
    assert corrupt.read_bytes() == corrupt_bytes, "损坏的 publish.xml 不应被覆盖"
    assert wps_addin.get_addin_status(corrupt_dir)["installed"] is False


def test_ensure_addin_installed_is_idempotent_and_repairs(tmp_path):
    source = _make_addin_source(tmp_path)
    jsaddons = tmp_path / "jsaddons"
    first = wps_addin.ensure_addin_installed(version="0.5.1", jsaddons_dir=jsaddons, source_dir=source)
    assert first["action"] == "installed"
    assert first["ok"] is True and first["installed"] is True
    target = jsaddons / "zhproof_0.5.1"
    assert (target / "ui" / "taskpane.html").is_file()
    publish = jsaddons / "publish.xml"
    publish_bytes = publish.read_bytes()

    second = wps_addin.ensure_addin_installed(version="0.5.1", jsaddons_dir=jsaddons, source_dir=source)
    assert second["action"] == "already_installed"
    assert second["installed"] is True and second["ok"] is True
    assert publish.read_bytes() == publish_bytes
    assert not (jsaddons / "publish.xml.bak").exists(), "幂等跳过时不应重复写 publish.xml"

    # 关键文件缺失 -> 自动重装修复。
    (target / "ui" / "taskpane.html").unlink()
    repaired = wps_addin.ensure_addin_installed(version="0.5.1", jsaddons_dir=jsaddons, source_dir=source)
    assert repaired["action"] == "installed"
    assert (target / "ui" / "taskpane.html").is_file()

    # 版本不匹配 -> 重新安装并清理旧版本目录。
    upgraded = wps_addin.ensure_addin_installed(version="9.9.9", jsaddons_dir=jsaddons, source_dir=source)
    assert upgraded["action"] == "installed"
    assert upgraded["version"] == "9.9.9"
    assert (jsaddons / "zhproof_9.9.9" / "ui" / "taskpane.html").is_file()
    assert not target.exists()
    assert wps_addin.get_addin_status(jsaddons, "0.5.1")["installed"] is False
    assert wps_addin.get_addin_status(jsaddons, "9.9.9")["installed"] is True


# ---------------------------------------------------------------------------
# win_utils.py
# ---------------------------------------------------------------------------
@pytest.mark.skipif(not WINDOWS, reason="Windows 命名互斥体测试")
def test_single_instance_mutex_first_wins_and_reacquires():
    name = _unique_name("mutex")
    first = win_utils.SingleInstanceMutex(name)
    second = win_utils.SingleInstanceMutex(name)
    assert first.acquired is False and second.acquired is False
    assert first.acquire() is True
    assert first.acquired is True
    assert second.acquire() is False
    assert second.acquired is False
    second.release()  # 未获得时 release 必须是安全的
    first.release()
    assert first.acquired is False
    assert first.acquire() is True
    first.release()

    with win_utils.SingleInstanceMutex(name) as holder:
        assert holder.acquired is True
        with win_utils.SingleInstanceMutex(name) as blocked:
            assert blocked.acquired is False
    with win_utils.SingleInstanceMutex(name) as again:
        assert again.acquired is True


@pytest.mark.skipif(not WINDOWS, reason="Windows 命名事件测试")
def test_named_stop_event_signal_wait_reset_and_close():
    name = _unique_name("event")
    assert win_utils.signal_stop_event(name) is False
    first = win_utils.StopEvent(name)
    second = win_utils.StopEvent(name)
    try:
        assert first.manual_reset is True
        assert first.wait(0) is False
        assert second.wait(0) is False
        assert win_utils.signal_stop_event(name) is True
        assert first.wait(2.0) is True
        assert second.is_set() is True and second.wait(0) is True
        # 手动重置：触发后保持置位，ResetEvent 才清除。
        assert second.wait(0) is True
        assert first.reset() is True
        assert first.wait(0) is False and second.wait(0) is False
        assert first.set() is True
        assert second.wait(2.0) is True
    finally:
        first.close()
        second.close()
    assert win_utils.signal_stop_event(name) is False
    assert first.wait(0) is False  # 关闭后不再等待


def test_pid_file_roundtrip_and_safe_removal(tmp_path):
    pid_file = tmp_path / "nested" / "zhproof-desktop.pid"
    assert win_utils.read_pid_file(pid_file) is None
    payload = win_utils.write_pid_file(
        pid_file,
        pid=4242,
        extra={"host": "127.0.0.1", "port": 8765, "version": "0.5.1"},
    )
    assert payload["pid"] == 4242
    data = win_utils.read_pid_file(pid_file)
    assert data is not None
    assert data["pid"] == 4242
    assert data["host"] == "127.0.0.1" and data["port"] == 8765 and data["version"] == "0.5.1"
    assert isinstance(data["started_at"], (int, float))

    assert win_utils.remove_pid_file(pid_file, expected_pid=1) is False
    assert pid_file.exists()
    assert win_utils.remove_pid_file(pid_file, expected_pid=4242) is True
    assert not pid_file.exists()
    assert win_utils.remove_pid_file(pid_file) is False

    pid_file.write_text("{broken json", encoding="utf-8")
    assert win_utils.read_pid_file(pid_file) is None
    assert win_utils.remove_pid_file(pid_file, expected_pid=4242) is False
    pid_file.unlink()

    # extra 中的 pid 不能覆盖显式 pid；默认取当前进程 PID。
    win_utils.write_pid_file(pid_file, extra={"pid": 999, "host": "127.0.0.1"})
    assert win_utils.read_pid_file(pid_file)["pid"] == os.getpid()


def test_stop_running_instance_cleans_corrupt_stale_pid_file(tmp_path):
    pid_file = tmp_path / "stale.pid"
    pid_file.write_text("{broken", encoding="utf-8")
    result = win_utils.stop_running_instance(_unique_name("event"), pid_file, timeout_seconds=0.1)
    assert result["ok"] is True
    assert result["pid"] is None
    assert result["exited"] is True
    assert not pid_file.exists()


def test_pid_and_process_image_checks():
    assert win_utils.is_pid_running(os.getpid()) is True
    assert win_utils.is_pid_running(0) is False
    assert win_utils.is_pid_running(-5) is False
    expected = (Path(sys.executable).name, "python.exe", "pythonw.exe")
    assert win_utils.is_expected_process(os.getpid(), expected) is True
    assert win_utils.is_expected_process(os.getpid(), ("definitely-not-zhproof.exe",)) is False
    assert win_utils.is_expected_process(os.getpid(), ()) is False


@pytest.mark.skipif(not WINDOWS, reason="Windows 守护子进程端到端测试")
def test_no_tray_subprocess_lifecycle_status_and_stop_running_cli(tmp_path, monkeypatch, capsys):
    port = _free_port()
    mutex_name = _unique_name("mutex")
    event_name = _unique_name("event")
    pid_file = tmp_path / "desktop.pid"
    env = _desktop_env(tmp_path)
    args = [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "zhproof.desktop",
        "--no-tray",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--mutex-name",
        mutex_name,
        "--stop-event-name",
        event_name,
        "--pid-file",
        str(pid_file),
        "--config",
        str(tmp_path / "providers.json"),
        "--prompts",
        str(tmp_path / "prompts.json"),
        "--rag-db",
        str(tmp_path / "rag.sqlite3"),
    ]
    proc = subprocess.Popen(
        args,
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        deadline = time.monotonic() + 30
        health = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                output = proc.stdout.read() if proc.stdout is not None else ""
                pytest.fail(f"守护进程提前退出（code={proc.returncode}）：{output}")
            if pid_file.exists():
                health = service.probe_health("127.0.0.1", port, timeout=0.3)
                if health and health.get("service") == "zhproof":
                    break
            time.sleep(0.1)
        assert health is not None and health.get("service") == "zhproof", "托管服务未在超时内就绪"
        pid_data = win_utils.read_pid_file(pid_file)
        assert pid_data is not None
        assert pid_data["pid"] == proc.pid
        assert pid_data["host"] == "127.0.0.1"
        assert pid_data["port"] == port
        assert pid_data["version"] == __version__

        # 第二个实例：同一互斥体，应以 0 快速退出且不影响首个实例。
        second = subprocess.run(
            args,
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        assert second.returncode == 0, second.stdout + second.stderr
        assert service.probe_health("127.0.0.1", port, timeout=1.0) is not None

        # --status：真实 HTTP 健康检查 + 临时 jsaddons 目录 + 假注册表。
        fake_reg = _FakeRegistry()
        monkeypatch.setattr(win_utils, "_reg_module", fake_reg)
        monkeypatch.setattr(paths, "user_home_dir", lambda: tmp_path / "home" / ".zhproof")
        jsaddons = tmp_path / "jsaddons-status"
        jsaddons.mkdir()
        capsys.readouterr()
        rc = tray.main(
            [
                "--status",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--jsaddons-dir",
                str(jsaddons),
            ]
        )
        payload = json.loads(capsys.readouterr().out)
        assert rc == 0
        assert payload["server_running"] is True
        assert payload["health"]["service"] == "zhproof"
        assert payload["port"] == port
        assert payload["addin"]["installed"] is False
        assert payload["autostart"] is False
        assert payload["log_file"] == str(tmp_path / "home" / ".zhproof" / "logs" / "zhproof-desktop.log")

        # --stop-running 通过命名事件让子进程优雅退出（不触发强制结束）。
        started = time.monotonic()
        rc = tray.main(
            [
                "--stop-running",
                "--stop-event-name",
                event_name,
                "--pid-file",
                str(pid_file),
            ]
        )
        stop_payload = json.loads(capsys.readouterr().out)
        elapsed = time.monotonic() - started
        assert rc == 0
        assert stop_payload["ok"] is True
        assert stop_payload["signaled"] is True
        assert stop_payload["pid"] == proc.pid
        assert stop_payload["exited"] is True
        assert stop_payload["forced"] is False
        assert elapsed < 5.0, f"优雅停止耗时过长：{elapsed:.2f}s"

        output = proc.communicate(timeout=8)[0]
        assert proc.returncode == 0, output
        assert not pid_file.exists(), "退出清理应删除 PID 文件"
        assert service.probe_health("127.0.0.1", port, timeout=0.3) is None
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass


@pytest.mark.skipif(not WINDOWS, reason="Windows 强制结束端到端测试")
def test_stop_running_instance_force_kills_after_timeout(tmp_path):
    event_name = _unique_name("event")
    pid_file = tmp_path / "desktop.pid"
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not win_utils.is_pid_running(child.pid):
            time.sleep(0.02)
        win_utils.write_pid_file(pid_file, pid=child.pid, extra={"host": "127.0.0.1", "port": 0})
        started = time.monotonic()
        result = win_utils.stop_running_instance(event_name, pid_file, timeout_seconds=0.4)
        assert result["ok"] is True
        assert result["signaled"] is False
        assert result["pid"] == child.pid
        assert result["forced"] is True
        assert result["exited"] is True
        assert time.monotonic() - started < 5.0
        assert child.wait(timeout=5) is not None
        assert not pid_file.exists()
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.skipif(not WINDOWS, reason="Windows PID 复用防护测试")
def test_stop_running_instance_refuses_unexpected_process_image(tmp_path):
    event_name = _unique_name("event")
    pid_file = tmp_path / "desktop.pid"
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        win_utils.write_pid_file(pid_file, pid=child.pid, extra={"host": "127.0.0.1", "port": 0})
        result = win_utils.stop_running_instance(
            event_name,
            pid_file,
            timeout_seconds=0.3,
            expected_images=("zhproof-desktop.exe",),
        )
        assert result["ok"] is False
        assert result["forced"] is False
        assert result["exited"] is False
        assert child.poll() is None, "映像校验不通过时绝不能误杀无关进程"
        assert pid_file.exists(), "未成功停止时不应删除 PID 文件"
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)


def test_build_autostart_command_frozen_and_source(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "frozen", raising=False)
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    pythonw = tmp_path / "pythonw.exe"
    monkeypatch.setattr(sys, "executable", str(python))
    assert win_utils.build_autostart_command() == f'"{python}" -m zhproof.desktop --background'
    pythonw.write_text("", encoding="utf-8")
    assert win_utils.build_autostart_command() == f'"{pythonw}" -m zhproof.desktop --background'
    explicit = tmp_path / "custom-python.exe"
    assert win_utils.build_autostart_command(explicit) == f'"{explicit}" -m zhproof.desktop --background'

    frozen_exe = tmp_path / "zhproof-desktop.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(frozen_exe))
    assert win_utils.build_autostart_command() == f'"{frozen_exe}" --background'
    other_exe = tmp_path / "other" / "zhproof-desktop.exe"
    assert win_utils.build_autostart_command(other_exe) == f'"{other_exe}" --background'


def test_autostart_with_fake_registry(tmp_path, monkeypatch):
    assert win_utils.RUN_REG_KEY == r"Software\Microsoft\Windows\CurrentVersion\Run"
    assert win_utils.RUN_VALUE_NAME == "zhproof"
    fake = _FakeRegistry()
    monkeypatch.setattr(win_utils, "_reg_module", fake)
    assert win_utils.is_autostart_enabled() is False

    command = '"C:\\Program Files\\zhproof\\zhproof-desktop.exe" --background'
    assert win_utils.set_autostart_enabled(True, command=command) is True
    assert win_utils.is_autostart_enabled() is True
    assert fake.values[win_utils.RUN_REG_KEY][win_utils.RUN_VALUE_NAME] == (command, fake.REG_SZ)

    assert win_utils.set_autostart_enabled(False) is True
    assert win_utils.is_autostart_enabled() is False
    assert win_utils.set_autostart_enabled(False) is True  # 已不存在也算成功

    # 未显式传 command 时使用当前解释器的自启命令行。
    assert win_utils.set_autostart_enabled(True) is True
    stored = fake.values[win_utils.RUN_REG_KEY][win_utils.RUN_VALUE_NAME][0]
    assert stored.endswith("-m zhproof.desktop --background")
    assert stored.startswith('"')

    # 显式注入 reg_module 参数（不依赖模块级 _reg_module）。
    fake2 = _FakeRegistry()
    assert win_utils.set_autostart_enabled(True, "zhproof --background", reg_module=fake2) is True
    assert win_utils.is_autostart_enabled(reg_module=fake2) is True
    assert win_utils.set_autostart_enabled(False, reg_module=fake2) is True
    assert win_utils.is_autostart_enabled(reg_module=fake2) is False

    fake2.fail_on_set = PermissionError("access denied")
    assert win_utils.set_autostart_enabled(True, "zhproof --background", reg_module=fake2) is False
    assert win_utils.is_autostart_enabled(reg_module=object()) is False


# ---------------------------------------------------------------------------
# service.py
# ---------------------------------------------------------------------------
def test_probe_health_validates_json_and_bypasses_system_proxy(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    monkeypatch.setenv("no_proxy", "")

    with _payload_server({"ok": True, "service": "zhproof", "version": "test"}) as port:
        health = service.probe_health("127.0.0.1", port, timeout=2.0)
        assert health == {"ok": True, "service": "zhproof", "version": "test"}

    with _payload_server({"ok": False, "service": "zhproof"}) as port:
        assert service.probe_health("127.0.0.1", port, timeout=2.0) is None

    assert service.probe_health("127.0.0.1", _free_port(), timeout=0.3) is None


def test_controller_start_idempotent_stop_and_restart(tmp_path):
    port = _free_port()
    controller = _controller(tmp_path, port)
    try:
        initial = controller.snapshot()
        assert initial == {
            "status": "stopped",
            "host": "127.0.0.1",
            "port": port,
            "url": f"http://127.0.0.1:{port}",
            "managed": False,
            "health": None,
            "last_error": None,
        }
        first = controller.start()
        assert first["status"] == "running"
        assert first["ok"] is True and first["managed"] is True
        assert first["port"] == port
        assert first["health"]["service"] == "zhproof"
        server_obj, thread_obj = controller.server, controller.thread
        assert server_obj is not None and thread_obj is not None and thread_obj.is_alive()
        assert service.probe_health("127.0.0.1", port)["service"] == "zhproof"

        second = controller.start()
        assert second["status"] == "running" and second["ok"] is True
        assert controller.server is server_obj and controller.thread is thread_obj, "重复 start 不应重建服务"

        stopped = controller.stop()
        assert stopped["status"] == "stopped"
        assert stopped["ok"] is True and stopped["exited"] is True
        assert stopped["managed"] is False and stopped["health"] is None
        assert controller.server is None and controller.thread is None
        assert not thread_obj.is_alive()
        assert service.probe_health("127.0.0.1", port, timeout=0.3) is None

        assert controller.stop()["ok"] is True, "stop 应可安全重复调用"

        restarted = controller.restart()
        assert restarted["status"] == "running" and restarted["ok"] is True
        assert controller.server is not server_obj
        assert restarted["health"]["service"] == "zhproof"
        assert controller.stop()["status"] == "stopped"
    finally:
        controller.stop()


def test_controller_reads_token_from_config_and_supports_ephemeral_port(tmp_path):
    config = tmp_path / "providers-with-token.json"
    config.write_text(
        json.dumps(
            {
                "version": 1,
                "active_provider": "mock",
                "providers": [{"id": "mock", "type": "mock", "display_name": "Mock"}],
                "embedding": {"timeout_seconds": 3},
                "server": {"token": "local-secret-token"},
            }
        ),
        encoding="utf-8",
    )
    controller = _controller(tmp_path, 0, config_path=config)
    try:
        result = controller.start()
        assert result["status"] == "running"
        assert controller.port > 0, "port=0 时应回填实际监听端口"
        assert result["port"] == controller.port
        assert result["url"].endswith(f":{controller.port}")
        assert result["health"]["token_required"] is True
        assert controller.server.token == "local-secret-token"
        assert service.probe_health("127.0.0.1", controller.port, timeout=1.0) is not None
    finally:
        controller.stop()


def test_controller_recognizes_external_service_and_never_stops_it(tmp_path):
    config = tmp_path / "external-providers.json"
    external = create_server(
        "127.0.0.1",
        0,
        config_path=config,
        prompts_path=tmp_path / "external-prompts.json",
        rag_db_path=tmp_path / "external-rag.sqlite3",
    )
    port = int(external.server_address[1])
    thread = threading.Thread(target=external.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and service.probe_health("127.0.0.1", port, timeout=0.3) is None:
        time.sleep(0.05)
    assert service.probe_health("127.0.0.1", port, timeout=0.5)["service"] == "zhproof"

    controller = _controller(tmp_path, port)
    try:
        result = controller.start()
        assert result["status"] == "external"
        assert result["ok"] is True and result["managed"] is False
        assert result["health"]["service"] == "zhproof"
        assert controller.server is None and controller.thread is None

        stopped = controller.stop()
        assert stopped["status"] == "external"
        assert stopped["ok"] is True and stopped["managed"] is False
        assert "外部" in stopped["message"]
        assert service.probe_health("127.0.0.1", port, timeout=0.5), "外部服务不能被控制器停止"

        again = controller.restart()
        assert again["status"] == "external" and again["managed"] is False
        assert "外部" in again["message"] or "外部" in str(again.get("message"))
        assert service.probe_health("127.0.0.1", port, timeout=0.5), "restart 也不能停止外部服务"
    finally:
        controller.stop()
        external.shutdown()
        external.server_close()
        thread.join(timeout=5)


def test_controller_detects_non_zhproof_port_conflict(tmp_path):
    with _payload_server({"ok": True, "service": "someone-else"}) as port:
        controller = _controller(tmp_path, port)
        try:
            result = controller.start()
            assert result["status"] == "port_conflict"
            assert result["ok"] is False and result["managed"] is False
            assert controller.server is None and controller.thread is None
            assert "占用" in (result["last_error"] or "")
            assert result["health"] is None
            assert service.is_port_in_use("127.0.0.1", port) is True
        finally:
            controller.stop()

    # 空闲端口：独占绑定探测应返回 False。
    assert service.is_port_in_use("127.0.0.1", _free_port()) is False


@pytest.mark.skipif(not WINDOWS, reason="Windows SO_EXCLUSIVEADDRUSE 独占端口测试")
def test_windows_exclusive_bind_blocks_second_server(tmp_path):
    assert ZhProofHTTPServer.allow_reuse_address is False
    first = create_server(
        "127.0.0.1",
        0,
        config_path=tmp_path / "first-providers.json",
        prompts_path=tmp_path / "first-prompts.json",
        rag_db_path=tmp_path / "first-rag.sqlite3",
    )
    port = int(first.server_address[1])
    try:
        assert first.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) != 0
        with pytest.raises(OSError):
            second = create_server(
                "127.0.0.1",
                port,
                config_path=tmp_path / "second-providers.json",
                prompts_path=tmp_path / "second-prompts.json",
                rag_db_path=tmp_path / "second-rag.sqlite3",
            )
            second.server_close()
    finally:
        first.server_close()


# ---------------------------------------------------------------------------
# tray.py CLI
# ---------------------------------------------------------------------------
def test_status_cli_json_contract_without_touching_real_home(tmp_path, monkeypatch, capsys):
    monkeypatch.delattr(sys, "frozen", raising=False)
    fake_registry = _FakeRegistry()
    monkeypatch.setattr(win_utils, "_reg_module", fake_registry)
    monkeypatch.setattr(paths, "user_home_dir", lambda: tmp_path / "home" / ".zhproof")
    jsaddons = tmp_path / "jsaddons"
    jsaddons.mkdir()
    port = _free_port()

    rc = tray.main(
        [
            "--status",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--jsaddons-dir",
            str(jsaddons),
            "--pid-file",
            str(tmp_path / "desktop.pid"),
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert set(payload) == {
        "version",
        "frozen",
        "host",
        "port",
        "server_running",
        "health",
        "addin",
        "autostart",
        "log_file",
    }
    assert payload["version"] == __version__
    assert payload["frozen"] is False
    assert payload["host"] == "127.0.0.1" and payload["port"] == port
    assert payload["server_running"] is False
    assert payload["health"] is None
    assert payload["addin"]["installed"] is False
    assert payload["autostart"] is False
    assert payload["log_file"] == str(tmp_path / "home" / ".zhproof" / "logs" / "zhproof-desktop.log")

    # 假注册表中的自启状态应实时反映为 true。
    autostart_command = '"C:\\zhproof\\zhproof-desktop.exe" --background'
    assert win_utils.set_autostart_enabled(True, autostart_command) is True
    rc = tray.main(["--status", "--port", str(port), "--jsaddons-dir", str(jsaddons)])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0 and payload["autostart"] is True


def test_install_and_uninstall_addin_cli_routes(tmp_path, capsys):
    source = _make_addin_source(tmp_path)
    jsaddons = tmp_path / "jsaddons"

    rc = tray.main(
        ["--install-addin", "--source-dir", str(source), "--jsaddons-dir", str(jsaddons)]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert payload["version"] == __version__
    assert Path(payload["install_dir"]) == jsaddons / f"zhproof_{__version__}"
    assert (jsaddons / f"zhproof_{__version__}" / "ui" / "taskpane.html").is_file()
    assert (jsaddons / "publish.xml").is_file()

    rc = tray.main(["--uninstall-addin", "--jsaddons-dir", str(jsaddons)])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["ok"] is True
    assert payload["removed_entries"] == 1
    assert not (jsaddons / f"zhproof_{__version__}").exists()

    # 源目录不存在：输出 JSON 错误并返回 1。
    rc = tray.main(
        [
            "--install-addin",
            "--source-dir",
            str(tmp_path / "missing-source"),
            "--jsaddons-dir",
            str(jsaddons),
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["ok"] is False
    assert payload["error"]


def _make_winerror5(msg: str = "拒绝访问。") -> PermissionError:
    exc = PermissionError(13, msg)
    exc.winerror = 5  # type: ignore[attr-defined]
    return exc


def test_install_addin_retries_transient_winerror5_on_replace(tmp_path, monkeypatch):
    source = _make_addin_source(tmp_path, version="0.5.3")
    jsaddons = tmp_path / "jsaddons"
    jsaddons.mkdir()
    monkeypatch.setattr(wps_addin, "_RETRY_BASE_DELAY", 0.0)

    real_replace = wps_addin.os.replace
    attempts = {"dir": 0}

    def flaky_replace(src, dst):
        if Path(src).name.startswith(".zhproof_0.5.3.install-"):
            attempts["dir"] += 1
            if attempts["dir"] <= 2:
                raise _make_winerror5()
        return real_replace(src, dst)

    monkeypatch.setattr(wps_addin.os, "replace", flaky_replace)
    result = wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.3")

    assert result["ok"] is True
    assert result["install_method"] == "atomic_replace"
    assert attempts["dir"] == 3
    assert (jsaddons / "zhproof_0.5.3" / "ui" / "taskpane.html").is_file()
    assert wps_addin.get_addin_status(jsaddons, "0.5.3")["installed"] is True


def test_install_addin_falls_back_to_in_place_copy_when_dir_replace_denied(tmp_path, monkeypatch):
    source = _make_addin_source(tmp_path, version="0.5.3")
    jsaddons = tmp_path / "jsaddons"
    target = jsaddons / "zhproof_0.5.3"
    target.mkdir(parents=True)
    (target / "stale.txt").write_text("stale", encoding="utf-8")
    leftover = jsaddons / ".zhproof_0.5.3.install-deadbeef"
    leftover.mkdir()
    (leftover / "partial.js").write_text("// partial", encoding="utf-8")
    third_dir = jsaddons / "third_party_addon"
    third_dir.mkdir()
    (third_dir / "keep.txt").write_text("keep", encoding="utf-8")
    publish = jsaddons / "publish.xml"
    publish.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<jsplugins>\n"
        '  <jsplugin name="third_party" type="wps" url="third_party_addon" version="1.0.0" enable="enable_dev" />\n'
        "</jsplugins>\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(wps_addin, "_RETRY_BASE_DELAY", 0.0)
    real_replace = wps_addin.os.replace

    def deny_dir_replace(src, dst):
        src_name = Path(src).name
        if src_name.startswith(".zhproof_") or Path(dst).name.startswith(".zhproof_"):
            raise _make_winerror5()
        return real_replace(src, dst)

    monkeypatch.setattr(wps_addin.os, "replace", deny_dir_replace)
    result = wps_addin.install_addin(source_dir=source, jsaddons_dir=jsaddons, version="0.5.3")

    assert result["ok"] is True
    assert result["install_method"] == "in_place_fallback"
    assert result["preserved_plugins"] == ["third_party"]
    assert (target / "manifest.xml").is_file()
    assert (target / "ribbon.xml").is_file()
    assert (target / "ui" / "taskpane.html").is_file()
    assert not (target / "stale.txt").exists()
    assert not leftover.exists()
    assert (third_dir / "keep.txt").is_file()
    assert wps_addin.get_addin_status(jsaddons, "0.5.3")["installed"] is True


def test_atomic_write_bytes_falls_back_to_direct_write_when_replace_denied(tmp_path, monkeypatch):
    publish = tmp_path / "publish.xml"
    publish.write_bytes(b'<?xml version="1.0" encoding="utf-8"?><jsplugins />')
    monkeypatch.setattr(wps_addin, "_RETRY_BASE_DELAY", 0.0)

    def always_deny(src, dst):
        raise _make_winerror5()

    monkeypatch.setattr(wps_addin.os, "replace", always_deny)
    payload = b'<?xml version="1.0" encoding="utf-8"?><jsplugins><jsplugin name="zhproof" /></jsplugins>'
    wps_addin._atomic_write_bytes(publish, payload)

    assert publish.read_bytes() == payload
    assert list(tmp_path.glob("publish.xml.*.tmp")) == []
