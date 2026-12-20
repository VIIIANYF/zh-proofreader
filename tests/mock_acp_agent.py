#!/usr/bin/env python
"""测试用最小 ACP stdio Agent（JSON-RPC）。"""

from __future__ import annotations

import json
import sys


def send(message: dict) -> None:
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    session_id = "mock-session"
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method is None:
            continue
        if method == "initialize":
            result = {
                "protocolVersion": 1,
                "agentInfo": {"name": "mock-acp", "version": "0.1"},
                "agentCapabilities": {},
                "authMethods": [],
            }
        elif method == "session/new":
            result = {
                "sessionId": session_id,
                "models": {"availableModels": [{"modelId": "mock-model", "name": "Mock"}]},
                "modes": {"availableModes": []},
            }
        elif method in {"session/set_model", "unstable_setSessionModel"}:
            result = {}
        elif method == "session/prompt":
            send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": session_id,
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "OK"},
                        },
                    },
                }
            )
            result = {"stopReason": "end_turn", "usage": {}}
        else:
            result = {}
        send({"jsonrpc": "2.0", "id": request_id, "result": result})


if __name__ == "__main__":
    main()
