# HTTP 网桥工作流程

`HttpBusinessService` 负责在 API 进程与外部主控之间建立 HTTP 桥接层，整体职责如下：

1. FastAPI 注入 `/bridge/status`、`/bridge/cutting`、`/bridge/logs`、`/bridge/controller`、`/bridge/ping` 路由。控制器对这些端点执行 `POST` 即可，服务端会写入线程安全的 `HttpDataStore`。
2. 控制指令由 API 通过 `HttpControlClient` 转发到主控暴露的 `/control`。控制回执使用显式布尔值 `ok`。
3. 启动 API 时设置 `COPPER_DATA_MODE=http`（或 `config.data_mode="http"`）即可启用 HTTP 网桥；默认桥接地址为 `http://<APP_HOST>:<APP_PORT>/bridge`。
4. 控制器侧可选择：
   - `python -m app.controller.main --transport http`：读取场景文件循环推送。
   - `python -m app.controller.http_sim` 从配置的测试库读取 `status_table`。加上 `--disable-db` 可用内置遥测和工序回放验证急停联锁。
   - `python -m app.controller.http_prod`：绑定生产库 `mysql+pymysql://remote_user:123456@192.168.1.214/MzPoliShineDB?charset=utf8mb4`，实时读取 `status_table`。
5. 配备队列写入器的 HTTP 控制器把控制任务写入 `hardware_task_queue`，提交后用 `task_id` 标识该条队列记录。
6. 所有日志写入 `app.server.utils.logs` 的环形缓冲；WebSocket `/ws/logs` 会从该缓冲推送历史与增量，确保 UI 在 HTTP 模式下也能实时查看日志。

> 可通过环境变量 `COPPER_HTTP_BRIDGE_BASE`、`COPPER_HTTP_CONTROL`、`COPPER_HTTP_TIMEOUT` 自定义桥接地址、控制端点与超时时间。

## HTTP 状态新鲜度

`/status` 和 `/ws/status` 使用 API 进程收到最近一次有效状态帧时的单调时钟计时。`COPPER_HTTP_STATUS_TIMEOUT` 默认为 5 秒，可按控制器上报周期配置为有限正数。发送方的 `ts` 保留为遥测数据。状态帧须包含非空的 `state`、`runState` 或 `run_state` 字段。

| `telemetry_status` | 状态与读数 |
| --- | --- |
| `unavailable` | 尚未收到状态，`state=UNKNOWN`，`telemetry_age_seconds=null` |
| `fresh` | 发布最近一帧及 `telemetry_age_seconds`，收到新帧时重新计时 |
| `stale` | 到达超时后发布 `state=OFFLINE`，轴位置为空、主轴读数为 `null`、联锁状态未知 |

`fresh` 表示 API 近期收到控制器遥测。PLC 到控制器的链路与物理联锁状态以目标工位回读为准。

## 纯仿真急停与动作回执

纯仿真的 `/status` 和 `/ws/status` 将 `source` 标记为 `http_sim`。`estop_input_active` 是模拟急停输入，`estop_latched` 是复位前持续生效的模拟锁存。急停停止工序回放，保持轴位置，主轴转速与扭矩归零，互锁灯切为报警。通过 `POST /control` 发送 `{"action": "...", "params": {}}`，仿真回执 `details` 包含状态、输入、锁存和结果码。数据库控制器的模拟遥测回退标为 `http_sim_fallback`，其数据库遥测标为 `status_table`。

| 动作 | 结果 |
| --- | --- |
| `estop` | 置位输入和锁存，设备变为 `ESTOP`，回执 `applied` |
| 输入有效时 `reset` | 拒绝，回执 `estop_input_active` |
| `sim.estop.release` | 释放模拟输入，设备维持 `ESTOP`，回执 `applied` |
| 锁存期间 `run.start` | 拒绝，回执 `estop_latched` |
| 输入释放后 `reset` | 清除锁存并保持 `IDLE`，回执 `applied` |
| 复位后 `run.start` | 显式启动新一轮回放，设备变为 `RUNNING` |

`ok: false` 沿用 `/control` 的 HTTP 500 响应。`sim.estop.release` 由 `--disable-db` 模式处理。连接真实硬件队列的控制器会拒绝该动作。

## 硬件队列回执与现场验收

数据库队列的成功回执为 `ok: true`，`details` 包含 `source: hardware_queue`、`code: queued` 和已提交的 `task_id`。`queued` 仅表示任务已经入队。队列不可用或写入异常时，`ok: false`，结果码为 `queue_unavailable` 或 `enqueue_failed`。如果提交时连接中断，恢复后先核对队列表中的任务，再决定是否重发。

现场验收需要授权的目标工位及操作员、版本与设备 ID、隔离任务库、PLC 急停输入及复位许可回读，以及轴与主轴状态。将 API 回执的 `task_id` 对应到队列终态，再核对 PLC 急停触发、输入释放、复位条件满足、显式复位及下一条新指令的时间顺序。现场联锁是否生效由设备侧记录确认。

## 本地复核

从仓库根目录运行下列命令。冒烟使用临时 SQLite 与回环端口，执行仿真控制序列，再关闭正在仿真的控制器并重新启动，核对状态过期和恢复。回归测试用可控单调时钟核对 REST 与同一条 WebSocket 的状态，并用隔离 SQLite 模拟缺表、写入失败和提交失败。

```sh
python scripts/smoke_api.py
python -m pytest tests/test_http_bridge_reliability.py tests/test_http_sim_interlocks.py
```
