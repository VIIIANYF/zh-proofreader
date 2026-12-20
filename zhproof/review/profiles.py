"""审校模式档案（general）与参数归一化。

本模块只提供静态元数据与纯函数，不读写任何文件或配置。
``general`` 为内置的通用科学性审校，规则全部内置。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

__all__ = [
    "VALID_REVIEW_MODES",
    "GENERAL_DOC_TYPES",
    "GENERAL_CATEGORIES",
    "GENERAL_SEVERITIES",
    "GENERAL_SEVERITY_LABELS",
    "REVIEW_PROFILES",
    "list_review_profiles",
    "get_review_profile",
    "normalize_review_mode",
    "normalize_doc_type",
]

VALID_REVIEW_MODES: tuple[str, ...] = ("general",)

GENERAL_DOC_TYPES: dict[str, str] = {
    "academic_paper": "通用学术论文（默认）",
    "research_report": "研究报告 / 白皮书",
    "technical_doc": "技术方案 / 专业文档",
    "thesis_review": "学位论文 / 文献综述",
}

GENERAL_CATEGORIES: tuple[str, ...] = (
    "逻辑严密性",
    "论点与论据一致性",
    "数据与事实表述准确性",
    "前后矛盾",
    "通用学术规范",
)

GENERAL_SEVERITIES: tuple[str, ...] = ("high", "medium", "low")

GENERAL_SEVERITY_LABELS: dict[str, str] = {
    "high": "严重",
    "medium": "中等",
    "low": "建议",
}

REVIEW_PROFILES: dict[str, dict[str, Any]] = {
    "general": {
        "id": "general",
        "version": "1.0.0",
        "label": "通用科学性审校",
        "short_label": "通用科学性",
        "categories": list(GENERAL_CATEGORIES),
        "severities": [
            {"code": s, "label": GENERAL_SEVERITY_LABELS[s]} for s in GENERAL_SEVERITIES
        ],
        "doc_types": [{"id": k, "label": v} for k, v in GENERAL_DOC_TYPES.items()],
        "description": (
            "适用于一般学术论文、研究报告、技术方案与专业文档；重点审校逻辑严密性、"
            "论点与论据一致性、数据与事实表述准确性、前后矛盾及通用学术规范。"
        ),
    },
}


def normalize_review_mode(mode: Any, *, allow_empty: bool = False) -> str:
    """归一化审校模式；非法或未知模式抛出带说明的 ``ValueError``。"""
    raw = "" if mode is None else str(mode).strip().lower()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError(
            f"不支持的审校模式：{raw}；仅支持 general（通用科学性审校）。"
        )
    if raw in VALID_REVIEW_MODES:
        return raw
    raise ValueError(
        f"不支持的审校模式：{raw}；仅支持 general（通用科学性审校）。"
    )


def normalize_doc_type(doc_type: Any) -> str:
    """归一化通用文档类型；未识别时回退为 ``academic_paper``。"""
    raw = "" if doc_type is None else str(doc_type).strip().lower()
    if raw in GENERAL_DOC_TYPES:
        return raw
    return "academic_paper"


def list_review_profiles() -> list[dict[str, Any]]:
    """按固定顺序返回全部模式档案的深拷贝。"""
    return [deepcopy(REVIEW_PROFILES["general"])]


def get_review_profile(mode: str) -> dict[str, Any]:
    """返回指定模式的档案深拷贝；模式非法时抛出 ``ValueError``。"""
    key = normalize_review_mode(mode)
    return deepcopy(REVIEW_PROFILES[key])
