"""Exercise the original UI-only launcher in an isolated Qt process."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QObject, QResource, QSettings, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtQml import QJSValue, QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow

from app.ui import main as launcher


_UI = Path(launcher.__file__).resolve().parent
_VISIBLE_FIELDS = {"设备运行状态", "流水号", "粒子面积", "粒子最大高度", "粒子数量"}


def _emit(event: str, **values) -> None:
    print(json.dumps({"event": event, "pid": os.getpid(), **values}, ensure_ascii=False), flush=True)


def _setting_path(output: Path, port: int) -> None:
    target = output / "qt-settings"
    QCoreApplication.setOrganizationName("CopperSystem")
    QCoreApplication.setOrganizationDomain("example.local")
    QCoreApplication.setApplicationName("Copper UI")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(target))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.SystemScope, str(target))
    settings = QSettings()
    settings.setValue("apiHost", "127.0.0.1")
    settings.setValue("apiPort", port)
    settings.setValue("language", "zh_CN")
    settings.sync()


def _register_resources(output: Path) -> None:
    executable = "rcc.exe" if os.name == "nt" else "rcc"
    rcc = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.LibraryExecutablesPath)) / executable
    if not rcc.is_file():
        return
    resource = output / "resource.rcc"
    subprocess.run(
        [str(rcc), "-binary", str(_UI / "resource.qrc"), "-o", str(resource)],
        check=True,
        timeout=15,
    )
    if not QResource.registerResource(str(resource)):
        raise RuntimeError("Unable to register the HMI test resource bundle")


def _watch_window(engine: QQmlApplicationEngine, port: int, record_id: int, output: Path) -> None:
    roots = engine.rootObjects()
    if not roots or not isinstance(roots[0], QQuickWindow):
        raise RuntimeError("The original QML main window did not load")
    window = roots[0]
    window.showNormal()
    window.resize(1320, 820)

    app = QGuiApplication.instance()
    app.lastWindowClosed.connect(lambda: _emit("last_window_closed"))
    app.aboutToQuit.connect(lambda: _emit("qt_event_loop_exiting"))
    expected_base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 14
    opened = False
    timer = QTimer(engine)
    last_seen = {}

    def observe() -> None:
        nonlocal opened
        try:
            if time.monotonic() >= deadline:
                raise AssertionError(f"Original HMI did not display the simulated record and status: {last_seen}")
            if not window.isVisible() or not window.isExposed():
                return
            if not opened:
                opened = True
                _emit("ui_opened", title=window.title(), base_url=expected_base)

            items = []
            pending = list(window.contentItem().childItems())
            while pending:
                item = pending.pop()
                if item.isVisible():
                    items.append(item)
                    pending.extend(item.childItems())
            displayed = {
                item.property("titleText"): item.property("valueText")
                for item in items
                if item.property("titleText") in _VISIBLE_FIELDS
            }
            base_url = next(
                (value for item in items if isinstance(value := item.property("base"), str) and value.startswith("http://")),
                None,
            )
            latency = next(
                (text for item in items if isinstance(text := item.property("text"), str) and text.startswith("延迟:")),
                "",
            )
            drive = next((item for item in items if item.metaObject().className().startswith("DriveInfoView_")), None)
            status = drive.property("status") if drive is not None else {}
            if isinstance(status, QJSValue):
                status = status.toVariant()
            if not isinstance(status, dict):
                status = {}
            statistics = next((item for item in items if item.property("defectParticleCount") is not None), None)
            last_seen.update(displayed=displayed, base_url=base_url, latency=latency, state=status.get("state"))
            if statistics is None or any(displayed.get(key) in (None, "-") for key in _VISIBLE_FIELDS):
                return
            if status.get("telemetry_status") != "fresh" or displayed["流水号"] != str(record_id):
                return
            for dialog in window.findChildren(QObject):
                if dialog.property("title") == "请求失败" and dialog.property("visible"):
                    details = dialog.property("contentItem").property("text")
                    raise AssertionError(f"HMI is covered by a request error: {details}")

            assert base_url == expected_base, f"HMI displays an unexpected API: {base_url}"
            assert status["source"] == "http_sim" and status["state"] == "IDLE"
            assert status["spindle_rpm"] == 0 and status["spindle_torque"] == 0
            assert displayed["设备运行状态"] == status["state"]
            height_row = next(item for item in items if item.property("titleText") == "粒子最大高度")
            title = next(item for item in height_row.childItems() if item.property("text") == "粒子最大高度")
            value = next(item for item in height_row.childItems() if item.property("text") == displayed["粒子最大高度"])
            assert title.property("contentWidth") <= title.width() + 0.5 and not title.property("truncated")
            assert value.property("contentWidth") <= value.width() + 0.5 and not value.property("truncated")
            latency_ms = re.fullmatch(r"延迟:\s+(\d+) ms", latency)
            assert latency_ms is not None and int(latency_ms[1]) < 1500, f"Invalid fresh HMI delay: {latency}"
            result = {
                "record_id": record_id,
                "particle_count": int(statistics.property("defectParticleCount")),
                "particle_area_mm2": statistics.property("defectAreaTotal"),
                "max_particle_height_mm": statistics.property("defectHeightMax"),
            }
            assert window.grabWindow().save(str(output / "original-hmi.png"))
            _emit("ui_observed", base_url=base_url, status=status, result=result, displayed=displayed, delay=latency)
            timer.stop()
            assert window.close() and not window.isVisible(), "Original HMI did not close"
            _emit("ui_closed", visible=window.isVisible())
        except Exception as exc:
            timer.stop()
            window.grabWindow().save(str(output / "hmi-failure.png"))
            traceback.print_exc()
            _emit("ui_probe_failed", error=str(exc))
            app.exit(1)

    timer.timeout.connect(observe)
    timer.start(100)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--record-id", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    _setting_path(args.output, args.port)
    load = QQmlApplicationEngine.load

    def load_with_probe(engine, url) -> None:
        settings = QSettings()
        if (
            QGuiApplication.platformName() != "offscreen"
            or not Path(settings.fileName()).is_relative_to(args.output / "qt-settings")
            or settings.value("apiHost") != "127.0.0.1"
            or settings.value("apiPort", type=int) != args.port
        ):
            raise RuntimeError("Isolated HMI settings did not bind to the requested loopback API")
        QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        load(engine, url)
        _watch_window(engine, args.port, args.record_id, args.output)

    sys.argv = [str(launcher.__file__), "--ui-only"]
    with patch.object(QQmlApplicationEngine, "load", load_with_probe), patch.object(
        launcher, "_ensure_qrc_resources", lambda: _register_resources(args.output)
    ):
        launcher.main()


if __name__ == "__main__":
    main()
