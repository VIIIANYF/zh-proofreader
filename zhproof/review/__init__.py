"""zhproof 审稿扩展：通用科学性审校（general）。

面向一般学术论文、研究报告、技术方案与专业文档的科学性审校，全部规则内置。
"""
from .common import (
    assess_comment_anchors,
    build_document_coverage,
    compute_source_sha256,
    run_document_consistency_checks,
)
from .general_agent import GeneralScientificReviewAgent
from .profiles import (
    REVIEW_PROFILES,
    VALID_REVIEW_MODES,
    get_review_profile,
    list_review_profiles,
    normalize_doc_type,
    normalize_review_mode,
)
from .stats_verifier import run_stats_batch

__all__ = [
    "run_stats_batch",
    "GeneralScientificReviewAgent",
    "REVIEW_PROFILES",
    "VALID_REVIEW_MODES",
    "list_review_profiles",
    "get_review_profile",
    "normalize_review_mode",
    "normalize_doc_type",
    "run_document_consistency_checks",
    "assess_comment_anchors",
    "compute_source_sha256",
    "build_document_coverage",
]
