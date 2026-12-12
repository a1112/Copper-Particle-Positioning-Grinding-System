from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Tuple

from app.common.task_actions import ACTION_META, normalise_action as normalise_task_action
from .program import DEFAULT_ALG_RESULT_PATH
from .state import ControllerState, SIM_ESTOP_RELEASE_ACTION, SimulatedControllerState
from .tasks import TaskQueueWriter

LOG = logging.getLogger("controller.http.control")


def _resolve_identifiers(payload: Dict[str, object]) -> Tuple[Optional[int], Optional[int]]:
    def _coerce_int(value: Any) -> Optional[int]:
        try:
            if value is None or value == "":
                return None
            return int(value)
        except (TypeError, ValueError):
            return None

    if not isinstance(payload, dict):
        return None, None

    record_candidates = (
        payload.get("record_id"),
        payload.get("recordId"),
        payload.get("record"),
    )
    workpiece_candidates = (
        payload.get("workpiece_id"),
        payload.get("workpieceId"),
        payload.get("workpiece"),
    )
    record_value = next((candidate for candidate in record_candidates if _coerce_int(candidate) is not None), None)
    workpiece_value = next((candidate for candidate in workpiece_candidates if _coerce_int(candidate) is not None), None)
    return _coerce_int(record_value), _coerce_int(workpiece_value)


def create_control_handler(
    state: ControllerState,
    task_writer: Optional[TaskQueueWriter],
    *,
    device_id: str,
) -> Callable[[str, Dict[str, Any]], Dict[str, object]]:
    def handler(action: str, params: Dict[str, Any]) -> Dict[str, object]:
        def receipt(code: str, message: str, *, task_id: Optional[int] = None) -> Dict[str, object]:
            ok = code == "queued"
            details: Dict[str, object] = {"source": "hardware_queue", "code": code}
            if task_id is not None:
                details["task_id"] = task_id
            state.register_command(action, ok, message)
            return {"ok": ok, "message": message, "details": details}

        LOG.info("Control handler received action=%s params=%s", action, dict(params))
        normalized = normalise_task_action(action)
        if not normalized:
            return receipt("empty_action", "Empty action")

        if isinstance(state, SimulatedControllerState):
            return state.execute_control(normalized)
        if normalized == SIM_ESTOP_RELEASE_ACTION:
            return receipt(
                "simulation_only", "Simulated emergency stop input is only available in the HTTP simulator"
            )

        starts_program = normalized in {"run.start", "start"}
        if starts_program and not state.program_lines:
            return receipt("program_unavailable", "Program not available")
        if task_writer is None:
            return receipt("queue_unavailable", "Hardware task queue unavailable")

        record_id, workpiece_id = _resolve_identifiers(params or {})
        supported = normalized in ACTION_META
        queue_params = dict(params or {})
        if not supported:
            queue_params["normalized_action"] = normalized
        try:
            task_id = task_writer.enqueue_control_action(
                action=action,
                device_id=device_id,
                params=queue_params,
                workpiece_id=workpiece_id,
                record_id=record_id,
            )
            if type(task_id) is not int or task_id <= 0:
                raise RuntimeError("Queue writer did not return a task ID")
        except Exception as exc:
            LOG.error("Hardware task enqueue failed for action=%s (%s)", action, type(exc).__name__)
            return receipt("enqueue_failed", "Hardware task enqueue failed")

        if not supported:
            return receipt("unsupported_action", f"Unsupported action: {action}", task_id=task_id)
        if normalized == "reset":
            state.spindle_rpm = 1100.0
            state.torque_bias = 0.2
            state.stop_program()
        elif normalized == "boost":
            state.spindle_rpm += 50.0
            state.torque_bias = min(state.torque_bias + 0.05, 0.6)
        elif starts_program:
            state.start_program()
        elif normalized in {"run.stop", "stop"}:
            state.stop_program()
        if "capture" in normalized:
            state.refresh_program_from_alg(DEFAULT_ALG_RESULT_PATH)
        return receipt("queued", "Hardware task queued", task_id=task_id)

    return handler


__all__ = ["create_control_handler"]
