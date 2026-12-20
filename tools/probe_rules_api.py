"""Probe the local zhproof HTTP API: enumerate rules and exercise /check."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from zhproof.server import create_server

CONFIG = {
    "version": 1,
    "active_provider": "mock",
    "providers": [
        {"id": "mock", "type": "mock", "display_name": "Mock"},
    ],
}

BLOCKS = [
    {"index": 0, "text": "既使这样，他跑的快，我们我们的的。"},
    {"index": 1, "text": "截止目前，截止到现在，截至到。"},
    {"index": 2, "text": "你好,世界！！这是?? 一个（不配对。"},
    {"index": 3, "text": "经过这次，以经完成。因该如此，做为示例。"},
    {"index": 4, "text": "约 30 人左右，超过 10 个以上。"},
    {"index": 5, "text": "他跑的快，写得工整，好得很。"},
]


def request(url: str, payload: dict | None = None) -> dict:
    data = None
    headers = {"Content-Type": "application/json"}
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        method = "POST"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> None:
    output = Path(__file__).resolve().parents[1] / "out"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        config_path = Path(tmp) / "providers.json"
        config_path.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
        server = create_server("127.0.0.1", 0, config_path=config_path)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            rules = request(base + "/rules")
            check = request(
                base + "/check",
                {
                    "provider_id": "mock",
                    "blocks": BLOCKS,
                    "options": {"max_chars": 6000},
                },
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    report = {
        "rules_count": rules.get("count"),
        "rules": rules.get("rules"),
        "check_items": check.get("items"),
        "check_warnings": check.get("warnings"),
    }
    (output / "rules-api-probe.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [f"rules_count={report['rules_count']}"]
    for rule in report["rules"]:
        lines.append(f"{rule['rule_id']}\t{rule['category']}\t{rule['severity']}\t{rule['description']}")
    lines.append("")
    lines.append(f"items={len(report['check_items'])}")
    for item in report["check_items"]:
        lines.append(
            f"{item['rule_id']}\t{item['paragraph_index']}\t{item['start']}-{item['end']}\t"
            f"{item['original']} -> {item['revised']}\t{item['reason']}"
        )
    text = "\n".join(lines)
    (output / "rules-api-probe.txt").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
