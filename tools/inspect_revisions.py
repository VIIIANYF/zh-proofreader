from __future__ import annotations

import sys
import zipfile

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def text_of(element) -> str:
    parts = []
    for item in element.iter():
        tag = etree.QName(item).localname
        if tag == "t" and item.text:
            parts.append(item.text)
        elif tag == "delText" and item.text:
            parts.append(item.text)
        elif tag == "tab":
            parts.append("\t")
        elif tag in {"br", "cr"}:
            parts.append("\n")
    return "".join(parts)


def main() -> None:
    path = sys.argv[1]
    with zipfile.ZipFile(path) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    for tag in ("ins", "del"):
        print(f"=== {tag} ===")
        for index, element in enumerate(root.iter(f"{W}{tag}"), 1):
            parent = element.getparent()
            context = text_of(parent) if parent is not None else ""
            print(
                f"{index}: author={element.get(f'{W}author')!r} "
                f"date={element.get(f'{W}date')!r} text={text_of(element)!r} "
                f"parent={context!r}"
            )


if __name__ == "__main__":
    main()
