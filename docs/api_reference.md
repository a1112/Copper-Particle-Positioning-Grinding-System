# Copper Grinding System API Reference

本文件整理了 FastAPI 服务当前开放的主要 HTTP / WebSocket 接口，方便 UI、主控程序以及运维脚本复用。除特别说明外，默认基础地址为：

- REST：`http://<host>:<port>`
- WebSocket：`ws://<host>:<port>/ws`

既有桌面和控制接口沿用当前内网部署边界。磨削只读监看 v1 使用单独的实例级 Bearer 授权，见第 11 节。

> **延伸阅读**  
> - 模拟数据注入流程见 [docs/api_test_payload.md](api_test_payload.md)  
> - UI 依赖字段对照见 [docs/ui_data_contracts.md](ui_data_contracts.md)

---

## 1. 状态与监控

| 方法 | 路径 | 说明 |
| ---- | ---- | ---- |
| `GET` | `/` | 返回 Swagger UI 与 OpenAPI 的路径 |
| `GET` | `/status` | 返回 `StatusModel`（设备状态、位置、主轴、灯态等）|
| `GET` | `/health` | 健康检查，返回 `{ "status": "ok" }` |
| `GET` | `/delay` | 调试用的固定延时接口 |
| `POST`/`GET`/`DELETE` | `/status/test_payload` | 写入 / 查询 / 清空状态覆盖，用于模拟（详见测试文档）|

**示例响应**

```json
{
  "state": "RUNNING",
  "position": { "x": 125.4, "y": 42.8, "z": -0.46, "theta": 0.75 },
  "spindle_rpm": 2350,
  "spindle_torque": 0.58,
  "feed_rate": 24.0,
  "statusLights": {
    "camera": "READY",
    "spindle": "RUNNING",
    "device": "RUNNING",
    "interlock": true,
    "server": true
  }
}
```

---

## 2. 刀具与设备信息

| 方法 | 路径 | 说明 |
| ---- | ---- | ---- |
| `GET` | `/toolList` | 返回当前刀具列表（型号、直径、寿命等字段）|
| `GET` | `/devices` | 返回设备拓扑及实时状态（若开启）|

返回体均为 JSON 数组，字段与 `docs/ui_data_contracts.md` 中的 `ToolInfoData`、`DeviceInfoData` 一致。

---

## 3. 切削与工艺数据

| 方法 | 路径 | 说明 |
| ---- | ---- | ---- |
| `GET` | `/cutting` | 返回当前切削快照（进给、切削量、扭矩等，见下方示例）|
| `POST`/`GET`/`DELETE` | `/cutting/test_payload` | 写入 / 查询 / 清空切削覆盖，用于模拟 |

```json
{
  "ts": 1730000000.0,
  "feed_rate": 24.0,
  "downfeed_target": 0.8,
  "downfeed_current": 0.58,
  "removal_current": 48.3,
  "removal_expected": 120.0,
  "torque": 0.55,
  "torque_max": 0.62,
  "elapsed_sec": 360
}
```

---

## 4. 控制指令

| 方法 | 路径 | 请求体 | 说明 |
| ---- | ---- | ------ | ---- |
| `POST` | `/control` | `{"action": "estop", "params": {}}` | 触发急停 |
| `POST` | `/control` | `{"action": "reset", "params": {}}` | 请求复位 |
| `POST` | `/control` | `{"action": "stop", "params": {}}` | 停止当前流程 |

成功回执包含 `ok: true` 及其来源。HTTP 控制器提交队列后返回 `details.code=queued` 和 `details.task_id`，设备执行终态需用同一 ID 核对。控制指令被拒时返回 `HTTP 500` 和 `ok: false`。参见 [HTTP 网桥回执与联锁](http_bridge.md)。

---

## 5. 运动控制

运动命令通过 `POST /control` 传送。

| `action` | `params` | 说明 |
| --- | --- | --- |
| `motion.set_speed` | `{ "v_fast": float, "v_work": float }` | 设置快移/工进速度 |
| `motion.jog` | `{ "axis": string, "direction": int, "speed": float }` | 点动指定轴，`direction` 取 `±1` |
| `motion.home` | `{}` | 请求回零 |
| `motion.set_work_origin` | `{}` | 请求设置工件原点 |

无数据库 HTTP 仿真对回零和工件原点指令返回 `unsupported_action`。实机执行结果以目标工位回读为准。

---

## 6. 配置与元数据

| 方法 | 路径 | 说明 |
| ---- | ---- | ---- |
| `GET` | `/config/meta` | 读取配置中的机台元数据（序列号、刀具参数等），字段为最佳匹配结果 |
| `GET` | `/config/settings` | 返回参数类别（general/process/algorithm）及刀具列表，由数据库维护 |

### 6.1 参数配置接口 `/settings/*`

参数配置拆分为“类别参数”和“刀具参数”两组接口：

| 方法 | 路径 | 请求体 | 说明 |
| ---- | ---- | ------ | ---- |
| `GET` | `/settings/parameters` | - | 返回所有类别（`general`/`process`/`algorithm`）的参数快照及刀具列表 |
| `GET` | `/settings/parameters/{category}` | - | 读取指定类别的参数；`category` 取上述三者之一 |
| `PUT` | `/settings/parameters/{category}` | `dict` | 覆盖保存类别参数，写入数据库 `param_settings.payload` |
| `POST` | `/settings/parameters/{category}/import` | `{ "content": "YAML 字符串" }` | 解析 YAML 后保存，若内容不是字典则返回 400 |
| `GET` | `/settings/parameters/{category}/export` | - | 以 YAML 文本导出当前参数（`content` 字符串） |
| `GET` | `/settings/tools` | - | 返回刀具列表（等同于 `/config/settings` 中的 `tools` 字段） |
| `PUT` | `/settings/tools` | `{ "tools": [ ... ] }` | 批量更新刀具，已有 `id` 会就地更新，缺省 `id` 会新增 |

示例：更新算法参数的 `plane_distance` 配置

```http
PUT /settings/parameters/algorithm
Content-Type: application/json

{
  "pre_process": {
    "plane_distance": {
      "enabled": true,
      "sample_distance": 8.0,
      "angle_threshold": 1.2,
      "distance_threshold": 8.5,
      "plane_distance_min": 2.0,
      "plane_distance_max": 80.0
    }
  }
}
```

以 YAML 导入与导出时，`content` 字段为 UTF-8 文本，例如：

```json
{
  "category": "algorithm",
  "content": "pre_process:\\n  roi:\\n    x_min: 0.0\\n    x_max: 120.0\\n"
}
```

刀具更新请求体字段：

```json
{
  "tools": [
    { "id": 1, "model": "D40", "diameter_mm": 40.0, "length_mm": 120.0, "usage_minutes": 360, "service_life_minutes": 720, "status": 0 },
    { "id": 0, "model": "D20", "diameter_mm": 20.0, "length_mm": 80.0, "usage_minutes": 0, "service_life_minutes": 600, "status": 0 }
  ]
}
```

```json
{
  "board_serial": "SIM-BOARD-01",
  "cutter_diameter": "80mm",
  "tool_life": "4h",
  "particle_count": "512"
}
```

---

## 7. 图像与轨迹

| 方法 | 路径 | 说明 |
| ---- | ---- | ---- |
| `GET` | `/image.png` | 返回当前相机帧（PNG），若无相机则给出灰度占位图 |
| `GET` | `/image/test` | 按 `type` 和 `variant` 读取当前采集目录图像 |
| `GET` | `/test/images` | 返回随项目提供的测试图像文件名 `{"files": [...]}` |
| `GET` | `/test/images/{filename}` | 按目录中的准确文件名读取单张样本，用于显式选择后的只读预览 |
| `GET` | `/path/elevation` | 返回模拟路径高度曲线 `{ base, points[], cuts[] }` |
| `POST` | `/path/plan` | 根据参数生成测试高度图与刀路，并将 G-code 推送到 `/ws/code` |

`/path/plan` 支持以下查询参数（均可选）：

| 参数 | 默认值 | 含义 |
| ---- | ------ | ---- |
| `mode` | `"discrete"` | 刀路模式：`discrete` 或 `concentrated` |
| `width` / `height` | `200` | 高度图像素尺寸 |
| `pixel_mm` | `0.2` | 像素与毫米的比例 |
| `blobs` | `25` | 模拟缺陷数量 |
| `clustered_ratio` | `0.4` | 缺陷聚簇比例 |

---

## 8. WebSocket 通道

| 路径 | 载荷格式 | 说明 |
| ---- | -------- | ---- |
| `/ws/status` | 周期 JSON 快照 | 来自 `BusinessService.fetch_status()`，用于 UI 实时刷新 |
| `/ws/logs` | `history` 或 `append` | 连接时先推送历史快照，再逐条推送新增日志。缓冲清空或已跟踪的日志滚出缓冲时，发送新的历史快照 |
| `/ws/code` | `{ "type": "program" | "state", ... }` | 推送 G-code 程序及执行状态，`/path/plan` 会写入 |

HTTP 网桥通过 `POST /bridge/logs` 写入日志，客户端通过 `/ws/logs` 接收。

---

## 9. 常用调试命令

```powershell
# 健康检查
curl http://127.0.0.1:16310/health

# 查看当前状态覆盖
curl http://127.0.0.1:16310/status/test_payload

# 注入状态（merge=false 表示覆盖）
curl -X POST "http://127.0.0.1:16310/status/test_payload?merge=false" ^
     -H "Content-Type: application/json" ^
     -d '{"state":"RUNNING","spindle_rpm":2200}'

# 获取切削数据
curl http://127.0.0.1:16310/cutting
```

如需实时观察 WebSocket，可使用 `websocat`、`wscat` 或浏览器控制台：

```bash
websocat ws://127.0.0.1:16310/ws/status
```

---

## 10. 版本与兼容提示

- 旧桌面和控制客户端继续使用原路由。对外监看程序使用第 11 节的版本化接口。
- 状态/切削字段同时兼容驼峰与下划线命名，详见 [UI 数据契约](ui_data_contracts.md)。
- 若新增字段，请同步更新 `docs/ui_data_contracts.md`、`StatusDatas.qml`、`DeviceInfoData.qml` 以及相关业务逻辑。
- 如通过缓存代理访问，请注意 `/status/test_payload` 等端点为短期写操作，需依赖 WebSocket 才能实时看到更新。

## 11. 磨削只读监看 v1

监看程序可独立于 Qt 窗口启动，从现有 FastAPI 进程读取 HTTP 网桥状态和已归档检测结果。设备动作继续由既有控制链路处理。

| 方法与路径 | 返回 | OpenAPI 操作 |
| --- | --- | --- |
| `GET /api/interop/v1/grinding/status` | 机台状态、轴坐标、主轴转速与扭矩及遥测新鲜度 | `readGrindingStatusV1` |
| `GET /api/interop/v1/grinding/results/{record_id}` | 指定记录的粒子数量、面积和最大高度 | `readGrindingResultV1` |

运行时 `GET /openapi.json` 的 `grinding-monitor-v1` 标签声明上述操作、字段和 `GrindingMonitorToken` 安全方案。调用方使用 `Authorization: Bearer <token>`。启用监看时将 API 绑定到回环 IP，并为该实例设置 URL 安全令牌。令牌采用 43 至 128 个字母、数字、下划线或连字符，下面的命令用 32 个随机字节生成。该令牌授予本实例的监看状态及记录归档读取，两个 GET 的响应标记为 `Cache-Control: no-store`。

```sh
export COPPER_APP_HOST=127.0.0.1
export COPPER_DATA_MODE=http
export COPPER_MONITOR_READ_TOKEN="$(python -c 'from secrets import token_urlsafe; print(token_urlsafe(32))')"
```

API 需在收到上述环境变量后通过正常入口 `python -m app.server.run_api` 启动。在同一台机器向自己的程序安全传入同一令牌，并指定已有结果归档的记录 ID。下列命令以记录 42 为例。离线复验会将 `TestData/1/alg_result.json` 复制到临时的记录 42 目录。

```sh
python scripts/grinding_monitor.py --base-url http://127.0.0.1:16310 --record-id 42
python scripts/grinding_monitor.py --base-url http://127.0.0.1:16310 --record-id 42 --watch 1
curl --fail-with-body -H "Authorization: Bearer $COPPER_MONITOR_READ_TOKEN" \
  http://127.0.0.1:16310/api/interop/v1/grinding/results/42
```

状态响应沿用 HTTP 接收端的单调时钟判断。在连接断开且到达 `COPPER_HTTP_STATUS_TIMEOUT` 后，轮询仍返回 HTTP 200，客户端按 `telemetry_status=stale` 显示过期。

| `telemetry_status` | 界面含义 |
| --- | --- |
| `unavailable` | 尚未收到有效状态，`state=UNKNOWN`，年龄和主轴读数为 `null` |
| `fresh` | 最近一帧在时限内，`telemetry_age_seconds` 为接收后的秒数 |
| `stale` | `state=OFFLINE`，`position={}`，主轴读数和告警状态为 `null` |

结果来自 `record/{record_id}/alg_result.json`，对应工作台原有检测统计。显式记录只匹配该记录目录。归档可在遥测过期时独立读取，缺失的个别统计字段为 `null`。例如历史样本的响应为

```json
{
  "record_id": 42,
  "source": "record_archive",
  "particle_count": 34,
  "particle_area_mm2": 5228.607127321223,
  "max_particle_height_mm": 19.72883415222168
}
```

| HTTP | 错误码 | 含义 |
| --- | --- | --- |
| 401 | `monitor_unauthorized` | 缺少或无法验证 Bearer 令牌，响应包含 `WWW-Authenticate: Bearer` |
| 403 | `monitor_loopback_required` | 客户端地址超出回环边界 |
| 404 | `grinding_result_unavailable` | 指定记录缺少可读的检测结果归档 |
| 422 | FastAPI 的 `detail` 校验列表 | 记录 ID 超出正有符号 64 位整数范围或格式无效 |
| 503 | `monitor_disabled` | 当前监听配置或令牌配置未启用监看 |
| 503 | `monitor_source_unavailable` | 状态接口未使用 HTTP 网桥数据源 |

### 原 HMI 生命周期复验

```sh
python -m pytest -s tests/test_grinding_monitor.py -k after_original_hmi_closes --basetemp "$(mktemp -d)"
```

用例启动正常 FastAPI 入口和 `app.controller.http_sim --disable-db`。原 Qt 主窗使用 `app.ui.main --ui-only` 的加载流程与 offscreen 平台。应用数据、SQLite、Qt 设置及通过 `COPPER_CALIBRATION_DIR` 指定的标定目录均位于临时目录。控制转发地址与模拟器的控制监听隔离，验收核对控制请求及入队数量均为零。

主窗先显示 `IDLE` 和记录 42 的检测统计。Qt 报告最后一个窗口关闭并退出后，标准库客户端连接同一 API 进程与记录，继续验证断流过期和重连。测试打印实际命令和进程 ID，临时目录内的 `original-hmi.log`、`original-hmi.png` 和 `consumer.jsonl` 分别记录窗口事件、界面读数和独立回执。完整接口回归可运行 `python -m pytest -s tests/test_grinding_monitor.py`。
