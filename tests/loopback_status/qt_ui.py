"""Exercise the genuine QML state page, button, XHR, error dialog and model under Qt Quick."""

import json
import os
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.update(
    QT_QPA_PLATFORM="offscreen",
    QT_QUICK_BACKEND="software",
    QT_QUICK_CONTROLS_STYLE="Material",
    QML_DISABLE_DISK_CACHE="1",
)
from PySide6.QtCore import QMetaObject, QPointF, Qt, QUrl, qVersion
from PySide6.QtGui import QGuiApplication
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkRequest
from PySide6.QtQml import QQmlApplicationEngine, QQmlNetworkAccessManagerFactory
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest

HOST = "127.0.0.1"
PATHS = ["/status", "/data/tasks/state"]
PHASES = ["valid", "html", "json-error", "json-mixed", "json-shape", "503", "recovered"]
record = {"qt": qVersion(), "status": "INCOMPLETE", "requests": [], "observations": [], "blocked": []}
t0 = time.monotonic()


def elapsed():
    return round(1000 * (time.monotonic() - t0), 1)


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in PATHS or self.client_address[0] != HOST:
            record["blocked"].append(self.path)
            return self.send_error(403)
        phase = self.server.phase
        status = 200
        body = {
            "state": "FAULT" if phase == "recovered" else "IDLE",
            "position": {},
            "spindle_rpm": 0,
            "spindle_torque": 0,
            "run_mode": "SYNTHETIC",
            "serial_number": "SYN-02" if phase == "recovered" else "SYN-01",
        }
        if self.path != "/status":
            body = {}
        elif phase == "html":
            body = "<html><title>Sign in</title>Fixture login</html>"
        elif phase == "json-error":
            body = {"error": "sign in required"}
        elif phase == "json-mixed":
            body = {**body, "error": "access denied"}
        elif phase == "json-shape":
            body = {"state": "IDLE"}
        elif phase == "503":
            status = 503
            body = {"detail": "synthetic service unavailable"}
        record["requests"].append(
            {
                "ms": elapsed(),
                "phase": phase,
                "method": "GET",
                "path": self.path,
                "status": status,
                "body": body,
            }
        )
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "text/html" if isinstance(body, str) else "application/json")
        payload = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class Guard(QNetworkAccessManager):
    def createRequest(self, op, request, device=None):
        u = request.url()
        if u.scheme() not in ["file", "qrc", "data"] and not (
            op == QNetworkAccessManager.Operation.GetOperation
            and u.scheme() == "http"
            and u.host() == HOST
            and u.port() == record["port"]
            and u.path() in PATHS
        ):
            record["blocked"].append([str(op), u.path()])
            return super().createRequest(
                QNetworkAccessManager.Operation.GetOperation, QNetworkRequest(QUrl("data:,blocked"))
            )
        return super().createRequest(op, request, device)


class Factory(QQmlNetworkAccessManagerFactory):
    def create(self, parent):
        self.manager = Guard(parent)
        return self.manager


def wait(fn, seconds=6):
    start = time.monotonic()
    while not fn():
        if time.monotonic() - start > seconds:
            raise TimeoutError(str(fn))
        QTest.qWait(15)


def children(item):
    for x in item.childItems():
        if x.isVisible():
            yield x
            yield from children(x)


def texts(win):
    return [x.property("text") for x in children(win.contentItem()) if x.property("text")]


def click(win, label):
    assert label in ["刷新", "报警处理"]
    candidates = [
        x
        for x in children(win.contentItem())
        if x.property("text") == label and x.metaObject().indexOfSignal("clicked()") >= 0
    ]
    assert len(candidates) == 1 and candidates[0].isEnabled(), (label, candidates, texts(win))
    b = candidates[0]
    point = b.mapToScene(QPointF(b.width() / 2, b.height() / 2)).toPoint()
    QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, point)


def exercise(variant, ui, out, svc):
    q = QGuiApplication(["acceptance"])
    q.setOrganizationName("LoopbackFixture")
    q.setApplicationName("StatusWindow")
    QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.NoProxy))
    factory = Factory()
    engine = QQmlApplicationEngine()
    engine.setNetworkAccessManagerFactory(factory)
    engine.rootContext().setContextProperty("loopPort", svc.server_port)
    engine.loadData(
        Path(__file__).with_name("StatusHost.qml").read_bytes(),
        QUrl.fromLocalFile(str(ui.resolve() / "StatusHost.qml")),
    )
    assert len(engine.rootObjects()) == 1
    win = engine.rootObjects()[0]
    assert isinstance(win, QQuickWindow)
    winprop = win.property
    wait(lambda: winprop("message") and not winprop("busy"))
    assert QMetaObject.invokeMethod(win, "showPage")
    wait(
        lambda: (
            winprop("opened")
            and not winprop("busy")
            and len([x for x in record["requests"] if x["path"] == "/status"]) >= 2
        )
    )
    QTest.qWait(180)
    click(win, "报警处理")
    QTest.qWait(350)
    for phase in PHASES:
        svc.phase = phase
        prev = 0 if phase == "valid" else winprop("received")
        if phase != "valid":
            click(win, "刷新")
            wait(
                lambda phase=phase: (
                    any(x["phase"] == phase and x["path"] == "/status" for x in record["requests"])
                    and not winprop("busy")
                )
            )
        QTest.qWait(300)
        obs = {
            "ms": elapsed(),
            "phase": phase,
            "visibleText": texts(win),
            "action": winprop("message"),
            "sample": json.loads(winprop("sample")),
            "lastMsgTs": winprop("received"),
            "ingested": winprop("received") > prev,
            "dialog": winprop("errorText") if winprop("errorVisible") else None,
        }
        print(variant, phase, obs["action"], obs["sample"], obs["dialog"], flush=True)
        record["observations"].append(obs)
        assert win.grabWindow().save(str(out / (phase + ".png")))
        good = phase in ["valid", "recovered"]
        accepted = (
            good
            or variant == "cu-raw"
            and phase != "503"
            or variant == "cu-prev"
            and phase.startswith("json-")
        )
        assert obs["ingested"] == accepted, obs
        assert ("状态已刷新" in obs["action"]) == accepted, obs
        assert bool(obs["dialog"]) != accepted, obs
        if good:
            state = "IDLE" if phase == "valid" else "FAULT"
            assert state in obs["visibleText"] and obs["sample"]["state"] == state, obs
        if obs["dialog"]:
            assert obs["dialog"] in obs["visibleText"], obs
            assert QMetaObject.invokeMethod(win, "dismissError")
            wait(lambda: not winprop("errorVisible"))
            QTest.qWait(240)
        if variant == "cu-final":
            assert (
                "暂无报警记录" in obs["visibleText"]
                and "当前无报警，设备运行正常。" not in obs["visibleText"]
            )
            if not good:
                assert ("HTML" if phase == "html" else "HTTP 503" if phase == "503" else "JSON") in obs[
                    "dialog"
                ], obs
        if variant == "cu-final" and not good:
            assert obs["sample"]["serial_number"] == "SYN-01" and "IDLE" not in obs["visibleText"], obs
            assert "未核实" in obs["visibleText"], obs
    assert not record["blocked"], record["blocked"]
    win.close()
    engine.deleteLater()
    q.processEvents()
    record["status"] = (
        "FINAL_ASSERTIONS_MET"
        if variant == "cu-final"
        else "BASELINE_REPRODUCED"
        if variant == "cu-raw"
        else "PREVIOUS_PATCH_LIMIT_REPRODUCED"
    )


def main(builds, results, variant):
    if variant not in ["cu-raw", "cu-prev", "cu-final"]:
        raise ValueError(variant)
    base = Path(builds) / variant
    out = Path(results) / variant
    out.mkdir(parents=True)
    record.update(case=variant, build=json.loads((base / "build.json").read_text()))
    with tempfile.TemporaryDirectory() as td, ThreadingHTTPServer((HOST, 0), Fixture) as svc:
        os.environ.update(HOME=td, XDG_CONFIG_HOME=td, XDG_CACHE_HOME=td, XDG_RUNTIME_DIR=td)
        record["port"] = svc.server_port
        svc.phase = "valid"
        t = threading.Thread(target=svc.serve_forever, daemon=True)
        t.start()
        try:
            exercise(variant, base / "app/ui/qml", out, svc)
        except BaseException:
            record["failure"] = traceback.format_exc()
            raise
        finally:
            svc.shutdown()
            t.join()
            (out / "receipt.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    main(*sys.argv[1:])
