from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.request
from uuid import uuid4

import websockets


HOST = os.getenv("COPPER_API_HOST", "127.0.0.1")
PORT = int(os.getenv("COPPER_API_PORT", "16310"))


async def main() -> int:
    url = f"ws://{HOST}:{PORT}/ws/logs"
    print(f"[demo] connecting {url}")
    async with websockets.connect(url, open_timeout=5) as ws:
        history = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if history.get("type") != "history":
            raise RuntimeError("Expected WebSocket log history on connection")
        print(f"[demo] history items: {len(history['items'])}")

        async def receive_append(message: str) -> dict:
            while True:
                payload = json.loads(await ws.recv())
                item = payload.get("item", {})
                if payload.get("type") == "append" and item.get("msg") == message:
                    return item

        for i in range(3):
            message = f"demo-log-{i}-{uuid4().hex}"
            req = urllib.request.Request(
                url=f"http://{HOST}:{PORT}/bridge/logs",
                data=json.dumps({"level": "INFO", "name": "ws-demo", "msg": message}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                if json.load(resp).get("ok") is not True:
                    raise RuntimeError("Bridge did not accept the test log")
            item = await asyncio.wait_for(receive_append(message), timeout=5)
            print(f"[demo] append <- {item.get('level')} {item.get('name')}: {message}")

    return 0


if __name__ == "__main__":
    try:
        rc = asyncio.run(main())
        raise SystemExit(rc)
    except KeyboardInterrupt:
        print("[demo] interrupted")
        sys.exit(130)

