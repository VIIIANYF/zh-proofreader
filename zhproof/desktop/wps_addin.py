"""WPS JS 加载项安全安装、卸载与状态检测。

设计要点：
- 只管理 ``publish.xml`` 中 ``name="zhproof"`` 的条目与 ``zhproof_<版本>`` 目录；
  其他第三方 ``<jsplugin>`` / ``<jspluginonline>`` 条目及其目录原样保留。
- ``publish.xml`` 先备份 ``.bak``，再以临时文件 + ``os.replace`` 原子写回。
- 无法解析的 ``publish.xml`` 先备份再用新的 ``<jsplugins>`` 重建，避免破坏原文件。
- 永远不触碰 ``~/.zhproof`` 用户数据目录。
"""

from __future__ import annotations

import errno
import fnmatch
import logging
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from .. import __version__
from .paths import bundled_addin_dir, default_jsaddons_dir

LOGGER = logging.getLogger("zhproof.desktop.wps_addin")

ADDIN_NAME = "zhproof"
PUBLISH_FILENAME = "publish.xml"
REQUIRED_SOURCE_FILES = ("manifest.xml", "ribbon.xml")
REQUIRED_INSTALL_FILES = ("manifest.xml", "ribbon.xml", "ui/taskpane.html")

# 只匹配本工具的版本目录：zhproof_<数字...> 或字面量 zhproof_；不碰第三方目录。
_OLD_VERSION_DIR_RE = re.compile(r"^zhproof_(?:\d|$)")
# 只匹配本工具安装/替换失败遗留的临时目录，不碰第三方。
_LEFTOVER_TEMP_DIR_RE = re.compile(r"^\.zhproof_.*\.(?:install|old)-")

_RETRY_ATTEMPTS = 8
_RETRY_BASE_DELAY = 0.08

_IGNORED_COPY_NAMES = (
    "node_modules",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".git",
    ".DS_Store",
    "Thumbs.db",
)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _local_tag(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _is_blank(raw: bytes) -> bool:
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    return not raw.strip()


def _parse_publish_bytes(raw: bytes) -> ET.Element:
    """解析 publish.xml 字节；空文件返回新的 ``<jsplugins>`` 根。"""
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    if not raw.strip():
        return ET.Element("jsplugins")
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        root = ET.fromstring(raw, parser=parser)
    except ET.ParseError:
        raise
    if _local_tag(root.tag).lower() != "jsplugins":
        raise ET.ParseError(f"publish.xml 根元素不是 jsplugins：{root.tag!r}")
    return root


def _serialize_publish(root: ET.Element) -> bytes:
    try:
        ET.indent(root, space="  ")
    except (AttributeError, TypeError):  # pragma: no cover - 兼容旧 Python
        pass
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _is_transient_fs_lock(exc: BaseException) -> bool:
    """判断是否为 Windows 杀软扫描/进程占用导致的临时文件锁或拒绝访问。"""
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError):
        if getattr(exc, "winerror", None) in {5, 32, 33}:
            return True
        if exc.errno in {errno.EACCES, errno.EPERM, errno.EBUSY}:
            return True
    return False


def _clear_readonly(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _rmtree_best_effort(path: Path) -> None:
    """尽力删除目录（先清除只读位），失败只记日志不抛异常。"""
    if not path.exists() and not path.is_symlink():
        return
    if path.is_symlink() or path.is_file():
        _clear_readonly(path)
        try:
            path.unlink()
        except OSError:
            LOGGER.warning("清理临时文件失败：%s", path, exc_info=True)
        return

    def _onexc(_func: Any, target: str, exc: BaseException) -> None:
        if _is_transient_fs_lock(exc):
            _clear_readonly(Path(target))
            try:
                if os.path.isdir(target) and not os.path.islink(target):
                    os.rmdir(target)
                else:
                    os.unlink(target)
            except OSError:
                pass

    try:
        shutil.rmtree(path, onexc=_onexc)
    except TypeError:  # pragma: no cover - 兼容 Python < 3.12
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        LOGGER.warning("清理临时目录失败：%s", path, exc_info=True)


def _replace_with_retry(
    src: Path,
    dst: Path,
    *,
    attempts: int | None = None,
    base_delay: float | None = None,
) -> None:
    """带退避重试的 os.replace，应对 Windows 杀软瞬间占用句柄。"""
    max_attempts = _RETRY_ATTEMPTS if attempts is None else max(1, attempts)
    delay = _RETRY_BASE_DELAY if base_delay is None else max(0.0, base_delay)
    for attempt in range(max_attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            if not _is_transient_fs_lock(exc) or attempt + 1 >= max_attempts:
                raise
            if delay > 0:
                time.sleep(delay * (attempt + 1))


def _should_ignore_name(name: str) -> bool:
    return any(fnmatch.fnmatch(name, pattern) for pattern in _IGNORED_COPY_NAMES)


def _copy_file_with_retry(src: Path, dst: Path, *, attempts: int = 4) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    last_exc: OSError | None = None
    for attempt in range(max(1, attempts)):
        if dst.exists():
            _clear_readonly(dst)
        try:
            shutil.copy2(src, dst)
            return
        except OSError as exc:
            last_exc = exc
            if not _is_transient_fs_lock(exc):
                raise
            if _RETRY_BASE_DELAY > 0:
                time.sleep(_RETRY_BASE_DELAY * (attempt + 1))
    # 某些企业安全策略允许写内容但拦截 metadata 复制（utime/copystat）。
    if last_exc is not None and _is_transient_fs_lock(last_exc):
        _clear_readonly(dst)
        dst.write_bytes(src.read_bytes())
        return
    if last_exc is not None:  # pragma: no cover
        raise last_exc


def _copy_tree_in_place(source: Path, target: Path) -> None:
    """原地同步目录内容（避免目录级 os.replace 被 WinError 5 拦截）。"""
    target.mkdir(parents=True, exist_ok=True)
    expected_rel_files: set[Path] = set()
    expected_rel_dirs: set[Path] = set()

    for root_str, dirnames, filenames in os.walk(source):
        dirnames[:] = [d for d in dirnames if not _should_ignore_name(d)]
        root_path = Path(root_str)
        rel_root = root_path.relative_to(source)
        if rel_root != Path("."):
            expected_rel_dirs.add(rel_root)
            (target / rel_root).mkdir(parents=True, exist_ok=True)
        for filename in filenames:
            if _should_ignore_name(filename):
                continue
            rel_file = rel_root / filename if rel_root != Path(".") else Path(filename)
            expected_rel_files.add(rel_file)
            _copy_file_with_retry(root_path / filename, target / rel_file)

    # 尽力清理不再需要的旧文件与空目录；个别陈旧文件被锁不中断安装。
    for root_str, dirnames, filenames in os.walk(target, topdown=False):
        root_path = Path(root_str)
        rel_root = root_path.relative_to(target)
        for filename in filenames:
            rel_file = rel_root / filename if rel_root != Path(".") else Path(filename)
            if rel_file not in expected_rel_files:
                stale = target / rel_file
                _clear_readonly(stale)
                try:
                    stale.unlink()
                except OSError:
                    LOGGER.warning("清理旧加载项文件失败（已忽略）：%s", stale, exc_info=True)
        if rel_root != Path(".") and rel_root not in expected_rel_dirs:
            try:
                root_path.rmdir()
            except OSError:
                pass

    for relative in REQUIRED_SOURCE_FILES:
        if not (target / relative).is_file():
            raise ValueError(f"复制 WPS 加载项失败，缺少 {relative}：{source}")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            _replace_with_retry(temp_path, path)
            return
        except OSError as exc:
            if not _is_transient_fs_lock(exc):
                raise
            LOGGER.warning("原子替换 %s 被拦截（%s），回退为直接写入", path, exc)
            last_exc: OSError = exc
            for attempt in range(4):
                _clear_readonly(path)
                try:
                    with open(path, "wb") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    return
                except OSError as write_exc:
                    last_exc = write_exc
                    if not _is_transient_fs_lock(write_exc):
                        raise
                    if _RETRY_BASE_DELAY > 0:
                        time.sleep(_RETRY_BASE_DELAY * (attempt + 1))
            raise last_exc
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:  # pragma: no cover
                pass


def _backup_publish(publish: Path) -> Path | None:
    """在修改前把现有 publish.xml 原样备份为 publish.xml.bak。"""
    if not publish.is_file():
        return None
    backup = publish.with_name(publish.name + ".bak")
    shutil.copy2(publish, backup)
    return backup


def _plugin_names(root: ET.Element) -> list[str]:
    """按出现顺序列出仍保留在 publish.xml 中的其他插件名。"""
    names: list[str] = []
    for child in root:
        if not isinstance(child.tag, str):
            continue
        name = child.get("name")
        if name and name != ADDIN_NAME and name not in names:
            names.append(name)
    return names


def _read_publish(publish: Path) -> tuple[ET.Element | None, str, str | None]:
    """读取 publish.xml；返回 (root 或 None, 状态, 说明)。不修改磁盘。"""
    if not publish.is_file():
        return None, "missing", None
    try:
        raw = publish.read_bytes()
    except OSError as exc:
        return None, "unreadable", f"读取 publish.xml 失败：{exc}"
    if _is_blank(raw):
        return ET.Element("jsplugins"), "empty", "publish.xml 为空文件，已按空配置处理。"
    try:
        root = _parse_publish_bytes(raw)
    except (ET.ParseError, UnicodeDecodeError, ValueError) as exc:
        return None, "corrupt", f"publish.xml 已损坏：{exc}"
    return root, "ok", None


def _resolve_install_dir(base: Path, version: str | None, url: str | None) -> Path:
    if url:
        if url.startswith(("http://", "https://")):
            # 离线条目才会指向本地目录；这里只做防御，不把 URL 当路径。
            return base / f"{ADDIN_NAME}_{version or __version__}"
        candidate = Path(url)
        if candidate.is_absolute():
            return candidate
        return base / url
    return base / f"{ADDIN_NAME}_{version or __version__}"


def _is_managed_old_dir(name: str) -> bool:
    return bool(_OLD_VERSION_DIR_RE.match(name))


def _remove_managed_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    else:
        shutil.rmtree(path)


# ---------------------------------------------------------------------------
# 状态
# ---------------------------------------------------------------------------
def get_addin_status(jsaddons_dir: Path | None = None, version: str | None = None) -> dict[str, Any]:
    """检查 WPS 加载项安装状态。

    ``version`` 为期望版本：传入后只有版本号一致才算 ``installed``；不传时只要存在
    离线的 ``<jsplugin name="zhproof">`` 且对应目录存在即视为已安装。
    """
    base = Path(jsaddons_dir) if jsaddons_dir is not None else default_jsaddons_dir()
    publish = base / PUBLISH_FILENAME
    status: dict[str, Any] = {
        "installed": False,
        "name": ADDIN_NAME,
        "version": None,
        "url": None,
        "install_dir": None,
        "publish_xml": str(publish),
        "entry_found": False,
        "dir_exists": False,
        "files_ok": False,
        "publish_status": "missing",
        "expected_version": version,
    }

    root, publish_status, message = _read_publish(publish)
    status["publish_status"] = publish_status
    if message:
        status["message"] = message
    if publish_status == "unreadable":
        status["error"] = message
        return status

    entry: ET.Element | None = None
    online_entry: ET.Element | None = None
    if root is not None:
        for child in root:
            if not isinstance(child.tag, str) or child.get("name") != ADDIN_NAME:
                continue
            tag = _local_tag(child.tag).lower()
            if tag == "jsplugin" and entry is None:
                entry = child
            elif tag == "jspluginonline" and online_entry is None:
                online_entry = child

    if entry is not None:
        entry_version = (entry.get("version") or "").strip() or None
        entry_url = (entry.get("url") or "").strip() or None
        install_dir = _resolve_install_dir(base, entry_version, entry_url)
        status.update(
            {
                "entry_found": True,
                "version": entry_version,
                "url": entry_url,
                "install_dir": str(install_dir),
            }
        )
        dir_exists = install_dir.is_dir()
        files_ok = bool(
            dir_exists
            and all((install_dir / relative).is_file() for relative in REQUIRED_INSTALL_FILES)
        )
        version_matches = version is None or entry_version == str(version)
        status["dir_exists"] = dir_exists
        status["files_ok"] = files_ok
        status["installed"] = bool(dir_exists and version_matches)
        if online_entry is not None:
            status["online_entry_present"] = True
    else:
        candidate_version = version or __version__
        install_dir = base / f"{ADDIN_NAME}_{candidate_version}"
        status["install_dir"] = str(install_dir)
        status["dir_exists"] = install_dir.is_dir()
        status["online_entry_present"] = online_entry is not None
    return status


# ---------------------------------------------------------------------------
# 安装 / 卸载
# ---------------------------------------------------------------------------
def install_addin(
    source_dir: Path | None = None,
    jsaddons_dir: Path | None = None,
    version: str | None = None,
    clean_old_versions: bool = True,
) -> dict[str, Any]:
    """把加载项复制到 ``jsaddons_dir/zhproof_<version>`` 并安全更新 publish.xml。"""
    version_text = str(version if version is not None else __version__).strip()
    if (
        not version_text
        or version_text in {".", ".."}
        or "/" in version_text
        or "\\" in version_text
        or ":" in version_text
    ):
        raise ValueError(f"无效的加载项版本号：{version_text!r}")

    source = Path(source_dir) if source_dir is not None else bundled_addin_dir()
    if not source.is_dir():
        raise FileNotFoundError(f"找不到 WPS 加载项源目录：{source}")
    for relative in REQUIRED_SOURCE_FILES:
        if not (source / relative).is_file():
            raise ValueError(f"WPS 加载项源目录缺少 {relative}：{source}")

    base = Path(jsaddons_dir) if jsaddons_dir is not None else default_jsaddons_dir()
    base.mkdir(parents=True, exist_ok=True)
    target_name = f"{ADDIN_NAME}_{version_text}"
    target = base / target_name

    staging = Path(tempfile.mkdtemp(prefix=f".{target_name}.install-", dir=str(base)))
    moved = False
    backup: Path | None = None
    install_method = "atomic_replace"
    try:
        shutil.copytree(
            source,
            staging,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(*_IGNORED_COPY_NAMES),
        )
        for relative in REQUIRED_SOURCE_FILES:
            if not (staging / relative).is_file():
                raise ValueError(f"复制 WPS 加载项失败，缺少 {relative}：{source}")

        try:
            # 首选原子替换：先把旧目标挪走，再把新目录换入。
            if target.exists() or target.is_symlink():
                backup = base / f".{target_name}.old-{uuid.uuid4().hex}"
                _replace_with_retry(target, backup)
            _replace_with_retry(staging, target)
            moved = True
        except OSError as exc:
            if not _is_transient_fs_lock(exc):
                if backup is not None and backup.exists() and not target.exists():
                    try:
                        _replace_with_retry(backup, target, attempts=2)
                        backup = None
                    except OSError:
                        pass
                raise
            # Windows 安全软件/杀软实时扫描常对新写入的 JS 目录抛出 WinError 5；
            # 先尽力还原旧目标（若已移走），再回退为原地逐文件同步。
            LOGGER.warning("目录原子替换 %s -> %s 失败（%s），回退为原地同步复制", staging, target, exc)
            if backup is not None and backup.exists() and not target.exists():
                try:
                    _replace_with_retry(backup, target, attempts=2)
                    backup = None
                except OSError:
                    LOGGER.warning("恢复旧目录 %s 失败，将直接原地写入目标目录", backup, exc_info=True)
            _copy_tree_in_place(source, target)
            install_method = "in_place_fallback"
    finally:
        if not moved and staging.exists():
            _rmtree_best_effort(staging)
        if backup is not None and backup.exists():
            _rmtree_best_effort(backup)

    removed_old_dirs: list[str] = []
    if clean_old_versions:
        for child in sorted(base.iterdir(), key=lambda item: item.name.lower()):
            if child.name == target_name:
                continue
            if not (child.is_dir() or child.is_symlink()):
                continue
            if _LEFTOVER_TEMP_DIR_RE.match(child.name):
                _rmtree_best_effort(child)
                continue
            if not _is_managed_old_dir(child.name):
                continue
            try:
                _remove_managed_path(child)
                removed_old_dirs.append(child.name)
            except OSError:
                LOGGER.warning("清理旧版 WPS 加载项目录失败：%s", child, exc_info=True)

    publish = base / PUBLISH_FILENAME
    root, publish_status, publish_message = _read_publish(publish)
    if root is None:
        # 初次安装（缺失）或 XML 损坏时重建；不可读（权限等）直接抛错避免覆盖。
        if publish_status not in {"missing", "corrupt"}:
            raise OSError(publish_message or f"无法读取 {publish}")
        root = ET.Element("jsplugins")

    removed_entries = 0
    for child in list(root):
        if isinstance(child.tag, str) and child.get("name") == ADDIN_NAME:
            root.remove(child)
            removed_entries += 1
    ET.SubElement(
        root,
        "jsplugin",
        {
            "name": ADDIN_NAME,
            "type": "wps",
            "url": target_name,
            "version": version_text,
            "enable": "enable_dev",
            "install": "null",
            "customDomain": "",
        },
    )
    preserved_plugins = _plugin_names(root)
    backup_path = _backup_publish(publish)
    _atomic_write_bytes(publish, _serialize_publish(root))

    return {
        "ok": True,
        "installed": True,
        "name": ADDIN_NAME,
        "version": version_text,
        "url": target_name,
        "install_dir": str(target),
        "publish_xml": str(publish),
        "removed_old_dirs": removed_old_dirs,
        "preserved_plugins": preserved_plugins,
        "removed_entries": removed_entries,
        "publish_status": publish_status,
        "publish_message": publish_message,
        "backup": str(backup_path) if backup_path else None,
        "install_method": install_method,
    }


def uninstall_addin(jsaddons_dir: Path | None = None) -> dict[str, Any]:
    """仅移除 zhproof 的 publish.xml 条目与 ``zhproof_*`` 版本目录。"""
    base = Path(jsaddons_dir) if jsaddons_dir is not None else default_jsaddons_dir()
    publish = base / PUBLISH_FILENAME
    result: dict[str, Any] = {
        "ok": True,
        "removed_entries": 0,
        "removed_dirs": [],
        "preserved_plugins": [],
        "publish_xml": str(publish),
        "publish_status": "missing",
    }

    root, publish_status, message = _read_publish(publish)
    result["publish_status"] = publish_status
    if message:
        result["message"] = message
    if publish_status in {"unreadable", "corrupt"}:
        result["error"] = message or "publish.xml 无法解析，未做修改"
    elif root is not None:
        removed: list[ET.Element] = []
        for child in list(root):
            if isinstance(child.tag, str) and child.get("name") == ADDIN_NAME:
                root.remove(child)
                removed.append(child)
        result["removed_entries"] = len(removed)
        result["preserved_plugins"] = _plugin_names(root)
        if removed:
            try:
                _backup_publish(publish)
                _atomic_write_bytes(publish, _serialize_publish(root))
            except OSError as exc:
                result["ok"] = False
                result["error"] = f"写回 publish.xml 失败：{exc}"

    removed_dirs: list[str] = []
    if base.is_dir():
        for child in sorted(base.iterdir(), key=lambda item: item.name.lower()):
            if not _is_managed_old_dir(child.name):
                continue
            if not (child.is_dir() or child.is_symlink()):
                continue
            try:
                _remove_managed_path(child)
                removed_dirs.append(child.name)
            except OSError as exc:
                result["ok"] = False
                errors = result.setdefault("errors", [])
                errors.append(f"删除 {child.name} 失败：{exc}")
                LOGGER.warning("删除 WPS 加载项目录失败：%s", child, exc_info=True)
    result["removed_dirs"] = removed_dirs
    return result


def ensure_addin_installed(
    version: str | None = None,
    jsaddons_dir: Path | None = None,
    source_dir: Path | None = None,
) -> dict[str, Any]:
    """仅在缺失、版本不匹配或关键文件缺失时安装；已匹配则只返回状态。"""
    target_version = str(version if version is not None else __version__).strip()
    status = get_addin_status(jsaddons_dir, version=target_version)
    if status.get("installed") and status.get("files_ok"):
        payload = dict(status)
        payload["ok"] = True
        payload["action"] = "already_installed"
        return payload
    payload = install_addin(
        source_dir=source_dir,
        jsaddons_dir=jsaddons_dir,
        version=target_version,
    )
    payload["action"] = "installed"
    return payload
