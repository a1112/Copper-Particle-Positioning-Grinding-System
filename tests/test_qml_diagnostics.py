from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import time
from pathlib import Path
from threading import Thread

import anyio
import pytest
import requests
import uvicorn
from PySide6.QtCore import QLibraryInfo, QObject, QPoint, QPointF, QResource, QSettings, Qt, QUrl
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from starlette.responses import JSONResponse

from app.ui.src.highlighter import HighlighterBridge
from app.ui.src.localization import LocalizationManager

_UI = Path(__file__).resolve().parents[1] / "app" / "ui"


@pytest.fixture()
def diagnostic_server(app_and_ws, offline_db, bridge_log_buffer, tmp_path, monkeypatch):
    from app.server.api.api import api_image, api_test

    samples = tmp_path / "samples"
    samples.mkdir()
    current = tmp_path / "current"
    current.mkdir()
    for name, color in (("first sample.png", "#334b80"), ("second sample.png", "#67af80")):
        image = QImage(300, 180, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        assert image.save(str(samples / name))
    (current / "src_IMG_Color.png").write_bytes((samples / "first sample.png").read_bytes())
    monkeypatch.setattr(api_test, "_TEST_IMAGE_DIR", samples)
    monkeypatch.setattr(api_image, "IMAGE_BASE_DIR", current)
    api, _ = app_and_ws
    failures: dict[str, int] = {}
    called: list[tuple[str, str]] = []
    workspace_fixtures = {
        "/vision/calibration": {"image": {"width": 300, "height": 180}, "fixtures": []},
        "/vision/pointcloud/lookup": {"pixel": {"x": 150, "y": 90}, "distance": 0},
    }

    async def simulate_failures(scope, receive, send):
        if scope["type"] == "websocket":
            inbox = asyncio.Queue()
            async with anyio.create_task_group() as tasks:
                async def relay_client_messages():
                    while True:
                        event = await receive()
                        if event["type"] == "websocket.disconnect":
                            tasks.cancel_scope.cancel()
                            return
                        inbox.put_nowait(event)

                tasks.start_soon(relay_client_messages)
                await api(scope, inbox.get, send)
                tasks.cancel_scope.cancel()
            return
        if scope["type"] == "http":
            path = scope["path"]
            called.append((scope["method"], path))
            if path in failures:
                await JSONResponse({"detail": "offline fixture"}, status_code=failures[path])(
                    scope, receive, send
                )
                return
            if path in workspace_fixtures:
                await JSONResponse(workspace_fixtures[path])(scope, receive, send)
                return
        await api(scope, receive, send)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            simulate_failures, log_level="error", access_log=False, timeout_graceful_shutdown=2
        ))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            yield port, failures, called
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            assert not thread.is_alive()


@pytest.fixture()
def diagnostic_window(diagnostic_server, tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("QT_QUICK_BACKEND", "software")
    app = QGuiApplication([])
    app.setOrganizationName("CopperDiagnosticTest")
    app.setApplicationName("UI")
    app.setQuitOnLastWindowClosed(False)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    settings = QSettings()
    settings.setValue("apiHost", "127.0.0.1")
    settings.setValue("apiPort", diagnostic_server[0])
    settings.sync()

    rcc = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.LibraryExecutablesPath))
    rcc = rcc / ("rcc.exe" if os.name == "nt" else "rcc")
    resource = tmp_path / "resource.rcc"
    if rcc.is_file():
        subprocess.run([str(rcc), "-binary", str(_UI / "resource.qrc"), "-o", str(resource)],
                       check=True, timeout=10, capture_output=True)
        assert QResource.registerResource(str(resource))
    engine = QQmlApplicationEngine()
    highlighter = HighlighterBridge()
    i18n = LocalizationManager(_UI / "i18n", "zh_CN")
    engine.rootContext().setContextProperty("pyHighlighter", highlighter)
    engine.rootContext().setContextProperty("i18n", i18n)
    engine.load(QUrl.fromLocalFile(str(_UI / "qml" / "main.qml")))
    assert engine.rootObjects(), "Main QML did not load"
    window = engine.rootObjects()[0]
    assert isinstance(window, QQuickWindow)
    window.showNormal()
    window.resize(1320, 820)
    try:
        yield window
    finally:
        window.close()
        del window, engine
        if resource.exists():
            QResource.unregisterResource(str(resource))
        app.quit()


def _wait_for(match, failure: str):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        value = match()
        if value:
            return value
        QTest.qWait(30)
    pytest.fail(failure)


def _visible_item(window: QQuickWindow, text: str, *, button: bool = False):
    items = [window.contentItem()]
    while items:
        item = items.pop()
        if item.isVisible() and item.property("text") == text:
            if not button or item.inherits("QQuickAbstractButton"):
                return item
        items.extend(item.childItems())
    return None


def _button(window: QQuickWindow, text: str) -> QQuickItem:
    return _wait_for(lambda: _visible_item(window, text, button=True), f"Button {text} is not visible")


def _click(button: QQuickItem) -> None:
    assert button.isVisible() and button.width() > 0 and button.height() > 0
    center = button.mapToScene(QPointF(button.width() / 2, button.height() / 2)).toPoint()
    QTest.mouseClick(button.window(), Qt.MouseButton.LeftButton, pos=center)


def test_diagnostic_menu_and_log_controls(
    diagnostic_window, diagnostic_server, bridge_log_buffer, tmp_path
):
    window = diagnostic_window
    port, failures, called = diagnostic_server
    with requests.Session() as session:
        session.trust_env = False

        def push_log(message: str) -> None:
            response = session.post(
                f"http://127.0.0.1:{port}/bridge/logs", json={"name": "offline", "msg": message}, timeout=3
            )
            assert response.json() == {"ok": True}
            _wait_for(lambda: _visible_item(window, message), f"Log view did not receive {message}")

        push_log("Offline log before local clear")
        server_clear = _button(window, "清空服务器")
        local_clear = _button(window, "清空本地")
        assert not server_clear.isEnabled()
        assert _visible_item(window, "服务器日志暂不支持清空")
        _click(server_clear)
        assert _visible_item(window, "Offline log before local clear")
        _click(local_clear)
        QTest.mouseMove(window, QPoint(2, 2))
        _wait_for(lambda: not _visible_item(window, "Offline log before local clear"),
                  "Local clear left the previous log visible")
        assert [item["msg"] for item in bridge_log_buffer] == ["Offline log before local clear"]
        push_log("Offline log after local clear")
        assert len(bridge_log_buffer) == 2
        assert not any(
            item.property("title") == "请求失败" and item.property("visible")
            for item in window.findChildren(QObject)
        )
        assert window.grabWindow().save(str(tmp_path / "log-controls.png"))
        print("QML local clear kept the server buffer and the subscriber received the next append.")

    menu_button = next(item for item in window.findChildren(QQuickItem) if item.property("tipText") == "主菜单")
    _click(menu_button)
    menu_item = _button(window, "测试图像...")
    _click(menu_item)
    dialog = window.findChild(QObject, "testImagesDialog")
    assert dialog is not None
    sample = "second sample.png"
    sample_button = _button(window, sample)
    default = _button(window, "加载默认")
    preview = _button(window, "预览所选")
    assert not default.isEnabled() and not preview.isEnabled()
    assert _visible_item(window, "服务端暂未提供默认图，请从列表选图。")
    _click(default)
    assert not any(path.startswith("/test/images/") for _, path in called)

    image = dialog.findChild(QQuickItem, "sampleImagePreview")
    assert image is not None
    _click(sample_button)
    assert preview.isEnabled() and image.property("source").isEmpty()
    image_path = f"/test/images/{sample}"
    failures[image_path] = 404
    _click(preview)
    _wait_for(lambda: _visible_item(window, "无法预览这张图片，请重试或选择其他图片。"),
              "Missing preview did not display an inline error")
    del failures[image_path]
    _click(preview)
    _wait_for(lambda: image.property("paintedWidth") > 0, "Explicit sample retry did not render")
    assert [path for method, path in called if method == "GET" and path.startswith("/test/images/")] == [
        image_path, image_path
    ]
    assert window.grabWindow().save(str(tmp_path / "selected-image.png"))
    print("QML test-image menu required explicit selection, showed a preview 404, and rendered the retry.")

    failures["/test/images"] = 503
    _click(_button(window, "刷新列表"))
    _wait_for(lambda: _visible_item(window, "无法读取样本列表（HTTP 503），请重试。"),
              "Catalog failure did not display an inline error")
    assert image.property("source").isEmpty() and not preview.isEnabled()
    assert _visible_item(window, "服务端暂未提供默认图。")
    assert not _visible_item(window, "请从列表选择图片，再点击“预览所选”。")
    assert window.grabWindow().save(str(tmp_path / "image-catalog-error.png"))
    _click(_button(window, "关闭"))
    assert not ({"/test/log", "/test/log/clear", "/test/load_default", "/test/load_image"} & {
        path for method, path in called if method == "POST"
    })
    print("QML catalog failure left preview unavailable and sent no legacy POST requests.")
