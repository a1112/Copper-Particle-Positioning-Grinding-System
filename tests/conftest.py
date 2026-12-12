from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import BigInteger, DefaultClause, Integer, MetaData, String, create_engine, text
from sqlalchemy.dialects.mysql import INTEGER, TINYINT
from sqlalchemy.engine import Engine, URL


def pytest_configure(config: pytest.Config) -> None:
    # Some tests import app.db at collection time, which opens its configured DB.
    data_dir = TemporaryDirectory(prefix="copper-pytest-")
    environment = pytest.MonkeyPatch()
    config.add_cleanup(data_dir.cleanup)
    config.add_cleanup(environment.undo)
    environment.setenv("DATABASE_URL", "sqlite://")
    environment.setenv("COPPER_DATA_MODE", "sim")
    environment.setenv("COPPER_SAVE_DATA_ROOT", data_dir.name)
    environment.setenv("COPPER_ALG_RESULT_PATH", str(Path(data_dir.name) / "alg_result.json"))


@pytest.fixture()
def sqlite_engine(tmp_path: Path) -> Iterator[Engine]:
    from app.db.models import MzPoliShineDB as models
    from app.db.models.param_settings import ParamSettings

    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "test.sqlite")))
    metadata = MetaData()
    for model in (
        models.AlarmTable,
        models.CuttingStatusTable,
        models.HardwareTaskQueue,
        models.RecordTable,
        models.StatusTable,
        models.ToolRecord,
        models.WorkpieceTable,
        ParamSettings,
    ):
        table = model.__table__.to_metadata(metadata)
        for index in table.indexes:
            index.name = f"{table.name}_{index.name}"
        for column in table.columns:
            if isinstance(column.type, (INTEGER, TINYINT)) or (
                column.primary_key and isinstance(column.type, BigInteger)
            ):
                column.type = Integer()
            if isinstance(column.type, String) and column.type.collation:
                column.type = column.type.copy()
                column.type.collation = None
            default = column.server_default
            if default is not None and str(default.arg) == "CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP":
                column.server_default = DefaultClause(text("CURRENT_TIMESTAMP"))
    try:
        metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def app_and_ws(tmp_path_factory: pytest.TempPathFactory) -> tuple[FastAPI, ModuleType]:
    from app import config
    from app.devices.sim.motion_sim import MotionSim
    from app.server.api.ws import ws_status
    from app.server.run_api import _bootstrap_api_modules, app

    with pytest.MonkeyPatch.context() as paths:
        paths.setattr(config, "CALIBRATION_DIR", tmp_path_factory.mktemp("calibration"))
        _bootstrap_api_modules(log=None, orch=None, motion=MotionSim())
    return app, ws_status


@pytest.fixture()
def offline_db(sqlite_engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from app.common import save_data
    from app.db import SessionLocal

    records_dir = tmp_path / "records"
    monkeypatch.setattr(SessionLocal, "kw", {**SessionLocal.kw, "bind": sqlite_engine})
    monkeypatch.setattr(save_data, "_records_root", records_dir)
    return records_dir


@pytest.fixture()
def client(app_and_ws: tuple[FastAPI, ModuleType], offline_db: Path) -> Iterator[TestClient]:
    app, _ = app_and_ws

    async def app_with_websocket_deadline(scope, receive, send):
        if scope["type"] != "websocket":
            await app(scope, receive, send)
            return
        with anyio.move_on_after(10) as deadline:
            await app(scope, receive, send)
        if deadline.cancel_called:
            await send({"type": "websocket.close", "code": 1011, "reason": "Test stream timed out"})

    with TestClient(app_with_websocket_deadline) as client:
        yield client


@pytest.fixture()
def controller_proxy(monkeypatch: pytest.MonkeyPatch):
    from types import SimpleNamespace

    from app.controller.httpbridge.service import HttpControllerService
    from app.server.httpbridge.client import HttpControlClient

    service = HttpControllerService(
        base_url="http://bridge.test/bridge", control_host="127.0.0.1", control_port=0
    )
    control_client = HttpControlClient(endpoint="http://controller.test/control")

    with TestClient(service._server._app) as controller:
        def forward(method, url, *, json, params, timeout):
            return controller.request(method, "/control", json=json, params=params)

        monkeypatch.setattr(control_client, "_ensure_session", lambda: SimpleNamespace(request=forward))
        yield service, control_client


@pytest.fixture()
def bridge_log_buffer(monkeypatch: pytest.MonkeyPatch):
    from collections import deque

    from app.server.data import context
    from app.server.httpbridge import routes
    from app.server.httpbridge.store import HttpDataStore
    from app.server.utils import logs

    buffer = deque(maxlen=2000)
    monkeypatch.setattr(logs, "_BUFFER", buffer)
    monkeypatch.setattr(routes, "_STORE", HttpDataStore())
    monkeypatch.setattr(context, "_backend", None)
    return buffer
