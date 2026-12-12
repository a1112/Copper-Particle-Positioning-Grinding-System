from __future__ import annotations

from fastapi.testclient import TestClient


def test_ws_logs_history_and_append(client: TestClient, bridge_log_buffer) -> None:
    assert client.post("/test/log", params={"msg": "obsolete endpoint"}).status_code == 404

    with client.websocket_connect("/ws/logs") as ws:
        assert ws.receive_json() == {"type": "history", "items": []}

        entries = [
            {"level": "INFO", "name": "pytest", "msg": "first offline log", "ts": 1234},
            {"level": "WARN", "name": "pytest", "msg": "second offline log", "ts": 1235},
        ]
        assert client.post("/bridge/logs", json=entries).status_code == 200
        for entry in entries:
            frame = ws.receive_json()
            assert frame["type"] == "append"
            item = frame["item"]
            assert {key: item[key] for key in entry} == entry
            assert isinstance(item["time"], str) and ":" in item["time"]

    assert [entry["msg"] for entry in bridge_log_buffer] == [item["msg"] for item in entries]
