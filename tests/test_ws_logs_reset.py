from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


def test_ws_logs_history_on_buffer_reset(client: TestClient, bridge_log_buffer) -> None:
    assert client.post("/bridge/logs", json={"msg": "before buffer reset"}).status_code == 200

    with client.websocket_connect("/ws/logs") as ws:
        initial = ws.receive_json()
        assert initial["type"] == "history"
        assert [entry["msg"] for entry in initial["items"]] == ["before buffer reset"]

        bridge_log_buffer.clear()
        assert ws.receive_json() == {"type": "history", "items": []}

        assert client.post("/bridge/logs", json={"msg": "after buffer reset"}).status_code == 200
        frame = ws.receive_json()
        assert frame["type"] == "append"
        assert frame["item"]["msg"] == "after buffer reset"


@pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="Server log clearing awaits a role and retention contract"
)
def test_ws_logs_clear_server_endpoint(client: TestClient, bridge_log_buffer) -> None:
    assert client.post("/bridge/logs", json={"msg": "temporary log"}).status_code == 200
    response = client.post("/test/log/clear")
    assert response.status_code == 200
    assert not bridge_log_buffer
