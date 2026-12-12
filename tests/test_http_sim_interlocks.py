from __future__ import annotations

import os
import subprocess
import sys
from unittest.mock import Mock

from app.controller.http_common.control import create_control_handler
from app.controller.http_common.state import ControllerState, SimulatedControllerState
from app.controller.http_common.status import SimulatedStatusSource
from app.controller.http_common.tasks import TaskQueueWriter


def test_estop_requires_release_and_reset_before_a_new_start() -> None:
    state = SimulatedControllerState(program_lines=["first command", "second command"])
    source = SimulatedStatusSource()
    control = create_control_handler(state, None, device_id="SIM-01")

    initial = source.build(state, timestamp=1.0, cycle=0.0)
    assert initial["state"] == "IDLE"
    assert initial["spindle_rpm"] == 0.0
    assert initial["statusLights"]["interlock"] is True

    assert control("run.start", {})["ok"] is True
    state.advance_program()
    running = source.build(state, timestamp=2.0, cycle=1.0)
    assert running["state"] == "RUNNING"
    assert running["spindle_rpm"] > 0
    assert running["position"] != initial["position"]

    stop_receipt = control("estop", {})
    assert stop_receipt["ok"] is True
    assert stop_receipt["details"] == {
        "code": "applied",
        "source": "http_sim",
        "state": "ESTOP",
        "estop_input_active": True,
        "estop_latched": True,
    }
    stopped_program = state.program_snapshot()
    assert stopped_program is not None
    assert stopped_program["program_state"] == {"state": "IDLE", "current": -1}
    state.advance_program()
    stopped = source.build(state, timestamp=3.0, cycle=20.0)
    assert stopped["state"] == "ESTOP"
    assert stopped["position"] == running["position"]
    assert stopped["spindle_rpm"] == 0.0
    assert stopped["spindle_torque"] == 0.0
    assert stopped["statusLights"]["interlock"] is False
    assert stopped["statusLights"]["device"] == "FAULT"

    refused_reset = control("reset", {})
    assert refused_reset["ok"] is False
    assert refused_reset["details"]["code"] == "estop_input_active"
    assert control("stop", {})["details"]["estop_latched"] is True

    release = control("sim.estop.release", {})
    assert release["ok"] is True
    assert release["details"]["estop_input_active"] is False
    assert release["details"]["estop_latched"] is True
    for action in ("start", "motion.jog", "motion.home", "manual.run_command"):
        refused_action = control(action, {})
        assert refused_action["ok"] is False
        assert refused_action["details"]["code"] == "estop_latched"

    reset = control("reset", {})
    assert reset["ok"] is True
    assert reset["details"]["estop_latched"] is False
    state.advance_program()
    idle = source.build(state, timestamp=4.0, cycle=40.0)
    assert idle["state"] == "IDLE"
    assert idle["position"] == stopped["position"]
    assert idle["spindle_rpm"] == 0.0
    assert idle["statusLights"]["interlock"] is True
    assert control("start", {})["ok"] is True
    state.advance_program()
    restarted = source.build(state, timestamp=5.0, cycle=41.0)
    assert restarted["state"] == "RUNNING"
    assert restarted["position"] != idle["position"]


def test_simulator_reports_actions_it_cannot_apply() -> None:
    state = SimulatedControllerState(program_lines=[])
    control = create_control_handler(state, None, device_id="SIM-01")

    for action, code in (("run.start", "program_unavailable"), ("motion.home", "unsupported_action")):
        result = control(action, {})
        assert result["ok"] is False
        assert result["details"]["code"] == code
        assert result["details"]["state"] == "IDLE"


def test_simulated_release_never_enters_hardware_queue() -> None:
    writer = Mock(spec=TaskQueueWriter)
    writer.enqueue_control_action.return_value = 17
    control = create_control_handler(ControllerState(program_lines=[]), writer, device_id="GRINDER-01")

    assert control(" SIM.ESTOP.RELEASE ", {})["ok"] is False
    writer.enqueue_control_action.assert_not_called()

    result = control("estop", {})
    assert result["ok"] is True
    assert result["details"] == {"source": "hardware_queue", "code": "queued", "task_id": 17}
    writer.enqueue_control_action.assert_called_once_with(
        action="estop", device_id="GRINDER-01", params={}, workpiece_id=None, record_id=None
    )


def test_database_fallback_status_is_marked_as_simulated() -> None:
    source = SimulatedStatusSource()
    status = source.build(ControllerState(program_lines=[]), timestamp=1.0, cycle=0.0)

    assert status["source"] == "http_sim_fallback"
    assert "estop_input_active" not in status
    assert "estop_latched" not in status


def test_http_sim_import_does_not_initialize_database() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import app.controller.http_sim; assert 'app.db' not in sys.modules",
        ],
        env={**os.environ, "DATABASE_URL": "disabled-for-test"},
        check=True,
        timeout=45,
    )
