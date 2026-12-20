"""本地 RAG 知识库存储。

- SQLite（WAL）保存知识库 / 文档 / 知识块；FTS5 负责 ASCII 词项与精确 token 命中；
- 中文没有分词器，额外在 Python 侧用 CJK bigram/trigram 重叠率做词法评分；
- 向量以 float32 BLOB 存储，查询时用 numpy 做余弦相似度（缺 numpy 时退回纯 Python）。
"""

from __future__ import annotations

import math
import re
import sqlite3
import threading
import time
import uuid
from array import array
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from zhproof.rag.ingest import chunk_text, extract_text_for_rag

DEFAULT_DB_PATH = Path.home() / ".zhproof" / "rag.sqlite3"

HYBRID_VECTOR_WEIGHT = 0.7
HYBRID_LEXICAL_WEIGHT = 0.3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_bases (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    description TEXT DEFAULT '',
    embedding_model TEXT DEFAULT '',
    embedding_dim INTEGER,
    created_at REAL,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    kb_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_path TEXT DEFAULT '',
    char_count INTEGER DEFAULT 0,
    chunk_count INTEGER DEFAULT 0,
    created_at REAL
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kb_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    chunk_index INTEGER,
    heading TEXT DEFAULT '',
    content TEXT NOT NULL,
    embedding BLOB
);

CREATE INDEX IF NOT EXISTS idx_documents_kb ON documents(kb_id);
CREATE INDEX IF NOT EXISTS idx_chunks_kb ON chunks(kb_id);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    content,
    heading,
    kb_id UNINDEXED,
    chunk_id UNINDEXED,
    tokenize='unicode61'
);
"""

_KB_SELECT = """
SELECT
    k.id AS id,
    k.name AS name,
    k.description AS description,
    k.embedding_model AS embedding_model,
    k.embedding_dim AS embedding_dim,
    k.created_at AS created_at,
    k.updated_at AS updated_at,
    (SELECT COUNT(*) FROM documents d WHERE d.kb_id = k.id) AS doc_count,
    (SELECT COUNT(*) FROM chunks c WHERE c.kb_id = k.id) AS chunk_count,
    (SELECT COUNT(*) FROM chunks c WHERE c.kb_id = k.id AND c.embedding IS NOT NULL) AS vector_count
FROM knowledge_bases k
"""


# ---------------------------------------------------------------------------
# 向量打包 / 余弦相似度（numpy 优先，纯 Python 兜底）
# ---------------------------------------------------------------------------


def _pack_vector(values: Iterable[float]) -> tuple[bytes, int]:
    """把一组浮点数打包成 float32 小端 BLOB，返回 ``(blob, dim)``。"""
    raw = list(values)
    dim = len(raw)
    if dim == 0:
        raise ValueError("向量不能为空。")
    try:
        import numpy as np
    except ImportError:
        np = None  # type: ignore[assignment]

    if np is not None:
        try:
            arr = np.asarray(raw, dtype=np.float32)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"向量包含非法数值：{exc}") from exc
        if arr.ndim != 1 or arr.shape[0] != dim:
            raise ValueError("向量必须是一维数值序列。")
        if not bool(np.all(np.isfinite(arr))):
            raise ValueError("向量包含 NaN 或 Inf。")
        return arr.tobytes(), int(dim)

    try:
        arr = array("f", (float(x) for x in raw))
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"向量包含非法数值：{exc}") from exc
    if not all(math.isfinite(float(x)) for x in arr):
        raise ValueError("向量包含 NaN 或 Inf。")
    return arr.tobytes(), int(dim)


def _unpack_vector(blob: bytes) -> list[float]:
    """把 float32 BLOB 还原为 Python float 列表（保留 float32 精度）。"""
    if not blob or len(blob) % 4 != 0:
        return []
    try:
        import numpy as np
    except ImportError:
        arr = array("f")
        arr.frombytes(blob)
        return list(arr)
    return np.frombuffer(blob, dtype=np.float32).tolist()


def _cosine_scores(query_vec: Sequence[float], blobs: Sequence[bytes | None]) -> list[float]:
    """返回 query 与每个 BLOB 的余弦相似度；缺失/维度不符/零向量记 0。"""
    dim = len(query_vec)
    out = [0.0] * len(blobs)
    if dim == 0:
        return out
    try:
        import numpy as np
    except ImportError:
        np = None  # type: ignore[assignment]

    if np is not None:
        q = np.asarray(query_vec, dtype=np.float64)
        q_norm = float(np.linalg.norm(q))
        if q_norm == 0.0 or not math.isfinite(q_norm):
            return out
        valid = [i for i, blob in enumerate(blobs) if blob is not None and len(blob) == dim * 4]
        if not valid:
            return out
        mat = np.empty((len(valid), dim), dtype=np.float32)
        for row, index in enumerate(valid):
            mat[row] = np.frombuffer(blobs[index], dtype=np.float32)  # type: ignore[arg-type]
        mat64 = mat.astype(np.float64)
        norms = np.linalg.norm(mat64, axis=1)
        dots = mat64 @ q
        denom = norms * q_norm
        with np.errstate(divide="ignore", invalid="ignore"):
            sims = np.where(denom > 0.0, dots / denom, 0.0)
        sims = np.nan_to_num(sims, nan=0.0, posinf=0.0, neginf=0.0)
        for row, index in enumerate(valid):
            value = float(sims[row])
            # 负余弦对检索没有正向贡献，按 0 处理，保证融合分数落在 [0, 1]。
            out[index] = value if value > 0.0 else 0.0
        return out

    q = [float(x) for x in query_vec]
    q_norm = math.sqrt(sum(x * x for x in q))
    if q_norm == 0.0 or not math.isfinite(q_norm):
        return out
    for index, blob in enumerate(blobs):
        if blob is None or len(blob) != dim * 4:
            continue
        arr = array("f")
        arr.frombytes(blob)
        v_norm = math.sqrt(sum(x * x for x in arr))
        if v_norm == 0.0:
            continue
        dot = sum(a * b for a, b in zip(q, arr))
        value = dot / (q_norm * v_norm)
        if math.isfinite(value) and value > 0.0:
            out[index] = value
    return out


# ---------------------------------------------------------------------------
# 词法检索：ASCII 词项 + CJK n-gram（配合 FTS5 命中）
# ---------------------------------------------------------------------------

_ASCII_TERM_RE = re.compile(r"[0-9a-z]+")
_WORD_RUN_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _query_features(query: str) -> tuple[list[str], list[str], list[str]]:
    """拆出查询特征：``(ascii_terms, grams, runs)``。

    - ascii_terms：纯 ASCII 字母/数字词项，供 FTS5 与包含判断使用；
    - runs：含有非 ASCII 字符的连续词串（中文、希腊字母 χ、上标 ² 等）；
    - grams：每个 run 的 bigram / trigram（单字 run 用单字本身，两字 run 用整体）。
    """
    lowered = query.lower()
    ascii_terms: list[str] = []
    seen_terms: set[str] = set()
    for match in _ASCII_TERM_RE.finditer(lowered):
        term = match.group(0)
        if term not in seen_terms:
            seen_terms.add(term)
            ascii_terms.append(term)

    runs: list[str] = []
    seen_runs: set[str] = set()
    grams: list[str] = []
    seen_grams: set[str] = set()
    for match in _WORD_RUN_RE.finditer(lowered):
        run = match.group(0)
        if run.isascii():
            continue
        if run not in seen_runs:
            seen_runs.add(run)
            runs.append(run)
        if len(run) == 1:
            candidates = [run]
        elif len(run) == 2:
            candidates = [run]
        else:
            candidates = [run[i : i + 2] for i in range(len(run) - 1)]
            candidates += [run[i : i + 3] for i in range(len(run) - 2)]
        for gram in candidates:
            if gram not in seen_grams:
                seen_grams.add(gram)
                grams.append(gram)
    return ascii_terms, grams, runs


def _build_fts_query(terms: Sequence[str], limit: int = 32) -> str:
    """把词项安全地拼成 FTS5 OR 查询（每个词项加引号作为 phrase）。"""
    parts: list[str] = []
    seen: set[str] = set()
    for term in terms:
        text = term.strip()
        if not text or len(text) > 64 or text in seen:
            continue
        seen.add(text)
        parts.append('"' + text.replace('"', '""') + '"')
        if len(parts) >= limit:
            break
    return " OR ".join(parts)


def _lexical_score(
    features: tuple[list[str], list[str], list[str]],
    lowered_text: str,
    fts_rank: float | None,
    best_rank: float,
) -> float:
    """词法得分（0~1）：n-gram/词项覆盖率占 70%，FTS5 bm25 命中占 30%。"""
    ascii_terms, grams, runs = features
    weighted_hit = 0.0
    total_weight = 0.0

    if ascii_terms:
        matched = sum(1 for term in ascii_terms if term in lowered_text)
        weight = float(len(ascii_terms))
        total_weight += weight
        weighted_hit += weight * (matched / len(ascii_terms))

    if grams:
        matched_grams = sum(1 for gram in grams if gram in lowered_text)
        gram_ratio = matched_grams / len(grams)
        multi_runs = [run for run in runs if len(run) >= 2]
        if multi_runs:
            matched_runs = sum(1 for run in multi_runs if run in lowered_text)
            run_ratio = matched_runs / len(multi_runs)
            coverage = 0.75 * gram_ratio + 0.25 * run_ratio
        else:
            coverage = gram_ratio
        weight = float(len(grams))
        total_weight += weight
        weighted_hit += weight * coverage

    if total_weight <= 0.0:
        return 0.0
    coverage_score = weighted_hit / total_weight

    fts_strength = 0.0
    if fts_rank is not None:
        if best_rank > 0.0:
            fts_strength = 0.5 + 0.5 * max(0.0, min(1.0, fts_rank / best_rank))
        else:
            fts_strength = 0.5

    score = 0.70 * coverage_score + 0.30 * fts_strength
    return max(0.0, min(1.0, score))


def _embedding_text(heading: str, content: str) -> str:
    """送入嵌入函数的文本：带当前小节标题，语义更完整；无标题时就是正文。"""
    heading = (heading or "").strip()
    return f"{heading}\n{content}" if heading else content


def _row_to_kb(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"] or "",
        "embedding_model": row["embedding_model"] or "",
        "embedding_dim": int(row["embedding_dim"]) if row["embedding_dim"] is not None else None,
        "doc_count": int(row["doc_count"] or 0),
        "chunk_count": int(row["chunk_count"] or 0),
        "has_vectors": bool(row["vector_count"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class RAGStore:
    """本地知识库存储。所有公开方法线程安全（RLock 串行化同一连接上的操作）。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            resolved: Path | str = DEFAULT_DB_PATH
        elif str(db_path) == ":memory:":
            resolved = ":memory:"
        else:
            resolved = Path(db_path).expanduser()
        if isinstance(resolved, Path):
            resolved.parent.mkdir(parents=True, exist_ok=True)
        self.db_path: Path | str = resolved
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(resolved), check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA busy_timeout=30000")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # -- 生命周期 ---------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    def __enter__(self) -> "RAGStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # -- 知识库 CRUD ------------------------------------------------------

    def _get_kb(self, kb_id: str) -> dict[str, Any]:
        row = self._conn.execute(_KB_SELECT + " WHERE k.id = ?", (kb_id,)).fetchone()
        if row is None:
            raise ValueError(f"知识库不存在：{kb_id}")
        return _row_to_kb(row)

    def list_kbs(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(_KB_SELECT + " ORDER BY k.created_at ASC, k.rowid ASC").fetchall()
            return [_row_to_kb(row) for row in rows]

    def create_kb(self, name: str, description: str = "", kb_id: str | None = None) -> dict[str, Any]:
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("知识库名称不能为空。")
        new_id = (kb_id or "").strip() or uuid.uuid4().hex
        now = time.time()
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM knowledge_bases WHERE name = ?", (clean_name,)
            ).fetchone()
            if existing is not None:
                raise ValueError(f"已存在同名知识库：{clean_name}")
            if self._conn.execute("SELECT 1 FROM knowledge_bases WHERE id = ?", (new_id,)).fetchone():
                raise ValueError(f"知识库 ID 已存在：{new_id}")
            try:
                with self._conn:
                    self._conn.execute(
                        "INSERT INTO knowledge_bases "
                        "(id, name, description, embedding_model, embedding_dim, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (new_id, clean_name, description or "", "", None, now, now),
                    )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"创建知识库失败（名称或 ID 冲突）：{clean_name}") from exc
            return self._get_kb(new_id)

    def delete_kb(self, kb_id: str) -> bool:
        with self._lock:
            with self._conn:
                self._conn.execute("DELETE FROM chunks_fts WHERE kb_id = ?", (kb_id,))
                self._conn.execute("DELETE FROM chunks WHERE kb_id = ?", (kb_id,))
                self._conn.execute("DELETE FROM documents WHERE kb_id = ?", (kb_id,))
                cursor = self._conn.execute("DELETE FROM knowledge_bases WHERE id = ?", (kb_id,))
            return cursor.rowcount > 0

    # -- 文档 -------------------------------------------------------------

    def list_documents(self, kb_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT d.id AS id, d.kb_id AS kb_id, d.source_name AS source_name, "
                "d.source_path AS source_path, d.char_count AS char_count, "
                "d.chunk_count AS chunk_count, d.created_at AS created_at, "
                "(SELECT COUNT(*) FROM chunks c WHERE c.doc_id = d.id AND c.embedding IS NOT NULL) "
                "AS vector_count "
                "FROM documents d WHERE d.kb_id = ? ORDER BY d.created_at ASC, d.rowid ASC",
                (kb_id,),
            ).fetchall()
            return [
                {
                    "id": row["id"],
                    "doc_id": row["id"],
                    "kb_id": row["kb_id"],
                    "source_name": row["source_name"],
                    "source_path": row["source_path"] or "",
                    "char_count": int(row["char_count"] or 0),
                    "chunk_count": int(row["chunk_count"] or 0),
                    "has_vectors": bool(row["vector_count"]),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]

    def delete_document(self, kb_id: str, doc_id: str) -> bool:
        with self._lock:
            with self._conn:
                found = self._conn.execute(
                    "SELECT 1 FROM documents WHERE id = ? AND kb_id = ?", (doc_id, kb_id)
                ).fetchone()
                if found is None:
                    return False
                self._conn.execute(
                    "DELETE FROM chunks_fts WHERE kb_id = ? AND chunk_id IN "
                    "(SELECT id FROM chunks WHERE kb_id = ? AND doc_id = ?)",
                    (kb_id, kb_id, doc_id),
                )
                self._conn.execute(
                    "DELETE FROM chunks WHERE kb_id = ? AND doc_id = ?", (kb_id, doc_id)
                )
                self._conn.execute(
                    "DELETE FROM documents WHERE id = ? AND kb_id = ?", (doc_id, kb_id)
                )
                self._conn.execute(
                    "UPDATE knowledge_bases SET updated_at = ? WHERE id = ?", (time.time(), kb_id)
                )
            return True

    # -- 入库 -------------------------------------------------------------

    def ingest_text(
        self,
        kb_id: str,
        *,
        source_name: str,
        text: str,
        source_path: str = "",
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        embedding_model: str = "",
        chunk_size: int = 500,
        overlap: int = 80,
    ) -> dict[str, Any]:
        """把一段文本切块写入知识库；向量嵌入失败时自动退化为纯词法存储。"""
        with self._lock:
            kb_row = self._conn.execute(
                "SELECT embedding_model FROM knowledge_bases WHERE id = ?", (kb_id,)
            ).fetchone()
            if kb_row is None:
                raise ValueError(f"知识库不存在：{kb_id}")
            existing_model = (kb_row["embedding_model"] or "").strip()

            text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
            chunks = chunk_text(text, chunk_size=chunk_size, overlap=overlap)

            warnings: list[str] = []
            if not chunks:
                warnings.append("未提取到可入库的正文文本：文档已记录，但未生成知识块。")

            embeddings: list[bytes | None] = [None] * len(chunks)
            dim: int | None = None
            embedded = False
            if chunks and embed_fn is not None:
                try:
                    raw_vectors = embed_fn(
                        [_embedding_text(chunk["heading"], chunk["text"]) for chunk in chunks]
                    )
                    vector_list = list(raw_vectors) if raw_vectors is not None else []
                    if len(vector_list) != len(chunks):
                        raise ValueError(
                            f"嵌入函数返回 {len(vector_list)} 个向量，与 {len(chunks)} 个知识块数量不一致。"
                        )
                    packed = [_pack_vector(vector) for vector in vector_list]
                    dims = {item[1] for item in packed}
                    if len(dims) != 1:
                        raise ValueError("嵌入函数返回的向量维度不一致。")
                    dim = dims.pop()
                    embeddings = [item[0] for item in packed]
                    embedded = True
                except Exception as exc:  # noqa: BLE001 - 嵌入失败不能导致文本丢失
                    warnings.append(f"向量嵌入失败，已仅保存文本（词法检索仍可用）：{exc}")
                    embeddings = [None] * len(chunks)
                    dim = None
                    embedded = False

            model_switch = bool(
                embedded and embedding_model and existing_model and embedding_model.strip() != existing_model
            )

            now = time.time()
            doc_id = uuid.uuid4().hex
            effective_model = embedding_model or existing_model
            with self._conn:
                if model_switch:
                    # 整个知识库只保留一套向量空间：切换模型时清空旧向量，避免混用。
                    self._conn.execute("UPDATE chunks SET embedding = NULL WHERE kb_id = ?", (kb_id,))
                    warnings.append(
                        f"嵌入模型已由「{existing_model}」切换为「{embedding_model}」，"
                        "原有向量已清空，请调用 reindex_kb 为其他文档重建向量。"
                    )
                self._conn.execute(
                    "INSERT INTO documents (id, kb_id, source_name, source_path, char_count, chunk_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (doc_id, kb_id, source_name or "未命名文档", source_path or "", len(text), len(chunks), now),
                )
                for chunk, blob in zip(chunks, embeddings):
                    cursor = self._conn.execute(
                        "INSERT INTO chunks (kb_id, doc_id, chunk_index, heading, content, embedding) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (kb_id, doc_id, chunk["chunk_index"], chunk["heading"], chunk["text"], blob),
                    )
                    self._conn.execute(
                        "INSERT INTO chunks_fts (content, heading, kb_id, chunk_id) VALUES (?, ?, ?, ?)",
                        (chunk["text"], chunk["heading"], kb_id, cursor.lastrowid),
                    )
                if embedded and dim is not None:
                    self._conn.execute(
                        "UPDATE knowledge_bases SET embedding_model = ?, embedding_dim = ?, updated_at = ? "
                        "WHERE id = ?",
                        (effective_model, dim, now, kb_id),
                    )
                else:
                    self._conn.execute(
                        "UPDATE knowledge_bases SET updated_at = ? WHERE id = ?", (now, kb_id)
                    )

            final_kb = self._get_kb(kb_id)
            return {
                "doc_id": doc_id,
                "kb_id": kb_id,
                "source_name": source_name,
                "char_count": len(text),
                "chunk_count": len(chunks),
                "embedded": embedded,
                "embedding_model": final_kb["embedding_model"] if embedded else "",
                "embedding_dim": dim,
                "warnings": warnings,
            }

    def ingest_file(
        self,
        kb_id: str,
        file_path: str | Path,
        *,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        embedding_model: str = "",
        chunk_size: int = 500,
        overlap: int = 80,
    ) -> dict[str, Any]:
        """抽取文件文本并入库，返回与 :meth:`ingest_text` 相同的结果字典。"""
        path = Path(file_path)
        text, extract_warnings = extract_text_for_rag(path)
        result = self.ingest_text(
            kb_id,
            source_name=path.name,
            text=text,
            source_path=str(path),
            embed_fn=embed_fn,
            embedding_model=embedding_model,
            chunk_size=chunk_size,
            overlap=overlap,
        )
        result["warnings"] = [*extract_warnings, *result.get("warnings", [])]
        return result

    def reindex_kb(
        self,
        kb_id: str,
        *,
        embed_fn: Callable[[list[str]], list[list[float]]],
        embedding_model: str = "",
    ) -> dict[str, Any]:
        """为知识库内全部知识块重新计算向量。失败的批次置空并给出警告。"""
        with self._lock:
            kb_row = self._conn.execute(
                "SELECT embedding_model FROM knowledge_bases WHERE id = ?", (kb_id,)
            ).fetchone()
            if kb_row is None:
                raise ValueError(f"知识库不存在：{kb_id}")
            existing_model = (kb_row["embedding_model"] or "").strip()
            rows = self._conn.execute(
                "SELECT id, heading, content FROM chunks WHERE kb_id = ? ORDER BY id ASC", (kb_id,)
            ).fetchall()
            doc_count = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM documents WHERE kb_id = ?", (kb_id,)
                ).fetchone()[0]
            )

            warnings: list[str] = []
            total = len(rows)
            if total == 0:
                warnings.append("知识库中没有知识块，无需重建索引。")
            vectors: dict[int, bytes] = {}
            dim: int | None = None
            embedded_count = 0
            batch_size = 64
            for start in range(0, total, batch_size):
                batch = rows[start : start + batch_size]
                try:
                    raw_vectors = embed_fn(
                        [_embedding_text(row["heading"], row["content"]) for row in batch]
                    )
                    vector_list = list(raw_vectors) if raw_vectors is not None else []
                    if len(vector_list) != len(batch):
                        raise ValueError(
                            f"嵌入函数返回 {len(vector_list)} 个向量，与 {len(batch)} 个知识块数量不一致。"
                        )
                    packed = [_pack_vector(vector) for vector in vector_list]
                    dims = {item[1] for item in packed}
                    if len(dims) != 1:
                        raise ValueError("嵌入函数返回的向量维度不一致。")
                    batch_dim = dims.pop()
                    if dim is None:
                        dim = batch_dim
                    elif batch_dim != dim:
                        raise ValueError("不同批次返回的向量维度不一致。")
                    for row, item in zip(batch, packed):
                        vectors[row["id"]] = item[0]
                    embedded_count += len(batch)
                except Exception as exc:  # noqa: BLE001 - 单批失败不影响其余批次
                    warnings.append(
                        f"第 {start + 1}-{start + len(batch)} 个知识块的向量重算失败，已置空：{exc}"
                    )

            now = time.time()
            with self._conn:
                self._conn.execute("UPDATE chunks SET embedding = NULL WHERE kb_id = ?", (kb_id,))
                for chunk_id, blob in vectors.items():
                    self._conn.execute(
                        "UPDATE chunks SET embedding = ? WHERE id = ? AND kb_id = ?",
                        (blob, chunk_id, kb_id),
                    )
                if embedded_count > 0 and dim is not None:
                    final_model = embedding_model or existing_model
                    self._conn.execute(
                        "UPDATE knowledge_bases SET embedding_model = ?, embedding_dim = ?, updated_at = ? "
                        "WHERE id = ?",
                        (final_model, dim, now, kb_id),
                    )
                else:
                    # 没有任何向量成功：不冒充新模型可用，保留原模型名、清空维度。
                    self._conn.execute(
                        "UPDATE knowledge_bases SET embedding_dim = NULL, updated_at = ? WHERE id = ?",
                        (now, kb_id),
                    )

            final_kb = self._get_kb(kb_id)
            return {
                "kb_id": kb_id,
                "doc_count": doc_count,
                "chunk_count": total,
                "embedded_chunk_count": embedded_count,
                "embedded": total > 0 and embedded_count == total,
                "embedding_model": final_kb["embedding_model"],
                "embedding_dim": dim,
                "warnings": warnings,
            }

    # -- 检索 -------------------------------------------------------------

    def query(
        self,
        kb_ids: list[str],
        query_text: str,
        *,
        top_k: int = 6,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        embedding_model: str = "",
    ) -> list[dict[str, Any]]:
        """混合检索：有可用向量时 ``0.7*cosine + 0.3*lexical``，否则纯词法。"""
        if not kb_ids or not query_text or not query_text.strip() or top_k <= 0:
            return []
        ordered_kb_ids = list(dict.fromkeys(kb_ids))

        with self._lock:
            placeholders = ",".join("?" for _ in ordered_kb_ids)
            kb_rows = self._conn.execute(
                f"SELECT id, name, embedding_model, embedding_dim FROM knowledge_bases "
                f"WHERE id IN ({placeholders})",
                ordered_kb_ids,
            ).fetchall()
            if not kb_rows:
                return []
            kb_info = {
                row["id"]: {
                    "name": row["name"],
                    "model": (row["embedding_model"] or "").strip(),
                    "dim": row["embedding_dim"],
                }
                for row in kb_rows
            }
            found_kb_ids = [kid for kid in ordered_kb_ids if kid in kb_info]
            placeholders = ",".join("?" for _ in found_kb_ids)
            rows = self._conn.execute(
                "SELECT c.id AS chunk_id, c.kb_id AS kb_id, c.doc_id AS doc_id, "
                "c.heading AS heading, c.content AS content, c.embedding AS embedding, "
                "d.source_name AS source_name "
                "FROM chunks c JOIN documents d ON d.id = c.doc_id AND d.kb_id = c.kb_id "
                f"WHERE c.kb_id IN ({placeholders}) ORDER BY c.id ASC",
                found_kb_ids,
            ).fetchall()
            if not rows:
                return []

            query_lower = query_text.strip().lower()
            features = _query_features(query_lower)
            ascii_terms, grams, runs = features

            # 1) FTS5 命中（ASCII 词项、精确 token / phrase）
            fts_scores: dict[int, float] = {}
            fts_query = _build_fts_query([*ascii_terms, *runs])
            if fts_query:
                try:
                    fts_rows = self._conn.execute(
                        "SELECT chunk_id, bm25(chunks_fts) AS rank FROM chunks_fts "
                        f"WHERE chunks_fts MATCH ? AND kb_id IN ({placeholders})",
                        (fts_query, *found_kb_ids),
                    ).fetchall()
                    for fts_row in fts_rows:
                        try:
                            chunk_id = int(fts_row["chunk_id"])
                            rank = -float(fts_row["rank"] or 0.0)
                        except (TypeError, ValueError):
                            continue
                        if chunk_id not in fts_scores or rank > fts_scores[chunk_id]:
                            fts_scores[chunk_id] = rank
                except sqlite3.OperationalError:
                    # 数据库里的 FTS 索引异常时仍可用 n-gram 词法评分兜底。
                    fts_scores = {}
            best_fts_rank = max(fts_scores.values(), default=0.0)

            # 2) 查询向量（仅当存在已存向量且提供了 embed_fn 时才调用）
            query_vec: list[float] | None = None
            has_stored_vectors = any(row["embedding"] is not None for row in rows)
            if embed_fn is not None and has_stored_vectors:
                try:
                    raw = embed_fn([query_text])
                    vector_list = list(raw) if raw is not None else []
                    if len(vector_list) != 1:
                        raise ValueError(
                            f"嵌入函数应返回 1 个查询向量，实际返回 {len(vector_list)} 个。"
                        )
                    query_blob, query_dim = _pack_vector(vector_list[0])
                    query_vec = _unpack_vector(query_blob)
                    if len(query_vec) != query_dim:  # pragma: no cover - 防御性检查
                        query_vec = None
                except Exception:  # noqa: BLE001 - 查询嵌入失败自动退化为词法检索
                    query_vec = None

            # 3) 逐知识库判断模型/维度是否兼容
            mismatch_by_kb: dict[str, bool] = {}
            vector_ok_by_kb: dict[str, bool] = {}
            for kb_id in found_kb_ids:
                info = kb_info[kb_id]
                mismatch = bool(
                    embed_fn is not None
                    and embedding_model
                    and info["model"]
                    and embedding_model.strip() != info["model"]
                )
                mismatch_by_kb[kb_id] = mismatch
                dim_ok = True
                if query_vec is not None and info["dim"] is not None:
                    dim_ok = int(info["dim"]) == len(query_vec)
                vector_ok_by_kb[kb_id] = bool(
                    query_vec is not None and not mismatch and dim_ok
                )

            # 4) 批量计算向量余弦（同维度兼容的块一起算）
            cosine_by_chunk: dict[int, float] = {}
            if query_vec is not None:
                vector_rows = [
                    row
                    for row in rows
                    if vector_ok_by_kb.get(row["kb_id"])
                    and row["embedding"] is not None
                    and len(row["embedding"]) == len(query_vec) * 4
                ]
                if vector_rows:
                    blobs = [row["embedding"] for row in vector_rows]
                    sims = _cosine_scores(query_vec, blobs)
                    for row, sim in zip(vector_rows, sims):
                        cosine_by_chunk[row["chunk_id"]] = sim

            # 5) 打分、过滤、排序
            items: list[dict[str, Any]] = []
            for row in rows:
                kb_id = row["kb_id"]
                chunk_id = int(row["chunk_id"])
                heading = row["heading"] or ""
                content = row["content"]
                lowered_text = (content + "\n" + heading).lower()
                fts_rank = fts_scores.get(chunk_id)
                lexical = _lexical_score(features, lowered_text, fts_rank, best_fts_rank)

                if chunk_id in cosine_by_chunk:
                    cosine = cosine_by_chunk[chunk_id]
                    if cosine <= 0.0 and lexical <= 0.0:
                        continue
                    score = HYBRID_VECTOR_WEIGHT * cosine + HYBRID_LEXICAL_WEIGHT * lexical
                    mode = "hybrid"
                else:
                    if lexical <= 0.0:
                        continue
                    score = lexical
                    mode = "lexical"

                items.append(
                    {
                        "chunk_id": chunk_id,
                        "kb_id": kb_id,
                        "kb_name": kb_info[kb_id]["name"],
                        "doc_id": row["doc_id"],
                        "source_name": row["source_name"],
                        "heading": heading,
                        "content": content,
                        "score": float(score),
                        "mode": mode,
                        "model_mismatch": bool(mismatch_by_kb.get(kb_id, False)),
                    }
                )

            items.sort(key=lambda item: (-item["score"], item["chunk_id"]))
            return items[:top_k]
