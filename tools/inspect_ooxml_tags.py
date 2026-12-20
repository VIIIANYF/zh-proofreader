from __future__ import annotations

import collections
import sys
import zipfile

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def main() -> None:
    path = sys.argv[1]
    with zipfile.ZipFile(path) as archive:
        root = etree.fromstring(archive.read("word/document.xml"))
    counts = collections.Counter(etree.QName(element).localname for element in root.iter())
    for key in sorted(counts):
        if key in {
            "commentRangeStart", "commentRangeEnd", "commentReference",
            "ins", "del", "moveFrom", "moveTo", "hyperlink", "fldSimple",
            "instrText", "drawing", "pict", "object", "txbxContent",
        }:
            print(f"{key}={counts[key]}")
    print("body children:")
    body = root.find(f"{W}body")
    for index, child in enumerate(body):
        tag = etree.QName(child).localname
        text = "".join(child.itertext())
        print(f"{index}: {tag} {text[:100]!r}")


if __name__ == "__main__":
    main()
