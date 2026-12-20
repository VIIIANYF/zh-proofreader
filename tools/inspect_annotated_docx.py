from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def text_of(element) -> str:
    return "".join(element.itertext())


def paragraph_text(paragraph) -> str:
    parts: list[str] = []
    for element in paragraph.iter():
        tag = etree.QName(element).localname
        if tag == "t" and element.text:
            parts.append(element.text)
        elif tag == "tab":
            parts.append("\t")
        elif tag in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts)


def main() -> None:
    path = Path(sys.argv[1])
    print(f"FILE={path} size={path.stat().st_size}")
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        print("PARTS=" + ", ".join(names))
        document_root = etree.fromstring(archive.read("word/document.xml"))
        body = document_root.find(f"{W}body")
        print("BODY")
        paragraph_index = 0
        table_index = 0
        for child in body:
            tag = etree.QName(child).localname
            if tag == "p":
                paragraph_index += 1
                print(f"P{paragraph_index}: {paragraph_text(child)!r}")
            elif tag == "tbl":
                table_index += 1
                print(f"TABLE {table_index}")
                for row_index, row in enumerate(child.findall(f"{W}tr"), 1):
                    cells = []
                    for cell in row.findall(f"{W}tc"):
                        cells.append(paragraph_text(cell))
                    print(f"  R{row_index}: " + " | ".join(repr(cell) for cell in cells))

        comments = {}
        if "word/comments.xml" in names:
            comments_root = etree.fromstring(archive.read("word/comments.xml"))
            for comment in comments_root.findall(f".//{W}comment"):
                comment_id = comment.get(f"{W}id")
                comments[comment_id] = text_of(comment)
        print("COMMENTS")
        for comment_id, text in comments.items():
            print(f"  id={comment_id}: {text!r}")

        print("COMMENT RANGES")
        active: dict[str, list[str]] = {}
        for element in document_root.iter():
            tag = etree.QName(element).localname
            if tag == "commentRangeStart":
                active[element.get(f"{W}id")] = []
            elif tag == "commentRangeEnd":
                comment_id = element.get(f"{W}id")
                value = "".join(active.pop(comment_id, []))
                print(f"  id={comment_id} range={value!r} comment={comments.get(comment_id)!r}")
            elif tag == "t" and element.text:
                for values in active.values():
                    values.append(element.text)
            elif tag == "tab" and active:
                for values in active.values():
                    values.append("\t")
            elif tag in {"br", "cr"} and active:
                for values in active.values():
                    values.append("\n")


if __name__ == "__main__":
    main()
