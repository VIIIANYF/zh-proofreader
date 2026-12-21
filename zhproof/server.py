"""本地校对服务：HTTP/SSE API + Provider / 提示词 / 知识库 / 科学性审校。"""

from __future__ import annotations

import argparse
import inspect
import json
import logging
import os
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .ai.config import (
    ConfigError,
    delete_provider,
    get_embedding_config,
    get_provider,
    get_review_config,
    load_config,
    save_config,
    update_embedding_config,
    update_review_config,
    upsert_provider,
)
from .ai.presets import collect_env_status, list_provider_presets
from .ai.pipeline import ProofreadPipeline, PipelineError
from .ai.prompt_store import (
    delete_prompt_preset,
    get_prompt_preset,
    load_prompts,
    save_prompt_preset,
)
from .ai.providers import OpenAIEmbeddingClient, ProviderError, build_provider
from .ai.types import Block
from .desktop.win_utils import pick_path
from .dictionaries import (
    DEFAULT_USER_DICT,
    DICT_KINDS,
    KIND_META,
    DictionaryError,
    DictionaryStore,
    Entry,
    _parse_entries_json,
    _parse_entries_txt,
    delete_user_entries,
    entry_api_dict,
    load_entries_file,
    load_user_entries,
    normalize_kind,
    normalize_match,
    normalize_rules,
    toggle_user_entry,
    upsert_user_entries,
    write_entries_file,
)
from .engine import ProofreadEngine
from .rag.store import RAGStore
from .review import (
    GeneralScientificReviewAgent,
    list_review_profiles,
    normalize_doc_type,
    normalize_review_mode,
)
from .review.custom_rules import (
    TEMPLATE_FILENAME,
    load_custom_review_rules,
    load_review_rules_template,
)

LOGGER = logging.getLogger("zhproof.server")
MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_BLOCKS = 800
MAX_TOTAL_CHARS = 200_000
CAPABILITIES = [
    "sse",
    "thinking",
    "rag",
    "accepted_docx",
    "provider_presets",
    "list_models",
    "general_review",
    "custom_review_rules",
    "native_path_picker",
    "dictionaries",
]
THINKING_OPTION_KEYS = ("thinking_mode", "reasoning_effort", "thinking_dialect")


class ZhProofHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    if os.name == "nt":
        # Windows 下禁用 SO_REUSEADDR，改由 server_bind 设置 SO_EXCLUSIVEADDRUSE，
        # 避免两个进程静默绑定同一端口。
        allow_reuse_address = False

    def __init__(
        self,
        address: tuple[str, int],
        *,
        config_path: str | Path | None = None,
        token: str = "",
        prompts_path: str | Path | None = None,
        rag_db_path: str | Path | None = None,
        user_dict_path: str | Path | None = None,
    ) -> None:
        super().__init__(address, ZhProofRequestHandler)
        self.config_path = Path(config_path).expanduser() if config_path else None
        self.prompts_path = Path(prompts_path).expanduser() if prompts_path else None
        self.user_dict_path = Path(user_dict_path).expanduser() if user_dict_path else None
        self.token = token
        self.pipeline = ProofreadPipeline(user_dict_path=self.user_dict_path)
        self.rag_store = RAGStore(rag_db_path)
        self.started_at = time.time()

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self) -> None:
        try:
            self.rag_store.close()
        except Exception:  # pragma: no cover - 关闭失败不应影响退出
            LOGGER.debug("关闭知识库连接失败", exc_info=True)
        super().server_close()


class ZhProofRequestHandler(BaseHTTPRequestHandler):
    server_version = f"zhproof/{__version__}"

    @property
    def zh_server(self) -> ZhProofHTTPServer:
        return self.server  # type: ignore[return-value]

    # ---------- helpers ----------
    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-ZhProof-Token")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, message: str) -> None:
        self._send_json(status, {"ok": False, "error": message})

    def _start_sse(self) -> None:
        """发送 SSE 响应头（之后只能写 event-stream，不能再改状态码）。"""
        self.send_response(200)
        self._cors()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True

    def _send_sse(self, event: str, data: dict[str, Any]) -> bool:
        body = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        try:
            self.wfile.write(body.encode("utf-8"))
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True
            return False

    def _read_json(self) -> dict[str, Any] | None:
        length_raw = self.headers.get("Content-Length")
        try:
            length = int(length_raw or "0")
        except ValueError:
            self._error(400, "无效的 Content-Length")
            return None
        if length <= 0:
            self._error(400, "请求体不能为空")
            return None
        if length > MAX_BODY_BYTES:
            self._error(413, "请求体过大")
            return None
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._error(400, f"JSON 解析失败：{exc}")
            return None
        if not isinstance(payload, dict):
            self._error(400, "请求体必须是 JSON 对象")
            return None
        return payload

    def _authorized(self) -> bool:
        token = self.zh_server.token
        if not token:
            return True
        provided = self.headers.get("X-ZhProof-Token", "")
        if provided != token:
            self._error(401, "缺少或错误的 X-ZhProof-Token")
            return False
        return True

    def log_message(self, fmt: str, *args: Any) -> None:
        LOGGER.debug("%s - %s", self.address_string(), fmt % args)

    # ---------- HTTP methods ----------
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/health":
            data, warnings = load_config(self.zh_server.config_path)
            self._send_json(
                200,
                {
                    "ok": True,
                    "service": "zhproof",
                    "version": __version__,
                    "active_provider": data.get("active_provider"),
                    "providers": [provider.get("id") for provider in data.get("providers", [])],
                    "token_required": bool(self.zh_server.token),
                    "warnings": warnings,
                    "capabilities": list(CAPABILITIES),
                },
            )
            return
        if path in {"/providers", "/api/providers"}:
            if not self._authorized():
                return
            data, warnings = load_config(self.zh_server.config_path)
            providers = data.get("providers", [])
            self._send_json(
                200,
                {
                    "ok": True,
                    "active_provider": data.get("active_provider"),
                    "providers": providers,
                    "presets": list_provider_presets(),
                    "env_status": collect_env_status(providers),
                    "warnings": warnings,
                },
            )
            return
        if path in {"/providers/presets", "/api/providers/presets"}:
            if not self._authorized():
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "presets": list_provider_presets(),
                    "env_status": collect_env_status(),
                },
            )
            return
        if path in {"/rules", "/api/rules"}:
            if not self._authorized():
                return
            store = DictionaryStore(user_file=self.zh_server.user_dict_path, load_user=True)
            engine = ProofreadEngine(store)
            self._send_json(
                200,
                {
                    "ok": True,
                    "count": len(engine.rule_infos),
                    "rules": [info.to_dict() for info in engine.rule_infos],
                    "warnings": engine.warnings,
                },
            )
            return
        if path == "/dictionaries":
            if not self._authorized():
                return
            try:
                qs = parse_qs(urlparse(self.path).query)
                kind_filter = (qs.get("kind") or [""])[0].strip()
                query_filter = (qs.get("q") or [""])[0].strip()
                self._send_json(200, self._dictionaries_snapshot(kind_filter=kind_filter, query=query_filter))
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path == "/prompts":
            if not self._authorized():
                return
            try:
                self._send_json(200, self._prompt_response())
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path == "/embedding/config":
            if not self._authorized():
                return
            try:
                data, _warnings = load_config(self.zh_server.config_path)
                self._send_json(200, self._embedding_response(data))
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path == "/review/config":
            if not self._authorized():
                return
            try:
                data, _warnings = load_config(self.zh_server.config_path)
                self._send_json(200, self._review_response(data))
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path == "/review/rules/template":
            if not self._authorized():
                return
            try:
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "filename": TEMPLATE_FILENAME,
                        "content": load_review_rules_template(),
                    },
                )
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path == "/review/modes":
            if not self._authorized():
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "modes": list_review_profiles(),
                    "default_mode": "general",
                },
            )
            return
        if path == "/kb":
            if not self._authorized():
                return
            try:
                self._send_json(200, {"ok": True, "kbs": self.zh_server.rag_store.list_kbs()})
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path.startswith("/kb/") and path.endswith("/documents"):
            if not self._authorized():
                return
            try:
                kb_id = unquote(path[len("/kb/") : -len("/documents")]).strip("/")
                if not kb_id:
                    self._error(404, "未找到该接口")
                    return
                documents = self.zh_server.rag_store.list_documents(kb_id)
                self._send_json(200, {"ok": True, "kb_id": kb_id, "documents": documents})
            except Exception as exc:
                self._handle_post_exception(exc)
            return
        if path in {"/", "/index.html"}:
            self._send_json(
                200,
                {
                    "service": "zhproof local service",
                    "version": __version__,
                    "endpoints": [
                        "GET /health",
                        "GET /providers",
                        "GET /providers/presets",
                        "GET /rules",
                        "GET /dictionaries",
                        "POST /dictionaries/save",
                        "POST /dictionaries/delete",
                        "POST /dictionaries/toggle",
                        "POST /dictionaries/import",
                        "POST /dictionaries/export",
                        "POST /providers/save",
                        "POST /providers/delete",
                        "POST /providers/active",
                        "POST /providers/test",
                        "POST /providers/models",
                        "GET /prompts",
                        "POST /prompts/save",
                        "POST /prompts/delete",
                        "DELETE /prompts/<id>",
                        "GET /embedding/config",
                        "POST /embedding/save",
                        "POST /embedding/test",
                        "GET /review/config",
                        "POST /review/config",
                        "GET /review/rules/template",
                        "POST /review/rules/export-template",
                        "GET /review/modes",
                        "POST /review/stream",
                        "POST /review/general/stream",
                        "POST /review/export-comments",
                        "POST /system/pick-path",
                        "GET /kb",
                        "POST /kb/create",
                        "POST /kb/delete",
                        "POST /kb/import",
                        "POST /kb/query",
                        "POST /kb/reindex",
                        "POST /docx/extract",
                        "POST /check",
                        "POST /check/stream",
                    ],
                },
            )
            return
        self._error(404, "未找到该接口")

    def do_DELETE(self) -> None:  # noqa: N802
        self._sse_active = False
        path = urlparse(self.path).path
        if not self._authorized():
            return
        try:
            if path.startswith("/prompts/"):
                preset_id = unquote(path[len("/prompts/") :]).strip("/")
                if not preset_id:
                    self._error(404, "未找到该接口")
                    return
                self._send_json(200, self._delete_prompt(preset_id))
                return
            self._error(404, "未找到该接口")
        except Exception as exc:
            self._handle_post_exception(exc)

    def do_POST(self) -> None:  # noqa: N802
        self._sse_active = False
        path = urlparse(self.path).path
        if not self._authorized():
            return
        payload = self._read_json()
        if payload is None:
            return
        try:
            if path == "/check":
                self._handle_check(payload)
            elif path == "/check/stream":
                self._handle_check_stream(payload)
            elif path == "/providers/save":
                self._handle_provider_save(payload)
            elif path == "/providers/delete":
                self._handle_provider_delete(payload)
            elif path == "/providers/active":
                self._handle_provider_active(payload)
            elif path == "/providers/test":
                self._handle_provider_test(payload)
            elif path == "/providers/models":
                self._handle_provider_models(payload)
            elif path == "/dictionaries/save":
                self._handle_dict_save(payload)
            elif path == "/dictionaries/delete":
                self._handle_dict_delete(payload)
            elif path == "/dictionaries/toggle":
                self._handle_dict_toggle(payload)
            elif path == "/dictionaries/import":
                self._handle_dict_import(payload)
            elif path == "/dictionaries/export":
                self._handle_dict_export(payload)
            elif path == "/prompts/save":
                self._handle_prompt_save(payload)
            elif path == "/prompts/delete":
                self._handle_prompt_delete(payload)
            elif path == "/embedding/save":
                self._handle_embedding_save(payload)
            elif path == "/embedding/test":
                self._handle_embedding_test(payload)
            elif path == "/kb/create":
                self._handle_kb_create(payload)
            elif path == "/kb/delete":
                self._handle_kb_delete(payload)
            elif path == "/kb/import":
                self._handle_kb_import(payload)
            elif path == "/kb/query":
                self._handle_kb_query(payload)
            elif path == "/kb/reindex":
                self._handle_kb_reindex(payload)
            elif path == "/docx/extract":
                self._handle_docx_extract(payload)
            elif path == "/system/pick-path":
                self._handle_pick_path(payload)
            elif path == "/review/config":
                self._handle_review_config(payload)
            elif path == "/review/rules/export-template":
                self._handle_review_export_template(payload)
            elif path == "/review/general/stream":
                self._handle_general_stream(payload)
            elif path == "/review/stream":
                self._handle_review_stream(payload)
            elif path == "/review/export-comments":
                self._handle_review_export(payload)
            else:
                self._error(404, "未找到该接口")
        except Exception as exc:
            self._handle_post_exception(exc)

    def _handle_post_exception(self, exc: BaseException) -> None:
        """统一错误出口：SSE 已开始时写 error+done，否则返回 JSON 错误。"""
        if getattr(self, "_sse_active", False):
            if isinstance(exc, (ConfigError, PipelineError, ProviderError, ValueError, FileNotFoundError, TypeError)):
                message = str(exc)
            else:  # pragma: no cover - 兜底
                LOGGER.exception("SSE 请求处理异常")
                message = f"服务内部错误：{exc}"
            self._send_sse("error", {"error": message})
            self._send_sse("done", {"ok": False})
            return
        if isinstance(exc, (ConfigError, PipelineError, ValueError, FileNotFoundError, TypeError)):
            self._error(400, str(exc))
        elif isinstance(exc, ProviderError):
            self._error(502, str(exc))
        else:  # pragma: no cover - 兜底
            LOGGER.exception("请求处理异常")
            self._error(500, f"服务内部错误：{exc}")

    # ---------- check ----------
    def _load_docx_data(self, path_text: str) -> dict[str, Any]:
        path = Path(str(path_text)).expanduser()
        if not path.is_file():
            raise PipelineError(f"找不到 .docx 文件：{path}")
        try:
            from .docx_accepted import extract_accepted_docx
        except ImportError as exc:  # pragma: no cover - 环境缺少可选依赖
            raise PipelineError(
                "缺少处理 .docx 的可选依赖，请先执行 pip install \"zhproof[docx]\" 后重试。"
            ) from exc
        return extract_accepted_docx(str(path))

    def _blocks_from_docx(self, doc_data: dict[str, Any]) -> tuple[list[Block], list[dict[str, Any]]]:
        blocks: list[Block] = []
        tables_payload: list[dict[str, Any]] = []
        for table in doc_data.get("tables") or []:
            if not isinstance(table, dict):
                continue
            rows = table.get("rows") or []
            if rows and not isinstance(rows[0], list):
                rows = [
                    [cell.get("text", "") if isinstance(cell, dict) else str(cell or "") for cell in row]
                    for row in rows
                    if isinstance(row, list)
                ]
            tables_payload.append(
                {
                    "table_index": int(table.get("table_index") or len(tables_payload) + 1),
                    "row_count": int(table.get("row_count") or len(rows)),
                    "column_count": int(
                        table.get("column_count") or (len(rows[0]) if rows else 0)
                    ),
                    "data": rows,
                }
            )
        index = 0
        for paragraph in doc_data.get("paragraphs") or []:
            if not isinstance(paragraph, dict):
                continue
            blocks.append(Block(index=index, text=str(paragraph.get("text") or ""), kind="paragraph"))
            index += 1
        for table in doc_data.get("tables") or []:
            if not isinstance(table, dict):
                continue
            try:
                table_index = int(table.get("table_index") or 0)
            except (TypeError, ValueError):
                table_index = 0
            for cell in table.get("cells") or []:
                if not isinstance(cell, dict):
                    continue
                blocks.append(
                    Block(
                        index=index,
                        text=str(cell.get("text") or ""),
                        kind="table_cell",
                        table_index=table_index,
                        row=int(cell.get("row") or 0),
                        col=int(cell.get("col") or 0),
                    )
                )
                index += 1
        return blocks, tables_payload

    def _parse_tables(self, raw_tables: Any) -> list[dict[str, Any]]:
        tables: list[dict[str, Any]] = []
        if raw_tables is None:
            return tables
        if not isinstance(raw_tables, list):
            raise PipelineError("tables 必须是数组")
        if len(raw_tables) > 50:
            raise PipelineError("表格数量过多（最多 50 个）")
        for raw_table in raw_tables:
            if not isinstance(raw_table, dict):
                raise PipelineError("tables 中每一项必须是对象")
            table_index = raw_table.get("table_index")
            data = raw_table.get("data")
            if not isinstance(table_index, int) or table_index < 1:
                raise PipelineError("table_index 必须是正整数")
            if not isinstance(data, list) or not data:
                raise PipelineError(f"表格 {table_index} 的 data 必须是非空二维数组")
            rows: list[list[str]] = []
            for row in data[:200]:
                if not isinstance(row, list):
                    raise PipelineError(f"表格 {table_index} 的每一行必须是数组")
                rows.append([str(cell or "") for cell in row[:100]])
            tables.append(
                {
                    "table_index": table_index,
                    "row_count": int(raw_table.get("row_count") or len(rows)),
                    "column_count": int(
                        raw_table.get("column_count") or (len(rows[0]) if rows else 0)
                    ),
                    "data": rows,
                }
            )
        return tables

    def _prepare_check_request(self, payload: dict[str, Any]) -> dict[str, Any]:
        """解析 /check 与 /check/stream 的共用请求体（含 docx_path、提示词预设与知识库）。"""
        data, config_warnings = load_config(self.zh_server.config_path)
        raw_blocks = payload.get("blocks")
        docx_path = payload.get("docx_path")
        if (not isinstance(raw_blocks, list) or not raw_blocks) and docx_path:
            blocks, tables = self._blocks_from_docx(self._load_docx_data(str(docx_path)))
            raw_tables = payload.get("tables")
            if raw_tables is None:
                raw_tables = payload.get("table_list")
            if raw_tables is not None:
                tables = self._parse_tables(raw_tables)
        else:
            if not isinstance(raw_blocks, list) or not raw_blocks:
                raise PipelineError("blocks 必须是非空数组")
            if len(raw_blocks) > MAX_BLOCKS:
                raise PipelineError(f"段落数量过多（最多 {MAX_BLOCKS} 段）")
            blocks = []
            seen: set[int] = set()
            total_chars = 0
            for raw in raw_blocks:
                if not isinstance(raw, dict):
                    raise PipelineError("blocks 中每一项必须是对象")
                try:
                    block = Block.from_dict(raw)
                except ValueError as exc:
                    raise PipelineError(str(exc)) from exc
                if block.index in seen:
                    raise PipelineError(f"重复的 block.index：{block.index}")
                seen.add(block.index)
                total_chars += len(block.text)
                blocks.append(block)
            if total_chars > MAX_TOTAL_CHARS:
                raise PipelineError(f"文本过长（最多 {MAX_TOTAL_CHARS} 字符）")
            raw_tables = payload.get("tables")
            if raw_tables is None:
                raw_tables = payload.get("table_list")
            tables = self._parse_tables(raw_tables)

        options = payload.get("options")
        options = dict(options) if isinstance(options, dict) else {}

        # 提示词预设：以预设为底，显式传入的 options 字段覆盖之。
        prompt_data = load_prompts(self.zh_server.prompts_path)
        preset_id = payload.get("prompt_preset_id") or options.get("prompt_preset_id")
        preset = get_prompt_preset(prompt_data, str(preset_id) if preset_id else None)
        if options.get("prompt_mode") in (None, ""):
            options["prompt_mode"] = str(preset.get("mode") or "options")
        if options.get("custom_prompt") is None:
            options["custom_prompt"] = str(preset.get("custom_prompt") or "")
        preset_check_options = preset.get("check_options")
        if isinstance(preset_check_options, dict):
            merged_check_options = dict(preset_check_options)
            if isinstance(options.get("check_options"), dict):
                merged_check_options.update(options["check_options"])
            options["check_options"] = merged_check_options

        # 知识库：顶层 kb_ids 或 options.kb_ids。
        raw_kb_ids = payload.get("kb_ids")
        if raw_kb_ids is None:
            raw_kb_ids = options.get("kb_ids")
        kb_ids: list[str] = []
        if isinstance(raw_kb_ids, list):
            kb_ids = [str(kid) for kid in raw_kb_ids if str(kid).strip()]
        options["kb_ids"] = kb_ids

        embed_client = None
        if kb_ids:
            emb_cfg = get_embedding_config(data)
            if str(emb_cfg.get("base_url") or "").strip() and str(emb_cfg.get("model") or "").strip():
                embed_client = OpenAIEmbeddingClient(emb_cfg)
                options.setdefault("embedding_model", str(emb_cfg.get("model") or ""))

        provider_config = self._provider_from_payload(payload)
        provider = build_provider(provider_config)

        return {
            "blocks": blocks,
            "tables": tables,
            "provider": provider,
            "requirements": str(options.get("requirements") or payload.get("requirements") or ""),
            "glossary": payload.get("glossary"),
            "options": options,
            "embed_client": embed_client,
            "config_warnings": config_warnings,
        }

    def _merge_warnings(self, config_warnings: list[str], result_warnings: Any) -> list[str]:
        merged = list(config_warnings or [])
        if isinstance(result_warnings, list):
            merged.extend(str(item) for item in result_warnings)
        return list(dict.fromkeys(merged))

    def _handle_check(self, payload: dict[str, Any]) -> None:
        prepared = self._prepare_check_request(payload)
        result = self.zh_server.pipeline.check(
            prepared["blocks"],
            prepared["provider"],
            requirements=prepared["requirements"],
            glossary=prepared["glossary"],
            tables=prepared["tables"],
            options=prepared["options"],
            rag_store=self.zh_server.rag_store,
            embed_client=prepared["embed_client"],
        )
        result["ok"] = True
        result["warnings"] = self._merge_warnings(prepared["config_warnings"], result.get("warnings"))
        self._send_json(200, result)

    def _handle_check_stream(self, payload: dict[str, Any]) -> None:
        prepared = self._prepare_check_request(payload)
        disconnected = {"flag": False}

        def on_event(event: str, data: dict[str, Any]) -> None:
            if disconnected["flag"]:
                return
            if not self._send_sse(event, data):
                disconnected["flag"] = True

        self._sse_active = True
        self._start_sse()
        try:
            result = self.zh_server.pipeline.check(
                prepared["blocks"],
                prepared["provider"],
                requirements=prepared["requirements"],
                glossary=prepared["glossary"],
                tables=prepared["tables"],
                options=prepared["options"],
                rag_store=self.zh_server.rag_store,
                embed_client=prepared["embed_client"],
                on_event=on_event,
            )
        except (ConfigError, PipelineError, ProviderError, ValueError) as exc:
            self._send_sse("error", {"error": str(exc)})
            self._send_sse("done", {"ok": False})
            return
        except Exception as exc:  # pragma: no cover - 兜底
            LOGGER.exception("流式校对处理异常")
            self._send_sse("error", {"error": f"服务内部错误：{exc}"})
            self._send_sse("done", {"ok": False})
            return
        result["ok"] = True
        result["warnings"] = self._merge_warnings(prepared["config_warnings"], result.get("warnings"))
        for key in ("reasoning", "rag_refs", "evaluator_stats"):
            result.setdefault(key, "" if key == "reasoning" else ([] if key == "rag_refs" else {}))
        self._send_sse("result", result)
        self._send_sse("done", {"ok": True})

    # ---------- providers ----------
    def _provider_from_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        data, _ = load_config(self.zh_server.config_path)
        if isinstance(payload.get("provider"), dict):
            provider = payload["provider"]
            if not provider.get("id"):
                provider["id"] = "custom-" + str(int(time.time()))
            provider = dict(provider)
            data = upsert_provider(data, provider)
            return get_provider(data, provider["id"])
        provider_id = payload.get("provider_id")
        return get_provider(data, str(provider_id) if provider_id else None)

    def _handle_provider_save(self, payload: dict[str, Any]) -> None:
        data, _ = load_config(self.zh_server.config_path)
        provider = payload.get("provider")
        if not isinstance(provider, dict):
            raise ConfigError("provider 必须是 JSON 对象")
        data = upsert_provider(data, provider, set_active=bool(payload.get("set_active", True)))
        saved_path = save_config(data, self.zh_server.config_path)
        warnings: list[str] = []
        data, validation_warnings = load_config(self.zh_server.config_path)
        warnings.extend(validation_warnings)
        result_warnings = list(dict.fromkeys(warnings))
        providers = data.get("providers", [])
        self._send_json(
            200,
            {
                "ok": True,
                "path": str(saved_path),
                "active_provider": data.get("active_provider"),
                "providers": providers,
                "presets": list_provider_presets(),
                "env_status": collect_env_status(providers),
                "warnings": result_warnings,
            },
        )

    def _handle_provider_delete(self, payload: dict[str, Any]) -> None:
        provider_id = str(payload.get("provider_id") or "").strip()
        data, _ = load_config(self.zh_server.config_path)
        data = delete_provider(data, provider_id)
        save_config(data, self.zh_server.config_path)
        data, warnings = load_config(self.zh_server.config_path)
        providers = data.get("providers", [])
        self._send_json(
            200,
            {
                "ok": True,
                "active_provider": data.get("active_provider"),
                "providers": providers,
                "presets": list_provider_presets(),
                "env_status": collect_env_status(providers),
                "warnings": warnings,
            },
        )

    def _handle_provider_models(self, payload: dict[str, Any]) -> None:
        started = time.monotonic()
        provider_id = ""
        try:
            provider_cfg = self._provider_from_payload(payload)
            provider_id = str(provider_cfg.get("id") or "")
            provider = build_provider(provider_cfg)
            result = provider.list_models()
        except (ProviderError, ConfigError) as exc:
            self._send_json(
                200,
                {
                    "ok": False,
                    "provider": provider_id,
                    "error": str(exc),
                    "error_code": getattr(exc, "code", "") or "config_error",
                    "status_code": getattr(exc, "status_code", None),
                    "latency_ms": int((time.monotonic() - started) * 1000),
                },
            )
            return
        models = result.get("models") or []
        self._send_json(
            200,
            {
                "ok": True,
                "provider": provider.id,
                "endpoint": result.get("endpoint", ""),
                "models": models,
                "count": len(models),
                "latency_ms": int((time.monotonic() - started) * 1000),
            },
        )

    def _handle_provider_active(self, payload: dict[str, Any]) -> None:
        data, _ = load_config(self.zh_server.config_path)
        provider_id = str(payload.get("provider_id") or "")
        if not provider_id:
            raise ConfigError("provider_id 不能为空")
        get_provider(data, provider_id)
        data["active_provider"] = provider_id
        save_config(data, self.zh_server.config_path)
        self._send_json(200, {"ok": True, "active_provider": provider_id})

    def _handle_provider_test(self, payload: dict[str, Any]) -> None:
        provider = build_provider(self._provider_from_payload(payload))
        started = time.monotonic()
        try:
            message = provider.test()
        except ProviderError as exc:
            self._send_json(
                200,
                {"ok": False, "error": str(exc), "provider": provider.id, "latency_ms": 0},
            )
            return
        self._send_json(
            200,
            {
                "ok": True,
                "provider": provider.id,
                "message": message,
                "latency_ms": int((time.monotonic() - started) * 1000),
            },
        )

    # ---------- prompts ----------
    def _prompt_response(self) -> dict[str, Any]:
        data = load_prompts(self.zh_server.prompts_path)
        return {
            "ok": True,
            "active_preset": data["active_id"],
            "active_id": data["active_id"],
            "presets": data["presets"],
        }

    def _handle_prompt_save(self, payload: dict[str, Any]) -> None:
        preset = payload.get("preset")
        if not isinstance(preset, dict):
            raise ConfigError("preset 必须是 JSON 对象")
        save_prompt_preset(
            preset,
            self.zh_server.prompts_path,
            set_active=bool(payload.get("set_active", False)),
        )
        self._send_json(200, self._prompt_response())

    def _delete_prompt(self, preset_id: str) -> dict[str, Any]:
        delete_prompt_preset(preset_id, self.zh_server.prompts_path)
        return self._prompt_response()

    def _handle_prompt_delete(self, payload: dict[str, Any]) -> None:
        preset_id = str(payload.get("preset_id") or payload.get("id") or "").strip()
        if not preset_id:
            raise ConfigError("preset_id 不能为空")
        self._send_json(200, self._delete_prompt(preset_id))

    # ---------- embedding ----------
    def _embedding_response(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "embedding": data.get("embedding") or {},
            "resolved": get_embedding_config(data),
        }

    def _handle_embedding_save(self, payload: dict[str, Any]) -> None:
        embedding = payload.get("embedding")
        if not isinstance(embedding, dict):
            raise ConfigError("embedding 必须是 JSON 对象")
        data, _ = load_config(self.zh_server.config_path)
        data = update_embedding_config(data, embedding)
        save_config(data, self.zh_server.config_path)
        data, _warnings = load_config(self.zh_server.config_path)
        self._send_json(200, self._embedding_response(data))

    def _handle_embedding_test(self, payload: dict[str, Any]) -> None:
        data, _warnings = load_config(self.zh_server.config_path)
        cfg = dict(get_embedding_config(data))
        override = payload.get("embedding")
        if override is not None:
            if not isinstance(override, dict):
                raise ConfigError("embedding 必须是 JSON 对象")
            cfg.update(override)
        client = OpenAIEmbeddingClient(cfg)
        try:
            result = client.test()
        except ProviderError as exc:
            self._send_json(200, {"ok": False, "error": str(exc)})
            return
        result = dict(result or {})
        result["ok"] = True
        self._send_json(200, result)

    # ---------- knowledge base ----------
    def _embedding_client_for_import(self, data: dict[str, Any]) -> tuple[Any, str]:
        """返回 (embed_client | None, warning)。未配置时退化为纯词法。"""
        emb_cfg = get_embedding_config(data)
        if str(emb_cfg.get("base_url") or "").strip() and str(emb_cfg.get("model") or "").strip():
            return OpenAIEmbeddingClient(emb_cfg), ""
        return None, "未配置 Embedding 服务，已退化为纯词法入库/检索（仅关键词匹配）。"

    def _handle_kb_create(self, payload: dict[str, Any]) -> None:
        name = payload.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("name 不能为空")
        description = payload.get("description") or ""
        kb = self.zh_server.rag_store.create_kb(name, str(description))
        self._send_json(200, {"ok": True, "kb": kb})

    def _handle_kb_delete(self, payload: dict[str, Any]) -> None:
        kb_id = str(payload.get("kb_id") or "").strip()
        if not kb_id:
            raise ConfigError("kb_id 不能为空")
        deleted = self.zh_server.rag_store.delete_kb(kb_id)
        self._send_json(200, {"ok": True, "deleted": bool(deleted)})

    def _handle_kb_import(self, payload: dict[str, Any]) -> None:
        kb_id = str(payload.get("kb_id") or "").strip()
        if not kb_id:
            raise ConfigError("kb_id 不能为空")
        paths = payload.get("paths")
        if paths is None:
            paths = []
        if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
            raise PipelineError("paths 必须是字符串数组")
        text = payload.get("text")
        if text is not None and not isinstance(text, str):
            raise PipelineError("text 必须是字符串")
        if not paths and not (text or "").strip():
            raise PipelineError("paths 或 text 至少提供一个")

        data, _warnings = load_config(self.zh_server.config_path)
        client, warning = self._embedding_client_for_import(data)
        embed_fn = client.embed_texts if client is not None else None
        embedding_model = str(get_embedding_config(data).get("model") or "") if client is not None else ""

        imported: list[dict[str, Any]] = []
        warnings: list[str] = []
        if warning:
            warnings.append(warning)
        for path_text in paths:
            file_path = Path(path_text).expanduser()
            if not file_path.is_file():
                raise PipelineError(f"找不到文件：{file_path}")
            result = self.zh_server.rag_store.ingest_file(
                kb_id,
                file_path,
                embed_fn=embed_fn,
                embedding_model=embedding_model,
            )
            imported.append(result)
            warnings.extend(str(item) for item in (result.get("warnings") or []))
        if text and text.strip():
            source_name = str(payload.get("source_name") or "粘贴文本")
            result = self.zh_server.rag_store.ingest_text(
                kb_id,
                source_name=source_name,
                text=text,
                embed_fn=embed_fn,
                embedding_model=embedding_model,
            )
            imported.append(result)
            warnings.extend(str(item) for item in (result.get("warnings") or []))
        self._send_json(200, {"ok": True, "imported": imported, "warnings": warnings})

    def _handle_kb_query(self, payload: dict[str, Any]) -> None:
        raw_kb_ids = payload.get("kb_ids")
        if not isinstance(raw_kb_ids, list) or not raw_kb_ids:
            raise PipelineError("kb_ids 必须是非空数组")
        kb_ids = [str(kid) for kid in raw_kb_ids if str(kid).strip()]
        query_text = str(payload.get("query") or "").strip()
        if not query_text:
            raise PipelineError("query 不能为空")
        try:
            top_k = int(payload.get("top_k") or 6)
        except (TypeError, ValueError) as exc:
            raise PipelineError("top_k 必须是正整数") from exc
        if top_k < 1:
            raise PipelineError("top_k 必须是正整数")
        data, _warnings = load_config(self.zh_server.config_path)
        client, _warning = self._embedding_client_for_import(data)
        embed_fn = client.embed_texts if client is not None else None
        embedding_model = str(get_embedding_config(data).get("model") or "") if client is not None else ""
        results = self.zh_server.rag_store.query(
            kb_ids,
            query_text,
            top_k=top_k,
            embed_fn=embed_fn,
            embedding_model=embedding_model,
        )
        self._send_json(200, {"ok": True, "results": results})

    def _handle_kb_reindex(self, payload: dict[str, Any]) -> None:
        kb_id = str(payload.get("kb_id") or "").strip()
        if not kb_id:
            raise ConfigError("kb_id 不能为空")
        data, _warnings = load_config(self.zh_server.config_path)
        client, warning = self._embedding_client_for_import(data)
        if client is None:
            raise PipelineError(warning or "未配置 Embedding 服务，无法重建向量索引。")
        result = self.zh_server.rag_store.reindex_kb(
            kb_id,
            embed_fn=client.embed_texts,
            embedding_model=str(get_embedding_config(data).get("model") or ""),
        )
        self._send_json(200, {"ok": True, "result": result})

    # ---------- docx extract ----------
    def _handle_docx_extract(self, payload: dict[str, Any]) -> None:
        path_text = payload.get("path") or payload.get("docx_path")
        if not isinstance(path_text, str) or not path_text.strip():
            raise ConfigError("path 不能为空")
        data = self._load_docx_data(path_text)
        self._send_json(
            200,
            {
                "ok": True,
                "path": str(Path(path_text).expanduser()),
                "revisions": data.get("revisions") or {},
                "block_count": len(data.get("blocks") or []),
                "paragraph_count": len(data.get("paragraphs") or []),
                "table_count": len(data.get("tables") or []),
                "footnote_count": len(data.get("footnotes") or []),
                "existing_comment_count": len(data.get("existing_comments") or []),
                "blocks": data.get("blocks") or [],
                "tables": data.get("tables") or [],
            },
        )

    # ---------- review export ----------
    def _handle_review_export(self, payload: dict[str, Any]) -> None:
        docx_path = payload.get("docx_path")
        if not isinstance(docx_path, str) or not docx_path.strip():
            raise ConfigError("docx_path 不能为空")
        if not Path(docx_path).expanduser().is_file():
            raise PipelineError(f"找不到 .docx 文件：{docx_path}")
        comments = payload.get("comments")
        if not isinstance(comments, list):
            raise ConfigError("comments 必须是数组")
        output_path = payload.get("output_path")
        if output_path is not None and not isinstance(output_path, str):
            raise ConfigError("output_path 必须是字符串")
        try:
            from .docx_comments import add_comments_to_docx
        except ImportError as exc:  # pragma: no cover - 环境缺少可选依赖
            raise PipelineError(
                "缺少处理 .docx 批注的可选依赖，请先执行 pip install \"zhproof[docx]\" 后重试。"
            ) from exc
        result = add_comments_to_docx(
            docx_path,
            comments,
            output_path=output_path or None,
            force_overwrite=bool(payload.get("force_overwrite", False)),
        )
        payload_out = dict(result or {})
        payload_out["ok"] = True
        self._send_json(200, payload_out)

    # ---------- dictionaries (5 categories) ----------
    def _dictionaries_snapshot(
        self,
        *,
        kind_filter: str = "",
        query: str = "",
        extra_warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        entries, warnings = load_user_entries(self.zh_server.user_dict_path)
        all_warnings = list(warnings) + list(extra_warnings or [])
        counts: dict[str, int] = {k: 0 for k in DICT_KINDS}
        for entry in entries:
            if entry.kind in counts:
                counts[entry.kind] += 1
        counts["total"] = len(entries)

        filtered = entries
        norm_kind = ""
        if kind_filter and kind_filter.lower() != "all":
            try:
                norm_kind = normalize_kind(kind_filter)
            except ValueError as exc:
                raise PipelineError(str(exc)) from exc
            filtered = [entry for entry in filtered if entry.kind == norm_kind]
        if query:
            needle = query.lower()
            filtered = [
                entry
                for entry in filtered
                if needle in entry.text.lower()
                or needle in entry.replacement.lower()
                or needle in entry.title.lower()
                or needle in entry.note.lower()
            ]
        user_file = str(self.zh_server.user_dict_path or DEFAULT_USER_DICT)
        return {
            "ok": True,
            "kinds": [dict(item) for item in KIND_META],
            "counts": counts,
            "entries": [entry_api_dict(entry) for entry in filtered],
            "user_file": user_file,
            "warnings": all_warnings,
        }

    @staticmethod
    def _entry_from_dict_payload(raw: dict[str, Any]) -> Entry:
        text = str(raw.get("text") or "").strip()
        if not text:
            raise PipelineError("词条内容不能为空")
        raw_kind = raw.get("type") if raw.get("type") not in (None, "") else raw.get("kind")
        try:
            kind = normalize_kind(str(raw_kind or "whitelist"))
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        try:
            match = normalize_match(str(raw.get("match") or "substring"))
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        if match == "regex":
            import re as _re
            try:
                _re.compile(text)
            except _re.error as exc:
                raise PipelineError(f"正则表达式无效：{exc}") from exc
        replacement = str(raw.get("replacement") or "").strip()
        title = str(raw.get("title") or "").strip()
        note = str(raw.get("note") or "").strip()
        severity = str(raw.get("severity") or "").strip()
        if kind == "wrong" and not replacement:
            raise PipelineError("错词必须填写对应的正词（replacement）")
        if kind == "person_title" and not title:
            raise PipelineError("姓名职务必须填写规范职务（title）")
        enabled = bool(raw.get("enabled", True))
        rules = normalize_rules(raw.get("rules"))
        return Entry(
            text=text,
            kind=kind,
            match=match,
            rules=rules,
            note=note,
            enabled=enabled,
            replacement=replacement,
            title=title,
            severity=severity,
        )

    def _handle_dict_save(self, payload: dict[str, Any]) -> None:
        raw_list = payload.get("entries")
        if isinstance(raw_list, list):
            if not raw_list:
                raise PipelineError("entries 不能为空")
            incoming = [self._entry_from_dict_payload(item) for item in raw_list if isinstance(item, dict)]
            if not incoming:
                raise PipelineError("未解析到有效词条")
        else:
            incoming = [self._entry_from_dict_payload(payload)]
            old_text = str(payload.get("old_text") or "").strip()
            old_kind = str(payload.get("old_kind") or payload.get("old_type") or "").strip()
            old_match = str(payload.get("old_match") or "").strip()
            new_entry = incoming[0]
            if old_text and (
                old_text != new_entry.text
                or (old_kind and old_kind != new_entry.kind)
                or (old_match and old_match != new_entry.match)
            ):
                delete_user_entries(
                    [{"text": old_text, "kind": old_kind or new_entry.kind, "match": old_match or None}],
                    self.zh_server.user_dict_path,
                )
        _merged, added, updated = upsert_user_entries(incoming, self.zh_server.user_dict_path)
        snap = self._dictionaries_snapshot()
        snap["added"] = added
        snap["updated"] = updated
        self._send_json(200, snap)

    def _handle_dict_delete(self, payload: dict[str, Any]) -> None:
        items = payload.get("items")
        if isinstance(items, list):
            targets = items
        elif payload.get("text"):
            targets = [payload]
        else:
            raise PipelineError("请提供要删除的词条（items 或 text）")
        _kept, deleted = delete_user_entries(targets, self.zh_server.user_dict_path)
        snap = self._dictionaries_snapshot()
        snap["deleted"] = deleted
        self._send_json(200, snap)

    def _handle_dict_toggle(self, payload: dict[str, Any]) -> None:
        text = str(payload.get("text") or "").strip()
        if not text:
            raise PipelineError("text 不能为空")
        raw_kind = payload.get("type") if payload.get("type") not in (None, "") else payload.get("kind")
        try:
            kind = normalize_kind(str(raw_kind or "whitelist"))
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        match = str(payload.get("match") or "").strip() or None
        enabled = bool(payload.get("enabled", True))
        _entries, updated = toggle_user_entry(
            text,
            kind,
            enabled,
            match=match,
            user_file=self.zh_server.user_dict_path,
        )
        snap = self._dictionaries_snapshot()
        snap["updated"] = updated
        self._send_json(200, snap)

    def _handle_dict_import(self, payload: dict[str, Any]) -> None:
        raw_kind = str(payload.get("kind") or payload.get("type") or "whitelist").strip()
        try:
            default_kind = normalize_kind(raw_kind)
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        raw_text = payload.get("text")
        raw_path = str(payload.get("path") or "").strip()

        warnings: list[str] = []
        entries: list[Entry] = []
        if isinstance(raw_text, str) and raw_text.strip():
            stripped = raw_text.strip()
            try:
                if stripped.startswith("{") or stripped.startswith("["):
                    entries, warnings = _parse_entries_json(stripped, source="粘贴词库", default_kind=default_kind)
                else:
                    entries, warnings = _parse_entries_txt(stripped, default_kind=default_kind, source="粘贴词库")
            except DictionaryError as exc:
                raise PipelineError(str(exc)) from exc
        else:
            if not raw_path:
                picked = pick_path(
                    "file",
                    title="选择要导入的词库文件",
                    filters=[
                        ("词库文件 (*.txt;*.csv;*.tsv;*.json)", "*.txt;*.csv;*.tsv;*.json"),
                        ("文本文件 (*.txt)", "*.txt"),
                        ("CSV 表格 (*.csv)", "*.csv"),
                        ("JSON (*.json)", "*.json"),
                        ("所有文件 (*.*)", "*.*"),
                    ],
                )
                if picked.get("canceled") or not picked.get("path"):
                    self._send_json(200, {"ok": True, "canceled": True, "added": 0, "updated": 0})
                    return
                raw_path = str(picked["path"]).strip()
            file_path = Path(raw_path).expanduser()
            if not file_path.is_file():
                raise PipelineError(f"找不到词库文件：{file_path}")
            try:
                entries, warnings = load_entries_file(file_path, default_kind=default_kind)
            except DictionaryError as exc:
                raise PipelineError(str(exc)) from exc

        if not entries:
            raise PipelineError("未从导入内容中解析到有效词条" + (f"（{'；'.join(warnings[:3])}）" if warnings else ""))
        _merged, added, updated = upsert_user_entries(entries, self.zh_server.user_dict_path)
        snap = self._dictionaries_snapshot(extra_warnings=warnings)
        snap["canceled"] = False
        snap["added"] = added
        snap["updated"] = updated
        self._send_json(200, snap)

    def _handle_dict_export(self, payload: dict[str, Any]) -> None:
        raw_kind = str(payload.get("kind") or "all").strip()
        fmt = str(payload.get("format") or "csv").strip().lower()
        if fmt not in {"csv", "json", "txt"}:
            raise PipelineError(f"不支持的导出格式：{fmt}（可选：csv / txt / json）")
        entries, _warnings = load_user_entries(self.zh_server.user_dict_path)
        if raw_kind and raw_kind.lower() != "all":
            try:
                norm_kind = normalize_kind(raw_kind)
            except ValueError as exc:
                raise PipelineError(str(exc)) from exc
            filtered = [entry for entry in entries if entry.kind == norm_kind]
            default_name = f"zhproof-dict-{norm_kind}.{fmt}"
        else:
            filtered = entries
            default_name = f"zhproof-dict-all.{fmt}"

        output_path = str(payload.get("output_path") or "").strip()
        if not output_path:
            picked = pick_path(
                "save",
                title="导出词库",
                default_name=default_name,
                default_ext=fmt,
                filters=[
                    ("CSV 表格 (*.csv)", "*.csv"),
                    ("文本文件 (*.txt)", "*.txt"),
                    ("JSON (*.json)", "*.json"),
                ],
            )
            if picked.get("canceled") or not picked.get("path"):
                self._send_json(200, {"ok": True, "canceled": True, "path": "", "count": 0})
                return
            output_path = str(picked["path"]).strip()
        target = Path(output_path).expanduser()
        if target.suffix.lower() not in {".csv", ".json", ".txt"}:
            target = target.with_suffix(f".{fmt}")
        export_fmt = target.suffix.lower().lstrip(".")
        try:
            write_entries_file(target, filtered, fmt=export_fmt)
        except DictionaryError as exc:
            raise PipelineError(str(exc)) from exc
        self._send_json(200, {"ok": True, "canceled": False, "path": str(target), "count": len(filtered)})

    # ---------- system path picker & review rules ----------
    @staticmethod
    def _normalize_picker_filters(raw_filters: Any) -> list[tuple[str, str]] | None:
        if raw_filters is None:
            return None
        if not isinstance(raw_filters, list):
            raise PipelineError("filters 必须是数组")
        pairs: list[tuple[str, str]] = []
        for entry in raw_filters:
            if isinstance(entry, dict):
                label = str(entry.get("label") or entry.get("name") or "").strip()
                pattern = str(entry.get("pattern") or entry.get("ext") or "").strip()
            elif isinstance(entry, (list, tuple)) and len(entry) == 2:
                label = str(entry[0] or "").strip()
                pattern = str(entry[1] or "").strip()
            else:
                continue
            if label and pattern:
                pairs.append((label, pattern))
        return pairs or None

    def _handle_pick_path(self, payload: dict[str, Any]) -> None:
        mode = str(payload.get("mode") or "file").strip().lower()
        if mode not in {"file", "files", "folder", "save"}:
            raise PipelineError(f"不支持的选择模式：{mode}（可选：file / files / folder / save）")
        title = str(payload.get("title") or "").strip()
        initial_dir = str(payload.get("initial_dir") or "").strip()
        default_name = str(payload.get("default_name") or "").strip()
        default_ext = str(payload.get("default_ext") or "").strip()
        filters = self._normalize_picker_filters(payload.get("filters"))
        result = pick_path(
            mode,
            title=title,
            initial_dir=initial_dir,
            filters=filters,
            default_name=default_name,
            default_ext=default_ext,
        )
        self._send_json(200, result)

    def _review_response(self, data: dict[str, Any]) -> dict[str, Any]:
        review = get_review_config(data)
        custom = load_custom_review_rules(str(review.get("custom_rules_path") or ""))
        return {
            "ok": True,
            "review": review,
            "custom_rules": {
                "source": custom.get("source", "builtin"),
                "found": bool(custom.get("found")),
                "path": custom.get("path", ""),
                "files": list(custom.get("files") or []),
                "warnings": list(custom.get("warnings") or []),
            },
        }

    def _handle_review_config(self, payload: dict[str, Any]) -> None:
        updates: dict[str, Any] = {}
        if "custom_rules_path" in payload:
            value = payload.get("custom_rules_path", "")
            if not isinstance(value, str):
                raise ConfigError("custom_rules_path 必须是字符串")
            updates["custom_rules_path"] = value.strip()
        data, _ = load_config(self.zh_server.config_path)
        if updates:
            data = update_review_config(data, updates)
            save_config(data, self.zh_server.config_path)
            data, _warnings = load_config(self.zh_server.config_path)
        self._send_json(200, self._review_response(data))

    def _handle_review_export_template(self, payload: dict[str, Any]) -> None:
        output_path = payload.get("output_path", "")
        if output_path is not None and not isinstance(output_path, str):
            raise PipelineError("output_path 必须是字符串")
        target_text = str(output_path or "").strip()
        if not target_text:
            picked = pick_path(
                "save",
                title="导出通用审校规则模板",
                default_name=TEMPLATE_FILENAME,
                default_ext="md",
                filters=[
                    ("Markdown 规则文件 (*.md)", "*.md"),
                    ("文本文件 (*.txt)", "*.txt"),
                ],
            )
            if picked.get("canceled") or not picked.get("path"):
                self._send_json(200, {"ok": True, "canceled": True, "path": ""})
                return
            target_text = str(picked["path"]).strip()
        target = Path(target_text).expanduser()
        if target.suffix.lower() not in {".md", ".markdown", ".txt"}:
            target = target.with_suffix(".md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(load_review_rules_template(), encoding="utf-8")
        self._send_json(200, {"ok": True, "canceled": False, "path": str(target)})

    # ---------- general review ----------
    def _handle_review_stream(self, payload: dict[str, Any]) -> None:
        raw_mode = payload.get("mode") if "mode" in payload else payload.get("review_mode")
        try:
            mode = normalize_review_mode(raw_mode, allow_empty=True)
        except ValueError as exc:
            raise PipelineError(
                f"不支持的审校模式：{raw_mode}；当前仅支持 general（通用科学性审校）。"
            ) from exc
        if mode in ("", "general"):
            self._handle_general_stream(payload)
            return
        raise PipelineError(
            f"不支持的审校模式：{raw_mode}；当前仅支持 general（通用科学性审校）。"
        )

    @staticmethod
    def _create_general_agent(doc_type: str, custom_rules_path: str = "") -> Any:
        """创建通用审稿 Agent；兼容测试中简化构造器签名。"""
        kwargs: dict[str, Any] = {}
        try:
            parameters = inspect.signature(GeneralScientificReviewAgent).parameters.values()
            has_var_kw = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters)
            names = {param.name for param in parameters}
        except (TypeError, ValueError):  # pragma: no cover - 非常规可调用对象兜底
            has_var_kw = False
            names = set()
        if has_var_kw or "doc_type" in names:
            kwargs["doc_type"] = doc_type
        if has_var_kw or "custom_rules_path" in names:
            kwargs["custom_rules_path"] = custom_rules_path
        return GeneralScientificReviewAgent(**kwargs)

    def _handle_general_stream(self, payload: dict[str, Any]) -> None:
        data, config_warnings = load_config(self.zh_server.config_path)
        provider = build_provider(self._provider_from_payload(payload))
        override_rules = payload.get("custom_rules_path")
        if override_rules is not None and not isinstance(override_rules, str):
            raise PipelineError("custom_rules_path 必须是字符串")
        custom_rules_path = (
            override_rules.strip()
            if isinstance(override_rules, str) and override_rules.strip()
            else str(get_review_config(data).get("custom_rules_path") or "")
        )

        docx_path = payload.get("docx_path")
        if docx_path is not None and not isinstance(docx_path, str):
            raise PipelineError("docx_path 必须是字符串")
        blocks = payload.get("blocks")
        if blocks is not None and not isinstance(blocks, list):
            raise PipelineError("blocks 必须是数组")
        tables = payload.get("table_list")
        if tables is None:
            tables = payload.get("tables")
        if tables is not None and not isinstance(tables, list):
            raise PipelineError("tables 必须是数组")
        if isinstance(docx_path, str) and not docx_path.strip():
            docx_path = None
        if not docx_path and not blocks:
            raise PipelineError("必须提供 docx_path 或非空的 blocks")

        raw_options = payload.get("options")
        if raw_options is not None and not isinstance(raw_options, dict):
            raise PipelineError("options 必须是对象")
        options = raw_options if isinstance(raw_options, dict) else {}
        overrides = {
            key: options[key]
            for key in THINKING_OPTION_KEYS
            if options.get(key) not in (None, "")
        }
        doc_type = normalize_doc_type(payload.get("doc_type") or options.get("doc_type") or "")

        disconnected = {"flag": False}

        def on_event(event: str, event_payload: dict[str, Any]) -> None:
            if disconnected["flag"]:
                return
            name = "thinking" if event == "reasoning" else event
            if not self._send_sse(name, event_payload):
                disconnected["flag"] = True

        self._sse_active = True
        self._start_sse()
        try:
            agent = self._create_general_agent(doc_type, custom_rules_path=custom_rules_path)
            result = agent.review(
                provider,
                docx_path=docx_path,
                blocks=blocks,
                tables=tables,
                doc_type=doc_type,
                overrides=overrides or None,
                on_event=on_event,
            )
        except (ConfigError, PipelineError, ProviderError, ValueError, FileNotFoundError) as exc:
            self._send_sse("error", {"error": str(exc)})
            self._send_sse("done", {"ok": False})
            return
        except Exception as exc:  # pragma: no cover - 兜底
            LOGGER.exception("通用审稿流式处理异常")
            self._send_sse("error", {"error": f"服务内部错误：{exc}"})
            self._send_sse("done", {"ok": False})
            return
        result = dict(result or {})
        result["ok"] = True
        result["warnings"] = self._merge_warnings(config_warnings, result.get("warnings"))
        self._send_sse("result", result)
        self._send_sse("done", {"ok": True})


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    config_path: str | Path | None = None,
    token: str = "",
    prompts_path: str | Path | None = None,
    rag_db_path: str | Path | None = None,
    user_dict_path: str | Path | None = None,
) -> ZhProofHTTPServer:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        LOGGER.warning("当前服务建议只绑定 127.0.0.1，而不是 %s", host)
    return ZhProofHTTPServer(
        (host, port),
        config_path=config_path,
        token=token,
        prompts_path=prompts_path,
        rag_db_path=rag_db_path,
        user_dict_path=user_dict_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="zhproof-server",
        description="zhproof 本地校对服务（WPS 加载项后端）",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--config", default=None, help="provider 配置文件（默认 ~/.zhproof/providers.json）")
    parser.add_argument("--token", default="", help="可选的本地 API token")
    parser.add_argument("--prompts", default=None, help="提示词预设文件（默认 ~/.zhproof/prompts.json）")
    parser.add_argument("--rag-db", default=None, help="知识库 SQLite 文件（默认 ~/.zhproof/rag.sqlite3）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    token = args.token
    if not token:
        data, _ = load_config(args.config)
        token = str((data.get("server") or {}).get("token") or "")
    server = create_server(
        args.host,
        args.port,
        config_path=args.config,
        token=token,
        prompts_path=args.prompts,
        rag_db_path=args.rag_db,
    )
    data, warnings = load_config(args.config)
    LOGGER.info("zhproof 本地服务已启动：http://%s:%s", args.host, server.server_address[1])
    LOGGER.info("当前 provider：%s", data.get("active_provider"))
    for warning in warnings:
        LOGGER.warning(warning)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("收到中断，正在退出")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
