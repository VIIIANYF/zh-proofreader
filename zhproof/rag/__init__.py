"""本地 RAG 知识库：文档抽取、中文分块、SQLite FTS5 + 向量混合检索。"""

from zhproof.rag.ingest import chunk_text, extract_text_for_rag
from zhproof.rag.store import RAGStore

__all__ = ["RAGStore", "extract_text_for_rag", "chunk_text"]
