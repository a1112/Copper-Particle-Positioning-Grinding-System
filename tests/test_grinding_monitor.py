from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from queue import Queue
from shutil import copyfile
from threading import Thread

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.common import save_data
from app.db.models.MzPoliShineDB import HardwareTaskQueue, RecordTable, WorkpieceTable
from app.server.business import HttpBusinessService, SimBusinessService
from app.server.data import context
from app.server.httpbridge import routes
from app.server.httpbridge.client import HttpControlClient
from app.server.httpbridge.store import HttpDataStore
from scripts.smoke_api import _stop_process, _wait_for


_BASE = "/api/interop/v1/grinding"
_TOKEN = "test-monitor-authorization-token-for-pytest-01"
_AUTH = {"Authorization": f"Bearer {_TOKEN}"}
_ROOT = Path(__file__).resolve().parents[1]
_HISTORICAL = _ROOT / "TestData" / "1" / "alg_result.json"


@pytest.fixture()
def monitor(app_and_ws, offline_db, monkeypatch):
    monotonic = [0.0]
    store = HttpDataStore(status_timeout=5.0, clock=lambda: monotonic[0])
    control = HttpControlClient(endpoint="http://127.0.0.1:1/control")
    monkeypatch.setattr(config, "app_host", "127.0.0.1")
    monkeypatch.setattr(config, "MONITOR_READ_TOKEN", _TOKEN)
    monkeypatch.setattr(context, "_backend", HttpBusinessService(store, control))
    monkeypatch.setattr(routes, "_STORE", store)
    with TestClient(app_and_ws[0], client=("127.0.0.1", 49152)) as client:
        yield client, monotonic


def test_monitor_enforces_local_read_authorization(monitor, monkeypatch):
    client, _ = monitor
    for resource in ("/status", "/results/7"):
        missing = client.get(_BASE + resource)
        assert missing.status_code == 401
        assert missing.headers["www-authenticate"] == "Bearer"
        assert missing.headers["cache-control"] == "no-store"
        assert missing.json()["detail"]["code"] == "monitor_unauthorized"
        wrong = client.get(_BASE + resource, headers={"Authorization": "Bearer incorrect"})
        assert wrong.status_code == 401
        assert "result" not in wrong.json()

    with TestClient(client.app, client=("192.0.2.17", 49152)) as remote:
        refused = remote.get(_BASE + "/status", headers=_AUTH)
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "monitor_loopback_required"

    allowed = client.get(_BASE + "/status", headers=_AUTH)
    assert allowed.status_code == 200
    assert allowed.headers["cache-control"] == "no-store"
    assert client.post(_BASE + "/status", headers=_AUTH).status_code == 405
    assert client.get("/status").status_code == 200

    monkeypatch.setattr(config, "app_host", "0.0.0.0")
    disabled = client.get(_BASE + "/status", headers=_AUTH)
    assert disabled.status_code == 503
    assert disabled.json()["detail"]["code"] == "monitor_disabled"

    monkeypatch.setattr(config, "app_host", "127.0.0.1")
    monkeypatch.setattr(config, "MONITOR_READ_TOKEN", None)
    assert client.get(_BASE + "/status", headers=_AUTH).json()["detail"]["code"] == "monitor_disabled"
    monkeypatch.setattr(config, "MONITOR_READ_TOKEN", "too-short")
    assert client.get(_BASE + "/status", headers=_AUTH).status_code == 503


def test_monitor_status_following_existing_bridge_freshness(monitor, monkeypatch):
    client, monotonic = monitor

    def snapshot() -> dict:
        response = client.get(_BASE + "/status", headers=_AUTH)
        assert response.status_code == 200
        current = response.json()
        original = client.get("/status").json()
        for key in ("state", "telemetry_status", "telemetry_age_seconds", "spindle_rpm", "spindle_torque"):
            assert current[key] == original[key]
        return current

    initial = snapshot()
    assert (initial["state"], initial["telemetry_status"], initial["telemetry_age_seconds"]) == (
        "UNKNOWN", "unavailable", None
    )
    assert initial["spindle_rpm"] is None and initial["position"] == {}

    frame = {
        "state": "RUNNING",
        "source": "http_sim",
        "ts": 9_999_999,
        "position": {"x": 1, "y": 2.5, "z": "3", "unrelated": "not a coordinate"},
        "spindle_rpm": 1200,
        "spindle_torque": 0.2,
        "alarm_active": False,
        "private_device_metadata": "outside monitor scope",
    }
    assert client.post("/bridge/status", json=frame).status_code == 200
    live = snapshot()
    assert (live["state"], live["source"], live["telemetry_status"]) == ("RUNNING", "http_sim", "fresh")
    assert live["position"] == {"x": 1, "y": 2.5, "z": 3}
    assert live["alarm_active"] is False
    assert "private_device_metadata" not in live

    monotonic[0] = 4.999
    assert snapshot()["telemetry_status"] == "fresh"
    assert client.post("/bridge/status", json={"ts": 9_999_999_999}).status_code == 422
    monotonic[0] = 5
    expired = snapshot()
    assert (expired["state"], expired["telemetry_status"], expired["telemetry_age_seconds"]) == ("OFFLINE", "stale", 5)
    assert expired["position"] == {}
    assert expired["spindle_rpm"] is None and expired["spindle_torque"] is None
    assert expired["alarm_active"] is None

    assert client.post("/bridge/status", json={**frame, "state": "IDLE", "ts": 1}).status_code == 200
    recovered = snapshot()
    assert (recovered["state"], recovered["telemetry_status"], recovered["telemetry_age_seconds"]) == (
        "IDLE", "fresh", 0
    )

    monkeypatch.setattr(context, "_backend", SimBusinessService())
    unsupported = client.get(_BASE + "/status", headers=_AUTH)
    assert unsupported.status_code == 503
    assert unsupported.json()["detail"]["code"] == "monitor_source_unavailable"


def test_monitor_result_matches_archive_without_current_fallback(monitor, offline_db, tmp_path, monkeypatch):
    client, _ = monitor
    record = offline_db / "42"
    record.mkdir(parents=True)
    copyfile(_HISTORICAL, record / "alg_result.json")
    current = tmp_path / "current"
    current.mkdir()
    current_result = {"defect_result": {"lz_num": 71, "lz_area_total_mm": 0.0}}
    (current / "alg_result.json").write_text(json.dumps(current_result), encoding="utf-8")
    monkeypatch.setattr(save_data, "_current_dir", current)

    response = client.get(_BASE + "/results/42", headers=_AUTH)
    assert response.status_code == 200
    observed = response.json()
    original = client.get("/data/tasks/state", params={"record_id": 42}).json()["gcode"]["alg_result"]
    source = original["defectResult"]
    assert observed == {
        "record_id": 42,
        "source": "record_archive",
        "particle_count": source["lzNum"],
        "particle_area_mm2": source["lzAreaTotalMM"],
        "max_particle_height_mm": source["lzHeightMax"],
    }

    missing = client.get(_BASE + "/results/43", headers=_AUTH)
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "grinding_result_unavailable"
    assert not (offline_db / "43").exists()
    assert client.get("/data/tasks/state", params={"record_id": 43}).json()["gcode"]["alg_result"] == current_result

    empty = offline_db / "44"
    empty.mkdir()
    (empty / "alg_result.json").write_text("{", encoding="utf-8")
    assert client.get(_BASE + "/results/44", headers=_AUTH).status_code == 404
    (empty / "alg_result.json").write_text(json.dumps(current_result), encoding="utf-8")
    response = client.get(_BASE + "/results/44", headers=_AUTH)
    assert response.status_code == 200
    assert response.json()["particle_count"] == 71
    assert response.json()["particle_area_mm2"] == 0
    assert response.json()["max_particle_height_mm"] is None
    assert client.get(_BASE + "/results/0", headers=_AUTH).status_code == 422


def test_monitor_openapi_only_declares_two_get_operations(monitor):
    client, _ = monitor
    schema = client.get("/openapi.json").json()
    paths = {path: operations for path, operations in schema["paths"].items() if path.startswith(_BASE)}
    assert set(paths) == {_BASE + "/status", _BASE + "/results/{record_id}"}
    for path, operations in paths.items():
        assert list(operations) == ["get"], path
        assert operations["get"]["security"] == [{"GrindingMonitorToken": []}]
    assert schema["components"]["securitySchemes"]["GrindingMonitorToken"]["scheme"] == "bearer"


def test_independent_monitor_after_original_hmi_closes(tmp_path, sqlite_engine):
    with Session(sqlite_engine) as db:
        db.add(WorkpieceTable(id=1, w_workpiece_id="OFFLINE-HMI-42", w_workpiece_type="TEST"))
        db.add(RecordTable(id=42, workpiece_id=1))
        db.commit()

    with ExitStack() as processes, requests.Session() as session:
        session.trust_env = False
        api_socket = processes.enter_context(socket.socket())
        simulator_socket = processes.enter_context(socket.socket())
        disabled_control = processes.enter_context(socket.socket())
        for endpoint_socket in (api_socket, simulator_socket, disabled_control):
            endpoint_socket.bind(("127.0.0.1", 0))
        api_port = api_socket.getsockname()[1]
        control_port = simulator_socket.getsockname()[1]
        blocked_port = disabled_control.getsockname()[1]
        api_socket.close()
        simulator_socket.close()
        _run_hmi_monitor_lifecycle(
            tmp_path, sqlite_engine, processes, session, api_port, control_port, blocked_port
        )


def _write_hmi_replay_assets(current: Path, archive: Path, calibration: Path) -> None:
    import cv2
    import numpy as np

    current.mkdir()
    width, height = 32, 24
    image = np.full((height, width, 3), (94, 65, 40), dtype=np.uint8)
    assert cv2.imwrite(str(current / "src_IMG_Color.png"), image)
    y, x = np.indices((height, width), dtype=np.float32)
    for folder in (current, archive):
        for axis, values in (("X", x), ("Y", y), ("Z", np.zeros_like(x))):
            assert cv2.imwrite(str(folder / f"src_IMG_PointCloud_{axis}.tif"), values)

    group = calibration / "default"
    group.mkdir(parents=True)
    (group / "src_IMG_Color.xml").write_text(
        f"<annotation><size><width>{width}</width><height>{height}</height></size></annotation>",
        encoding="utf-8",
    )


def _run_hmi_monitor_lifecycle(tmp_path, sqlite_engine, processes, session, api_port, control_port, blocked_port):
    base = f"http://127.0.0.1:{api_port}"
    data = tmp_path / "data"
    archive = data / "record" / "42"
    archive.mkdir(parents=True)
    result_path = archive / "alg_result.json"
    copyfile(_HISTORICAL, result_path)
    original_bytes = result_path.read_bytes()
    fixture = json.loads(_HISTORICAL.read_text(encoding="utf-8"))["defectResult"]
    calibration = tmp_path / "calibration"
    _write_hmi_replay_assets(data / "current", archive, calibration)
    env = {
        **os.environ,
        "COPPER_DATA_MODE": "http",
        "COPPER_APP_HOST": "127.0.0.1",
        "COPPER_APP_PORT": str(api_port),
        "COPPER_LOG_LEVEL": "info",
        "COPPER_HTTP_BRIDGE_BASE": f"{base}/bridge",
        "COPPER_HTTP_CONTROL": f"http://127.0.0.1:{blocked_port}/control",
        "COPPER_HTTP_STATUS_TIMEOUT": "1.5",
        "COPPER_MONITOR_READ_TOKEN": secrets.token_urlsafe(32),
        "COPPER_CALIBRATION_DIR": str(calibration),
        "COPPER_SAVE_DATA_ROOT": str(data),
        "COPPER_ALG_RESULT_PATH": str(result_path),
        "DATABASE_URL": str(sqlite_engine.url),
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
    }

    def start_module(name: str, *args: str) -> subprocess.Popen:
        receipt = processes.enter_context((tmp_path / f"{name}.log").open("a", encoding="utf-8"))
        process = subprocess.Popen(
            [sys.executable, "-m", name, *args], cwd=_ROOT, env=env,
            stdout=receipt, stderr=subprocess.STDOUT,
        )
        processes.callback(_stop_process, process)
        return process

    def start_simulator(label: str) -> subprocess.Popen:
        return start_module(
            "app.controller.http_sim", "--disable-db", "--interval", "0.2",
            "--http-control", f"http://127.0.0.1:{control_port}/control", "--label", label,
        )

    api = start_module("app.server.run_api")
    _wait_for(session, api, f"{base}/health", {"status": "ok"})
    assert session.get(base + _BASE + "/status", timeout=5).status_code == 401
    _wait_for(session, api, f"{base}/status", {"state": "UNKNOWN", "telemetry_status": "unavailable"})
    controller = start_simulator("hmi-lifecycle")
    _wait_for(session, controller, f"{base}/status", {"state": "IDLE", "label": "hmi-lifecycle"})
    print(f"API pid={api.pid} base={base}; offline controller pid={controller.pid}", flush=True)

    ui_env = {
        **env,
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
        "PYTHONPATH": str(_ROOT),
    }
    ui_env.pop("COPPER_MONITOR_READ_TOKEN")
    ui_log = tmp_path / "original-hmi.log"
    ui_command = [
        sys.executable, str(_ROOT / "tests" / "grinding_hmi_probe.py"),
        "--port", str(api_port), "--record-id", "42", "--output", str(tmp_path),
    ]
    print("HMI:", *ui_command, flush=True)
    with ui_log.open("w", encoding="utf-8") as output:
        ui = subprocess.run(ui_command, cwd=_ROOT, env=ui_env, stdout=output, stderr=subprocess.STDOUT, timeout=90)
    recorded = ui_log.read_text(encoding="utf-8")
    assert ui.returncode == 0, recorded
    events = [json.loads(line) for line in recorded.splitlines() if line.startswith('{"event": ')]
    assert {item["event"] for item in events} == {
        "ui_opened", "ui_observed", "last_window_closed", "ui_closed", "qt_event_loop_exiting",
    }
    assert len({item["pid"] for item in events}) == 1
    observed = next(item for item in events if item["event"] == "ui_observed")
    closed = next(item for item in events if item["event"] == "ui_closed")
    assert closed["visible"] is False and observed["base_url"] == base
    assert events.index(observed) < events.index(closed)
    assert observed["status"]["label"] == "hmi-lifecycle"
    assert observed["result"] == {
        "record_id": 42,
        "particle_count": fixture["lzNum"],
        "particle_area_mm2": fixture["lzAreaTotalMM"],
        "max_particle_height_mm": fixture["lzHeightMax"],
    }
    assert api.poll() is None and controller.poll() is None
    print(f"HMI pid={closed['pid']} closed and exited 0; observed {observed['displayed']}", flush=True)

    receipt = processes.enter_context((tmp_path / "consumer-stderr.log").open("w", encoding="utf-8"))
    command = [
        sys.executable, str(_ROOT / "scripts" / "grinding_monitor.py"),
        "--base-url", base, "--record-id", "42", "--watch", "0.2",
    ]
    print("Consumer after HMI exit:", *command, flush=True)
    consumer = subprocess.Popen(command, cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=receipt, text=True)
    processes.callback(_stop_process, consumer)
    assert consumer.stdout is not None
    lines: Queue[str] = Queue()

    def read_consumer_output() -> None:
        with consumer.stdout, (tmp_path / "consumer.jsonl").open("w", encoding="utf-8") as output:
            for line in consumer.stdout:
                output.write(line)
                output.flush()
                lines.put(line)
        lines.put("")

    Thread(target=read_consumer_output, daemon=True).start()

    def expect(state: str, freshness: str) -> None:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            line = lines.get(timeout=max(0, deadline - time.monotonic()))
            assert line, "Independent monitor exited before producing the requested status"
            payload = json.loads(line)
            status = payload["status"]
            if (status["state"], status["telemetry_status"]) != (state, freshness):
                continue
            assert payload["result"] == {"source": "record_archive", **observed["result"]}
            legacy = session.get(f"{base}/status", timeout=5).json()
            assert (legacy["state"], legacy["telemetry_status"]) == (state, freshness)
            if freshness == "fresh":
                for key in ("source", "state", "position", "spindle_rpm", "spindle_torque"):
                    assert status[key] == legacy[key] == observed["status"][key]
                assert status["spindle_rpm"] == status["spindle_torque"] == 0
            else:
                assert status["position"] == {} and status["spindle_rpm"] is None
            print(f"Monitor pid={consumer.pid} API pid={api.pid} {state}/{freshness} "
                  f"record=42 particles={payload['result']['particle_count']}", flush=True)
            return
        pytest.fail(f"Monitor did not report {state}/{freshness}")

    expect("IDLE", "fresh")
    assert session.get(f"{base}/status", timeout=5).json()["label"] == "hmi-lifecycle"
    cutting = session.get(f"{base}/cutting", timeout=5).json()
    assert cutting["feed_rate"] == cutting["torque"] == cutting["removal_current"] == 0
    _stop_process(controller)
    expect("OFFLINE", "stale")
    start_simulator("hmi-lifecycle-recovered")
    expect("IDLE", "fresh")
    assert api.poll() is None and result_path.read_bytes() == original_bytes
    with Session(sqlite_engine) as db:
        assert db.scalar(select(func.count()).select_from(HardwareTaskQueue)) == 0
    access = (tmp_path / "app.server.run_api.log").read_text(encoding="utf-8")
    assert '"POST /control' not in access
    assert 'GET /data/tasks/state' in access and f'GET {_BASE}/results/42' in access
    print("No control request or queued task; idle cutting and spindle outputs remained zero.", flush=True)
