from __future__ import annotations

from app.common.task_actions import friendly_action_name, friendly_action_type, normalise_action
from app.common.tasks import TaskStatus
from app.db import SessionLocal
from app.db.models.hardware_task_queue import HardwareTaskQueue
from app.db.models.record_table import RecordTable


def test_ws_tasks_state_emits_changes(client) -> None:
    with SessionLocal() as session:
        session.add_all(
            [
                RecordTable(id=1, workpiece_id=1, r_progress_data={"stage": "capture"}),
                RecordTable(id=2, workpiece_id=1, r_progress_data={"stage": "control"}),
            ]
        )
        session.commit()

    with client.websocket_connect("/ws/tasks/state?record_id=1") as ws:
        first = ws.receive_json()
        assert isinstance(first, dict)
        assert first["command_record_id"] == 1
        assert first["command_list"] == []

        with SessionLocal() as session:
            start_type = friendly_action_type("start")
            task = HardwareTaskQueue(
                task_name=friendly_action_name("start"),
                task_type=start_type,
                device_id=1,
                record_id=1,
                task_params={
                    "action": "start",
                    "action_key": normalise_action("start"),
                },
                status=int(TaskStatus.PENDING),
            )
            session.add(task)
            session.flush()
            task_id = task.id
            session.commit()

        [queued] = ws.receive_json()["command_list"]
        assert (queued["id"], queued["record_id"], queued["status"]) == (task_id, 1, int(TaskStatus.PENDING))

        with SessionLocal.begin() as session:
            session.get(HardwareTaskQueue, task_id).status = int(TaskStatus.RUNNING)

        [running] = ws.receive_json()["command_list"]
        assert (running["id"], running["record_id"], running["status"]) == (task_id, 1, int(TaskStatus.RUNNING))

