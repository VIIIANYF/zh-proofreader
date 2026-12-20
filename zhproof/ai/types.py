"""AI 校对流水线使用的轻量数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Block:
    """从 WPS 传入的一个段落/表格单元格。

    table_index / row / col 为 1 基（与 WPS 表格坐标一致）；
    has_objects 表示原文含图片/链接等内联对象，该块的修改不会自动应用。
    """

    index: int
    text: str
    kind: str = "paragraph"
    table_index: int | None = None
    row: int | None = None
    col: int | None = None
    has_objects: bool = False
    object_labels: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Block":
        index = raw.get("index")
        text = raw.get("text")
        if not isinstance(index, int) or index < 0:
            raise ValueError("block.index 必须是非负整数")
        if not isinstance(text, str):
            raise ValueError("block.text 必须是字符串")
        kind = str(raw.get("kind") or "paragraph")
        table_index = raw.get("table_index")
        row = raw.get("row")
        col = raw.get("col")
        for name, value in (("table_index", table_index), ("row", row), ("col", col)):
            if value is not None and (not isinstance(value, int) or value < 1):
                raise ValueError(f"block.{name} 必须是正整数或 null")
        labels = raw.get("object_labels") or []
        if not isinstance(labels, list):
            labels = []
        meta = {
            key: value
            for key, value in raw.items()
            if key
            not in {
                "index",
                "text",
                "kind",
                "table_index",
                "row",
                "col",
                "has_objects",
                "object_labels",
            }
        }
        return cls(
            index=index,
            text=text,
            kind=kind,
            table_index=table_index,
            row=row,
            col=col,
            has_objects=bool(raw.get("has_objects", False)),
            object_labels=tuple(str(label) for label in labels),
            meta=meta,
        )


@dataclass
class EditItem:
    """一条可定位的修改建议。

    start/end 是 block 文本内的 Python 字符偏移（左闭右开）；
    插入操作允许 start == end。table_index/row/col 为表格单元格坐标。
    """

    paragraph_index: int
    start: int
    end: int
    original: str
    revised: str
    type: str = "replace"
    source: str = "ai"
    reason: str = ""
    severity: str = "warning"
    rule_id: str = ""
    fixable: bool = True
    table_index: int | None = None
    row: int | None = None
    col: int | None = None
    has_objects: bool = False
    note: str = ""
    category: str = ""
    confidence: float | None = None
    rag_refs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "paragraph_index": self.paragraph_index,
            "start": self.start,
            "end": self.end,
            "original": self.original,
            "revised": self.revised,
            "type": self.type,
            "source": self.source,
            "reason": self.reason,
            "severity": self.severity,
            "rule_id": self.rule_id,
            "fixable": self.fixable,
            "table_index": self.table_index,
            "row": self.row,
            "col": self.col,
            "has_objects": self.has_objects,
            "note": self.note,
            "category": self.category,
            "confidence": self.confidence,
            "rag_refs": list(self.rag_refs),
        }
