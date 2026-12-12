from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import sessionmaker

from app.controller.http_common import ControllerState, TaskQueueWriter
from app.controller.http_common.control import create_control_handler
from app.controller.http_common.state import SimulatedControllerState
from app.server.api.ws.code_bus import bus
from app.server.business.http import HttpBusinessService
from app.server.data import context
from app.server.httpbridge import routes as bridge_routes
from app.server.httpbridge.store import HttpDataStore
from app.db import SessionLocal
from app.db.models.hardware_task_queue import HardwareTaskQueue
from app.db.models.record_table import RecordTable
from app.db.models.tool_record import ToolRecord
from app.db.models.workpiece_table import WorkpieceTable
from app.common.task_actions import PARAM_UPDATE_ACTION, friendly_action_name, friendly_action_type, normalise_action
from app.common.tasks import TaskStatus


_SAMPLE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGOQCJ0OAAGNAQUUYsiaAAAAAElFTkSuQmCC"
)


def test_root_docs_hint(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.json() == {"docs": "/docs", "openapi": "/openapi.json"}
    assert client.get(r.json()["docs"]).status_code == 200


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_image_png(client):
    r = client.get("/image.png")
    assert r.status_code == 200
    assert r.headers.get("content-type") == "image/png"
    assert len(r.content) > 0


def test_list_test_images(client):
    r = client.get("/test/images")
    assert r.status_code == 200
    data = r.json()
    assert "files" in data
    assert isinstance(data["files"], list)
    # Should include at least one known example asset
    assert any(
        name.endswith("1_IMG_Texture_8Bit.png") or name.endswith("2_IMG_Texture_8Bit.png")
        for name in data["files"]
    )


def test_preview_explicit_test_image(client, tmp_path, monkeypatch):
    from app.server.api.api import api_test

    (tmp_path / "chosen sample.png").write_bytes(_SAMPLE_PNG)
    (tmp_path / "catalog-notes.txt").write_text("fixture notes")
    (tmp_path / "directory.png").mkdir()
    monkeypatch.setattr(api_test, "_TEST_IMAGE_DIR", tmp_path)

    catalog = client.get("/test/images")
    assert catalog.json() == {"files": ["chosen sample.png"]}
    selected = client.get("/test/images/chosen%20sample.png")
    assert selected.status_code == 200
    assert selected.headers["content-type"] == "image/png"
    assert selected.content == _SAMPLE_PNG
    for name in ("unknown.png", "catalog-notes.txt", "directory.png"):
        assert client.get(f"/test/images/{name}").status_code == 404


@pytest.mark.xfail(
    strict=True, raises=AssertionError, reason="The server has no default test image contract"
)
def test_load_default_image(client):
    r = client.post("/test/load_default")
    assert r.status_code == 200
    assert r.json().get("ok") is True


def test_current_image_preview(client, tmp_path, monkeypatch):
    from app.server.api.api import api_image

    (tmp_path / "src_IMG_Color.png").write_bytes(_SAMPLE_PNG)
    monkeypatch.setattr(api_image, "IMAGE_BASE_DIR", tmp_path)
    r = client.get("/image/test", params={"type": "color", "variant": "src"})
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content == _SAMPLE_PNG


def test_motion_actions_from_control_route(client, sqlite_engine, controller_proxy, monkeypatch):
    controller, control_client = controller_proxy
    writer = TaskQueueWriter(sessionmaker(bind=sqlite_engine), engine=sqlite_engine)
    monkeypatch.setattr(context, "_backend", HttpBusinessService(HttpDataStore(), control_client))
    actions = {"motion.home": 6, "motion.set_work_origin": 7}

    simulated_state = SimulatedControllerState(program_lines=[])
    handler = create_control_handler(simulated_state, None, device_id="SIM-01")
    controller.register_control_handler(lambda action, params: handler(action, params))
    for action in actions:
        response = client.post("/control", json={"action": action, "params": {}})
        assert response.status_code == 500
        payload = response.json()
        assert payload["ok"] is False
        assert payload["details"]["code"] == "unsupported_action"
        assert payload["details"]["source"] == "http_sim"

    queue_state = ControllerState(program_lines=[])
    handler = create_control_handler(queue_state, writer, device_id="TEST-01")
    task_ids = []
    for action in actions:
        response = client.post("/control", json={"action": action, "params": {}})
        assert response.status_code == 200
        assert response.json()["ok"] is True
        details = response.json()["details"]
        assert details["code"] == "queued" and details["source"] == "hardware_queue"
        task_ids.append(details["task_id"])

    with SessionLocal() as session:
        rows = session.scalars(select(HardwareTaskQueue).order_by(HardwareTaskQueue.id)).all()
        assert [row.id for row in rows] == task_ids
        assert {row.task_params["action"]: row.task_type for row in rows} == actions
        assert all(row.status == int(TaskStatus.PENDING) for row in rows)

    for path in ("/motion/home", "/motion/set_work_origin"):
        assert client.post(path).status_code == 404


def test_config_settings_bundle(client):
    r = client.get("/config/settings")
    assert r.status_code == 200
    data = r.json()
    assert "categories" in data
    categories = data["categories"]
    assert {"general", "process", "algorithm"}.issubset(categories.keys())
    auto_categories = categories.get("by_auto", {})
    assert isinstance(auto_categories, dict)
    assert "process" in auto_categories
    sample = auto_categories["process"]
    assert sample["id"] == "process"
    assert [group["id"] for group in sample["groups"]] == ["motion", "spindle"]
    algorithm = categories["algorithm"]
    assert "pre_process" in algorithm
    assert "defect" in algorithm
    assert "tools" in data and isinstance(data["tools"], list)


def test_settings_parameters_roundtrip(client):
    r = client.get("/settings/parameters")
    assert r.status_code == 200
    payload = r.json()
    categories = payload.get("categories", {})
    assert {"general", "process", "algorithm"}.issubset(categories.keys())
    assert isinstance(categories.get("by_auto", {}), dict)
    auto_categories = categories.get("by_auto", {})
    sample_auto = auto_categories["process"]
    assert sample_auto["values"]["spindle"]["feedRate"] == 0.0
    assert categories["general"]["camera"]["profile"] == "sim"
    assert categories["process"]["motion"]["feed_speed"] == 0.0
    assert "pre_process" in categories["algorithm"]

    new_algorithm = {
        "pre_process": {
            "plane_distance": {
                "enabled": True,
                "sample_distance": 4.5,
                "angle_threshold": 1.1,
                "distance_threshold": 7.0,
                "plane_distance_min": 1.5,
                "plane_distance_max": 50.0,
            }
        },
        "defect": {"normal_threshold": 0.25},
    }
    r = client.put("/settings/parameters/algorithm", json=new_algorithm)
    assert r.status_code == 200
    updated = r.json().get("payload", {})
    assert updated["pre_process"]["plane_distance"]["enabled"] is True
    assert updated["defect"]["normal_threshold"] == 0.25

    with SessionLocal() as session:
        tasks = session.query(HardwareTaskQueue).order_by(HardwareTaskQueue.id.asc()).all()
        assert len(tasks) == 1
        task = tasks[-1]
        params = task.task_params or {}
        assert task.task_name == friendly_action_name(PARAM_UPDATE_ACTION)
        assert task.task_type == friendly_action_type(PARAM_UPDATE_ACTION)
        assert params.get("action_key") == normalise_action(PARAM_UPDATE_ACTION)
        assert params.get("params", {}).get("category") == "algorithm"
        assert task.status == int(TaskStatus.PENDING)

    r = client.get("/settings/parameters/algorithm")
    assert r.status_code == 200
    fetched = r.json().get("payload", {})
    assert fetched["pre_process"]["plane_distance"]["distance_threshold"] == 7.0

    r = client.get("/settings/parameters/algorithm/export")
    assert r.status_code == 200
    exported = r.json().get("content", "")
    assert "plane_distance_max: 50.0" in exported

    yaml_text = "\n".join(
        [
            "pre_process:",
            "  plane_distance:",
            "    enabled: false",
            "    distance_threshold: 5.5",
        ]
    )
    r = client.post("/settings/parameters/algorithm/import", json={"content": yaml_text})
    assert r.status_code == 200
    imported = r.json().get("payload", {})
    assert imported["pre_process"]["plane_distance"]["enabled"] is False
    assert imported["pre_process"]["plane_distance"]["distance_threshold"] == 5.5

    with SessionLocal() as session:
        tasks = session.query(HardwareTaskQueue).order_by(HardwareTaskQueue.id.asc()).all()
        assert len(tasks) == 2
        assert tasks[-1].task_params.get("params", {}).get("category") == "algorithm"

    r = client.post("/settings/parameters/algorithm/import", json={"content": 123})
    assert r.status_code == 400

    r = client.get("/settings/parameters/unknown")
    assert r.status_code == 404


@pytest.mark.parametrize("operation", ["save", "import"])
def test_settings_write_rolls_back_when_queue_rejects(app_and_ws, offline_db, sqlite_engine, operation):
    with sqlite_engine.begin() as db:
        db.execute(text("""
            CREATE TRIGGER reject_param_task BEFORE INSERT ON hardware_task_queue
            BEGIN
                SELECT RAISE(ABORT, 'test queue unavailable');
            END
        """))

    with TestClient(app_and_ws[0], raise_server_exceptions=False) as client:
        path = "/settings/parameters/algorithm"
        baseline = client.get(path).json()["payload"]
        if operation == "save":
            write = client.put
            endpoint, payload = path, {"defect": {"normal_threshold": 0.5}}
        else:
            write = client.post
            endpoint, payload = f"{path}/import", {"content": "defect:\n  normal_threshold: 0.5"}
        assert write(endpoint, json=payload).status_code == 500
        assert client.get(path).json()["payload"] == baseline

        with sqlite_engine.begin() as db:
            db.execute(text("DROP TRIGGER reject_param_task"))

        assert write(endpoint, json=payload).status_code == 200
        assert client.get(path).json()["payload"] == {"defect": {"normal_threshold": 0.5}}

    with SessionLocal() as session:
        task = session.scalars(select(HardwareTaskQueue)).one()
        assert task.task_params["params"]["category"] == "algorithm"
        assert task.status == int(TaskStatus.PENDING)


def test_settings_tools_crud(client):
    r = client.get("/settings/tools")
    assert r.status_code == 200
    assert isinstance(r.json().get("tools"), list)

    payload = {
        "tools": [
            {
                "model": "D40",
                "diameter_mm": 40.0,
                "length_mm": 120.0,
                "usage_minutes": 0,
                "service_life_minutes": 600,
                "status": 0,
            }
        ]
    }
    r = client.put("/settings/tools", json=payload)
    assert r.status_code == 200
    tools = r.json().get("tools", [])
    assert len(tools) == 1
    tool_id = tools[0]["id"]
    assert tools[0]["model"] == "D40"

    update_payload = {
        "tools": [
            {
                "id": tool_id,
                "model": "D40",
                "diameter_mm": 40.0,
                "length_mm": 120.0,
                "usage_minutes": 30,
                "service_life_minutes": 600,
                "status": 1,
            },
            {
                "model": "D20",
                "diameter_mm": 20.0,
                "length_mm": 80.0,
                "usage_minutes": 0,
                "service_life_minutes": 400,
                "status": 0,
            },
        ]
    }
    r = client.put("/settings/tools", json=update_payload)
    assert r.status_code == 200
    updated_tools = {item["model"]: item for item in r.json().get("tools", [])}
    assert updated_tools["D40"]["usage_minutes"] == 30
    assert updated_tools["D40"]["status"] == 1
    assert "D20" in updated_tools

    r = client.put("/settings/tools", json={"tools": "invalid"})
    assert r.status_code == 400


def test_tool_list_endpoint(client):
    with SessionLocal.begin() as session:
        session.add(ToolRecord(model="D40", diameter_mm=40, length_mm=120))

    r = client.get("/toolList")
    assert r.status_code == 200
    [tool] = r.json()
    assert (tool["model"], tool["diameter_mm"]) == ("D40", 40.0)


def test_bridge_controller_program(client, monkeypatch):
    store = HttpDataStore()
    monkeypatch.setattr(bridge_routes, "_STORE", store)

    payload = {
        "program": ["%", "M30"],
        "program_state": {"state": "IDLE", "current": 1},
    }
    r = client.post("/bridge/controller", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data.get("ok") is True
    assert data.get("lines") == 2
    assert store.get_program() == payload["program"]
    assert store.get_program_state().get("state") == "IDLE"
    assert bus.latest_program() == payload["program"]

    # Clear program to avoid leaking state into other tests
    client.post("/bridge/controller", json={"program": []})


def test_capture_endpoint_creates_record(client, offline_db):
    r = client.post("/capture", json={"note": "pytest"})
    assert r.status_code == 200
    data = r.json()
    assert data.get("ok") is True
    record_id = data.get("record_id")
    assert isinstance(record_id, int) and record_id > 0
    assert data.get("record", {}).get("id") == record_id
    assert (offline_db / str(record_id)).is_dir()

    with SessionLocal() as session:
        queue_count = session.execute(
            select(func.count()).select_from(HardwareTaskQueue)
        ).scalar_one()
        assert queue_count == 0
        record = session.get(RecordTable, record_id)
        assert record is not None


def test_task_state_command_filter_by_record(client):
    with SessionLocal() as session:
        workpiece = WorkpieceTable(
            id=1,
            w_workpiece_id="WP-FILTER",
            w_workpiece_type="TEST",
            w_material="Copper",
            w_dimensions="10x10x1",
            w_surface_requirement="Test",
        )
        session.add(workpiece)
        session.flush()

        record1 = RecordTable(id=1, workpiece_id=workpiece.id)
        record2 = RecordTable(id=2, workpiece_id=workpiece.id)
        session.add_all([record1, record2])
        session.flush()

        start_type = friendly_action_type("start")
        stop_type = friendly_action_type("stop")
        task1 = HardwareTaskQueue(
            id=1001,
            task_name=friendly_action_name("start"),
            task_type=start_type,
            device_id=1,
            record_id=record1.id,
            task_params={
                "action": "start",
                "action_key": normalise_action("start"),
            },
            status=0,
        )
        task2 = HardwareTaskQueue(
            id=1002,
            task_name=friendly_action_name("stop"),
            task_type=stop_type,
            device_id=1,
            record_id=record2.id,
            task_params={
                "action": "stop",
                "action_key": normalise_action("stop"),
            },
            status=0,
        )
        session.add_all([task1, task2])
        session.commit()

    r = client.get("/data/tasks/state?record_id=1")
    assert r.status_code == 200
    data = r.json()
    commands = data.get("command_list", [])
    assert len(commands) == 1
    assert (commands[0]["id"], commands[0]["record_id"]) == (1001, 1)
    assert data.get("command_record_id") == 1
    other = client.get("/data/tasks/state?record_id=2")
    assert other.status_code == 200
    assert [task["id"] for task in other.json()["command_list"]] == [1002]

