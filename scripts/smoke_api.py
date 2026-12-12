from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import requests
import websockets


def check_api(session: requests.Session, base_url: str) -> None:
    index = session.get(f"{base_url}/", timeout=5)
    index.raise_for_status()
    if index.json() != {"docs": "/docs", "openapi": "/openapi.json"}:
        raise RuntimeError("Unexpected API documentation links")

    health = session.get(f"{base_url}/health", timeout=5)
    health.raise_for_status()
    if health.json().get("status") != "ok":
        raise RuntimeError("Unexpected health response")

    status = session.get(f"{base_url}/status", timeout=5)
    status.raise_for_status()
    state = status.json().get("state")
    if not isinstance(state, str):
        raise RuntimeError("Status response is missing state")

    image = session.get(f"{base_url}/image.png", timeout=5)
    image.raise_for_status()
    if not image.content.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("Image response is not a PNG")

    samples = session.get(f"{base_url}/test/images", timeout=5)
    samples.raise_for_status()
    if "1_IMG_Texture_8Bit.png" not in samples.json().get("files", []):
        raise RuntimeError("Sample image catalog is missing the bundled fixture")
    print(f"/ documentation links ok, /health ok, /status {state}, /image.png {len(image.content)} bytes")
    print("/test/images contains the bundled fixture")


async def check_http_simulator(session: requests.Session, port: int, label: str) -> None:
    base_url = f"http://127.0.0.1:{port}"

    async def get_status() -> dict[str, Any]:
        response = await asyncio.to_thread(session.get, f"{base_url}/status", timeout=5)
        response.raise_for_status()
        return response.json()

    async with websockets.connect(f"ws://127.0.0.1:{port}/ws/status", open_timeout=5) as ws:
        async def expect_state(state: str, input_active: bool, latched: bool) -> dict[str, Any]:
            def matches(payload: dict[str, Any]) -> bool:
                rpm = payload.get("spindle_rpm")
                rpm_matches = isinstance(rpm, (int, float)) and (rpm > 0 if state == "RUNNING" else rpm == 0)
                return (
                    payload.get("source") == "http_sim"
                    and payload.get("telemetry_status") == "fresh"
                    and payload.get("label") == label
                    and payload.get("state") == state
                    and payload.get("estop_input_active") is input_active
                    and payload.get("estop_latched") is latched
                    and payload.get("statusLights", {}).get("interlock") is (not latched)
                    and rpm_matches
                )

            async def receive_matching_state() -> None:
                while True:
                    if matches(json.loads(await ws.recv())):
                        return

            try:
                await asyncio.wait_for(receive_matching_state(), timeout=5)
            except asyncio.TimeoutError as exc:
                raise RuntimeError(
                    f"WebSocket did not report {state}, input={input_active}, latch={latched}"
                ) from exc

            snapshot = await get_status()
            if not matches(snapshot):
                raise RuntimeError(f"Unexpected REST status {snapshot!r}")
            return snapshot

        async def action(
            name: str, state: str, *, input_active: bool = False, latched: bool = False, code: str = "applied"
        ) -> dict[str, Any]:
            response = await asyncio.to_thread(
                session.post, f"{base_url}/control", json={"action": name, "params": {}}, timeout=5
            )
            receipt = response.json()
            ok = code == "applied"
            expected = {
                "source": "http_sim",
                "state": state,
                "estop_input_active": input_active,
                "estop_latched": latched,
                "code": code,
            }
            if (
                response.status_code != (200 if ok else 500)
                or receipt.get("ok") is not ok
                or receipt.get("action") != name
                or receipt.get("details") != expected
            ):
                raise RuntimeError(f"Unexpected receipt for {name} ({response.status_code}) {receipt!r}")
            snapshot = await expect_state(state, input_active, latched)
            print(f"{name} HTTP {response.status_code} {code} {state} input={input_active} latch={latched}")
            return snapshot

        await expect_state("IDLE", False, False)
        await action("run.start", "RUNNING")
        stopped = await action("estop", "ESTOP", input_active=True, latched=True)
        await action("reset", "ESTOP", input_active=True, latched=True, code="estop_input_active")
        await action("sim.estop.release", "ESTOP", latched=True)
        await action("run.start", "ESTOP", latched=True, code="estop_latched")
        reset = await action("reset", "IDLE")
        if reset["position"] != stopped["position"]:
            raise RuntimeError("Simulated position changed between emergency stop and reset")
        await action("run.start", "RUNNING")
        await action("run.stop", "IDLE")


def _stop_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _wait_for(
    session: requests.Session,
    process: subprocess.Popen,
    url: str,
    expected: dict[str, str],
) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Process exited with code {process.returncode} while waiting for {url}")
        try:
            response = session.get(url, timeout=2)
            if response.ok:
                payload = response.json()
                if all(payload.get(key) == value for key, value in expected.items()):
                    return
        except (requests.RequestException, ValueError):
            pass
        time.sleep(0.15)
    raise RuntimeError(f"Timed out waiting for {url}")


def run_isolated_simulator_check(session: requests.Session) -> None:
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as api_socket, socket.socket() as control_socket:
        api_socket.bind(("127.0.0.1", 0))
        control_socket.bind(("127.0.0.1", 0))
        api_port = api_socket.getsockname()[1]
        control_port = control_socket.getsockname()[1]
    base_url = f"http://127.0.0.1:{api_port}"

    with TemporaryDirectory(prefix="copper-http-sim-") as directory, ExitStack() as processes:
        workdir = Path(directory)
        env = {
            **os.environ,
            "COPPER_DATA_MODE": "http",
            "COPPER_APP_HOST": "127.0.0.1",
            "COPPER_APP_PORT": str(api_port),
            "COPPER_API_HOST": "127.0.0.1",
            "COPPER_API_PORT": str(api_port),
            "COPPER_HTTP_BRIDGE_BASE": f"{base_url}/bridge",
            "COPPER_HTTP_CONTROL": f"http://127.0.0.1:{control_port}/control",
            "COPPER_HTTP_TIMEOUT": "5",
            "COPPER_HTTP_STATUS_TIMEOUT": "3",
            "COPPER_SAVE_DATA_ROOT": str(workdir / "data"),
            "COPPER_ALG_RESULT_PATH": str(workdir / "demo-program.json"),
            "DATABASE_URL": f"sqlite:///{(workdir / 'api.sqlite').as_posix()}",
            "PYTHONUNBUFFERED": "1",
        }

        def start(module: str, *args: str) -> subprocess.Popen:
            output = processes.enter_context((workdir / f"{module}.log").open("a", encoding="utf-8"))
            process = subprocess.Popen(
                [sys.executable, "-m", module, *args],
                cwd=root,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
            )
            processes.callback(_stop_process, process)
            return process

        def start_simulator(label: str) -> subprocess.Popen:
            return start(
                "app.controller.http_sim", "--disable-db", "--label", label, "--interval", "0.2", "--log-every", "100"
            )

        try:
            api = start("app.server.run_api")
            _wait_for(session, api, f"{base_url}/health", {"status": "ok"})
            status_url = f"{base_url}/status"
            _wait_for(session, api, status_url, {"state": "UNKNOWN", "telemetry_status": "unavailable"})
            label = workdir.name
            controller = start_simulator(label)
            _wait_for(
                session, controller, status_url, {"source": "http_sim", "label": label, "state": "IDLE"}
            )
            check_api(session, base_url)
            asyncio.run(check_http_simulator(session, api_port, label))

            response = session.post(f"{base_url}/control", json={"action": "run.start", "params": {}}, timeout=5)
            response.raise_for_status()
            _wait_for(session, controller, status_url, {"state": "RUNNING", "telemetry_status": "fresh"})
            _stop_process(controller)
            _wait_for(session, api, status_url, {"state": "OFFLINE", "telemetry_status": "stale"})
            stale = session.get(status_url, timeout=5).json()
            if stale.get("position") != {} or stale["spindle_rpm"] is not None or "estop_latched" in stale:
                raise RuntimeError(f"Expired status still contains device measurements {stale!r}")
            recovered_label = f"{label}-recovered"
            controller = start_simulator(recovered_label)
            _wait_for(
                session,
                controller,
                status_url,
                {"state": "IDLE", "telemetry_status": "fresh", "label": recovered_label},
            )
            print("HTTP simulator telemetry UNKNOWN → RUNNING → OFFLINE → IDLE after controller restart")

            subprocess.run(
                [sys.executable, "tests/ws_logs_demo.py"], cwd=root, env=env, check=True, timeout=30
            )
        except Exception:
            for log in sorted(workdir.glob("*.log")):
                tail = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-20:])
                print(f"{log.name}\n{tail}", file=sys.stderr)
            raise


def main() -> int:
    with requests.Session() as session:
        session.trust_env = False
        run_isolated_simulator_check(session)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
