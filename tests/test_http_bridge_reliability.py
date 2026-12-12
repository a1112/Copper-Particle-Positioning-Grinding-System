from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.controller.http_common.control import create_control_handler
from app.controller.http_common.state import ControllerState
from app.controller.http_common.tasks import TaskQueueWriter
from app.server.api.api import api_control, api_status
from app.server.api.ws import ws_status
from app.server.business.http import HttpBusinessService
from app.server.data import context
from app.server.httpbridge import routes
from app.server.httpbridge.client import HttpControlClient
from app.server.httpbridge.store import HttpDataStore


@pytest.fixture
def bridge_client(monkeypatch):
    def make(store: HttpDataStore, control_client: HttpControlClient) -> TestClient:
        monkeypatch.setattr(context, "_backend", HttpBusinessService(store, control_client))
        monkeypatch.setattr(routes, "_STORE", store)
        monkeypatch.setattr(ws_status, "status_fn", ws_status._default_status_fn)
        api = FastAPI()
        for router in (routes.bridge_router, api_control.router, api_status.router, ws_status.ws_router):
            api.include_router(router)
        return TestClient(api)

    return make


def test_bridge_status_expires_and_recovers_on_the_same_stream(bridge_client) -> None:
    monotonic_time = 0.0
    store = HttpDataStore(status_timeout=5.0, clock=lambda: monotonic_time)
    control_client = HttpControlClient(endpoint="http://controller.test/control")

    with bridge_client(store, control_client) as client, client.websocket_connect("/ws/status") as ws:
        def get_frame(state: str, freshness: str, age: float | None) -> dict[str, Any]:
            rest = client.get("/status")
            rest.raise_for_status()
            payload = rest.json()
            payload.pop("debug", None)
            assert (payload["state"], payload["telemetry_status"], payload["telemetry_age_seconds"]) == (
                state,
                freshness,
                age,
            )
            for _ in range(12):
                if ws.receive_json() == payload:
                    return payload
            pytest.fail(f"WebSocket did not publish REST state {payload}")

        initial = get_frame("UNKNOWN", "unavailable", None)
        assert initial["spindle_rpm"] is None
        first = {
            "state": "RUNNING",
            "source": "http_sim",
            "ts": 9_999_999_999,
            "position": {"x": 12},
            "spindle_rpm": 1250,
            "spindle_torque": 0.6,
            "estop_latched": False,
            "statusLights": {"interlock": True, "server": True},
        }
        assert client.post("/bridge/status", json=first).status_code == 200
        assert get_frame("RUNNING", "fresh", 0.0)["position"] == {"x": 12}

        monotonic_time = 4.999
        assert client.post("/bridge/status", json={"ts": 9_999_999_999}).status_code == 422
        assert get_frame("RUNNING", "fresh", 4.999)["spindle_rpm"] == 1250

        monotonic_time = 5.0
        stale = get_frame("OFFLINE", "stale", 5.0)
        assert stale["position"] == {}
        assert stale["spindle_rpm"] is None and stale["spindle_torque"] is None
        assert {"estop_latched", "ts"}.isdisjoint(stale)
        assert "interlock" not in stale["statusLights"]
        monotonic_time = 30.0
        get_frame("OFFLINE", "stale", 30.0)

        # A sender wall clock can move backwards. A new valid delivery starts a new freshness window.
        assert client.post("/bridge/status", json={"run_state": "IDLE", "ts": 1}).status_code == 200
        assert get_frame("IDLE", "fresh", 0.0)["ts"] == 1
        monotonic_time = 35.0
        get_frame("OFFLINE", "stale", 5.0)


def test_http_queue_failures_recover_without_claiming_execution(
    bridge_client, controller_proxy, tmp_path, request
) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'queue.sqlite').as_posix()}")
    request.addfinalizer(engine.dispose)
    fail_commit = False

    class QueueSession(Session):
        def commit(self) -> None:
            if fail_commit:
                raise OperationalError(None, None, RuntimeError("injected commit failure"))
            super().commit()

    state = ControllerState(program_lines=["offline playback fixture"])
    writer = TaskQueueWriter(sessionmaker(bind=engine, class_=QueueSession), engine=engine)
    service, control_client = controller_proxy
    service.register_control_handler(create_control_handler(state, writer, device_id="TEST-01"))

    with bridge_client(HttpDataStore(), control_client) as client:
        def command(action: str, code: str) -> dict[str, Any]:
            ok = code == "queued"
            response = client.post("/control", json={"action": action, "params": {"record_id": 41}})
            payload = response.json()
            assert response.status_code == (200 if ok else 500)
            assert payload["ok"] is ok and payload["action"] == action
            assert payload["details"]["code"] == code
            assert payload["details"]["source"] == "hardware_queue"
            assert ("task_id" in payload["details"]) is ok
            return payload["details"]

        command("estop", "enqueue_failed")
        with engine.begin() as db:
            db.execute(text("""
                CREATE TABLE hardware_task_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, task_type INTEGER NOT NULL,
                    device_id INTEGER NOT NULL, record_id INTEGER, task_params JSON NOT NULL, status INTEGER NOT NULL
                )
            """))
            db.execute(text("""
                CREATE TRIGGER reject_insert BEFORE INSERT ON hardware_task_queue
                BEGIN SELECT RAISE(ABORT, 'injected insert failure'); END
            """))

        command("estop", "enqueue_failed")
        with engine.begin() as db:
            db.execute(text("DROP TRIGGER reject_insert"))

        fail_commit = True
        command("run.start", "enqueue_failed")
        assert state.program_running is False
        with engine.connect() as db:
            assert db.execute(text("SELECT count(*) FROM hardware_task_queue")).scalar_one() == 0

        fail_commit = False
        first = command("run.start", "queued")["task_id"]
        assert state.program_running is True

        fail_commit = True
        command("reset", "enqueue_failed")
        assert state.program_running is True
        fail_commit = False
        second = command("reset", "queued")["task_id"]
        assert state.program_running is False

        with engine.connect() as db:
            rows = db.execute(text("SELECT id, task_type, status FROM hardware_task_queue ORDER BY id")).all()
        assert rows == [(first, 1, 0), (second, 4, 0)]
        assert first < second


@pytest.mark.parametrize("receipt", [{"message": "missing ok"}, {"ok": "false"}, {"ok": 1}])
def test_control_bridge_requires_explicit_boolean_receipt(bridge_client, controller_proxy, receipt) -> None:
    service, control_client = controller_proxy
    service.register_control_handler(lambda action, params: receipt)

    with bridge_client(HttpDataStore(), control_client) as client:
        response = client.post("/control", json={"action": "estop", "params": {}})

    assert response.status_code == 500
    assert response.json()["ok"] is False
    assert response.json()["details"]["code"] == "invalid_control_receipt"


def test_control_without_queue_cannot_succeed() -> None:
    control = create_control_handler(ControllerState(program_lines=[]), None, device_id="TEST-01")

    receipt = control("reset", {})
    assert receipt["ok"] is False
    assert receipt["details"] == {"source": "hardware_queue", "code": "queue_unavailable"}
