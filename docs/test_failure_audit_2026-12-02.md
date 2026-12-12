# 2026-12-02 离线失败复核

复核范围沿用上一轮全量审计的 T01–T15。基线在修复前重新运行，结果为 **32 通过、15 失败**，失败 ID 与上一轮一致。采用隔离 SQLite 并加载正常 API 路由后，五项直接恢复，四项得以继续执行到之前被缺表遮挡的断言。首轮全套 **49 通过、2 项明确待修，退出码 0**。两项待修均实际返回 404，由严格 `xfail` 保留。两轮运行范围限于临时 SQLite、目录、日志缓冲、进程内客户端和回环仿真。

[完整基线日志](/private/tmp/copper-test-audit.JjS6kG/baseline.txt:437) · [仅换夹具的中间结果](/private/tmp/copper-test-audit.JjS6kG/fixtures-only.txt:120) · [新增回归用例的修复前失败](/private/tmp/copper-test-audit.JjS6kG/before-code.txt:65) · [首轮 pytest 收据](/private/tmp/copper-test-audit.JjS6kG/after-full.txt:83) · [上一轮 45 项全量审计](/private/tmp/copper-audit.cG5OWD/project-audit-2026-12-02.md:1)

## HTTP 入口、图像与运动

| 项目 | 基线和根因 | 离线复测和仍缺条件 |
| --- | --- | --- |
| T01 `test_root_docs_hint` | `GET /` 返回 404，Swagger UI 原来独立可访问。 | **产品代码已修，测试通过。** 根路径返回文档和 OpenAPI 链接，文档链接也实测 200。两进程冒烟读到同一回执。 [路由](../app/server/api/api_core.py#L8) · [用例](../tests/test_api_http.py#L32) |
| T02 `test_list_test_images` | `GET /test/images` 返回 404。菜单中的旧测试图像对话框未绑定客户端，离线主窗口中默认按钮可点，旧选图按钮无法启用。 | **只读目录和显式选图已修。** 菜单打开即读取目录，选定文件后在对话框内只读预览。离线 QML 验证了目录失败提示和预览重试。工作台图像由 `GET /image/test` 提供，默认加载条件见下文。 [样本路由](../app/server/api/api/api_test.py#L36) · [菜单](../app/ui/qml/menu/MainMenu.qml#L85) · [修复前 QML](/private/tmp/copper-qml-diagnostics.HUtJbV/baseline-entry.txt:50) |
| T03 `test_motion_endpoints_noop_ok` | `/motion/home` 和 `/motion/set_work_origin` 都返回 404。旧夹具期望缺少控制器时也回成功，现行 QML 经 `POST /control` 传动作名。 | **旧断言已替换，现行接口测试通过。** 纯仿真明确拒绝两条动作，临时队列分别写入类型 6、7，回执 ID 与唯一待执行记录对应。复测时也确认旧路由仍 404。实体回零和工件原点等待授权工位、轴及原点基准与位置回读。 [调用方](../app/ui/qml/Api/ApiClient.qml#L46) · [替代用例](../tests/test_api_http.py#L103) |

## 配置、材料建档与任务读取

| 项目 | 基线和根因 | 离线复测和仍缺条件 |
| --- | --- | --- |
| T04 `test_config_settings_bundle` | `/config/settings` 返回 500，初始夹具无 `param_settings`。建表后得到 200，旧断言仍错误地用模板文件名 `process_auto` 作为类别 ID。模板声明 `id: process`。 | **夹具和过时断言已修，测试通过。** 验证三类配置、`by_auto.process` 的运动和主轴分组及刀具列表。部署时需用对应版本模板与已有参数快照验证设置页。 [模板](../configs/template/configs/process_auto.yaml#L1) · [用例](../tests/test_api_http.py#L141) |
| T05 `test_settings_parameters_roundtrip` | 缺 `param_settings`。建表后断言仍假定旧类别与字段。另通过 SQLite 触发器复现保存、导入均返回 500，但原参数已被覆盖。 | **夹具、断言和产品事务已修，测试通过。** 保存、读取、导出和导入都通过，保存及导入各有一条待执行任务。注入失败时两个入口均保留原配置，解除故障重试后才提交新值及一条任务。需在隔离 MySQL 的事务表复验，再由执行器核对设备归属、任务终态与实际应用参数。 [事务边界](../app/server/api/api/api_settings.py#L48) · [失败和重试用例](../tests/test_api_http.py#L240) |
| T06 `test_tool_list_endpoint` | 测试夹具没注册 `api_tool` 路由，测试返回 404。正常入口已有该注册。 | **夹具已修，测试通过。** 由正式入口的注册函数挂载路由，临时插入一把刀具验证真实序列化。部署复查需目标刀具表与合法样本。 [正常注册](../app/server/run_api.py#L36) · [用例](../tests/test_api_http.py#L330) |
| T07 `test_capture_endpoint_creates_record` | 测试准备阶段缺 `hardware_task_queue`，未进入 `POST /capture`。 | **夹具已修，测试通过。** 正常接口创建临时记录和目录，队列为空，覆盖建档这一步。相机触发、实际产物与同一记录 ID 的关联需目标相机、匹配 SDK 和隔离执行器。 [建档](../app/server/api/api/api_data.py#L251) · [用例](../tests/test_api_http.py#L361) |
| T08 `test_task_state_command_filter_by_record` | 测试准备阶段缺 `hardware_task_queue`。 | **夹具已修，测试通过。** 两次 REST 查询分别返回记录 1 的任务 1001 和记录 2 的任务 1002。告警及执行阶段的记录过滤另需隔离库里的跨记录告警与阶段样本。 [汇总](../app/server/api/api/api_data.py#L370) · [用例](../tests/test_api_http.py#L380) |

## 状态映射、队列与协议

| 项目 | 基线和根因 | 离线复测和仍缺条件 |
| --- | --- | --- |
| T09 `test_production_status_source_build` | SQLite 执行生产 MySQL DDL，报 `near "ON": syntax error`。隔离建表后，旧夹具只填工作坐标，状态源读取相对坐标，旧断言得到 0.0。 | **夹具已修，测试通过。** 使用不同的工作与相对坐标样本，实测状态标记为 `status_table`，显示来源为相对坐标，主轴和刀径映射正确。现场需同一时刻的状态行和工控端坐标回读，以核实坐标系、单位、轴方向及缺列时的显示。 [状态映射](../app/controller/http_common/status.py#L174) · [用例](../tests/test_http_sim_production.py#L12) |
| T10 `test_task_queue_writer_enqueue` | SQLite 同样在 MySQL 的时间字段定义处报错。 | **夹具已修，测试通过。** 旧通用 `enqueue` 仍能写入一条待执行任务，默认类型、名称、设备号和原动作参数均有断言。目标库与执行器需核对通用类型的实际消费合同。 [用例](../tests/test_http_sim_production.py#L48) |
| T11 `test_task_queue_writer_control_action` | 建表前报相同 MySQL DDL 错误。夹具修正后读到队列列 `workpiece_id=NULL`，JSON 中已是 5。 | **产品代码已修，测试通过。** 表包含此列时工件 ID 同时写入队列列和 JSON，记录 ID 仍为 9，回执主键与落库行一致。现场需隔离 MySQL 实际列定义、目标执行器的记录归属和同一任务 ID 的终态。 [队列写入](../app/controller/http_common/tasks.py#L152) · [用例](../tests/test_http_sim_production.py#L67) |
| T12 `test_serialize_fallback_non_mapping` | 自定义顶层对象被序列化为 JSON 字符串 `"<custom>"`，字典消费者无法取得 `value`。 | **产品代码已修，测试通过。** 顶层对象回退为 `{"value":"<custom>"}`，普通标量、列表、可转字典对象及嵌套回退各有对照。采用 gRPC 的外部端需用客户端和服务端实际版本核对降级载荷。 [序列化](../app/rpc/common.py#L21) · [用例](../tests/test_rpc_common.py#L56) |

## 日志和任务 WebSocket

| 项目 | 基线和根因 | 离线复测和仍缺条件 |
| --- | --- | --- |
| T13 `test_ws_logs_history_and_append` | 旧写入接口 `/test/log` 返回 404。改用 `/bridge/logs` 后复现空历史后的首批新增仍发成 `history`。原 `sendServerLog` 在 QML、Python、C++ 源码中只有定义，主窗口启动链只启动订阅。 | **流测试通过，历史调试方法已清理。** `POST /bridge/logs` 投递后，主窗口经 `/ws/logs` 收到新增记录。旧写入路径仍为 404。 [主窗口订阅入口](../app/ui/qml/works/Works.qml#L8) · [WS 用例](../tests/test_ws_logs.py#L6) · [QML 用例](../tests/test_qml_diagnostics.py#L173) |
| T14 `test_ws_logs_history_on_buffer_reset` | 原用例先调用 `/test/log` 并遇到 404。隔离缓冲后复现重置可推送空快照，但下一条日志仍被当作 `history`。原可见的“清空服务器”按钮会请求不存在的 `/test/log/clear`。 | **协议和界面已修，服务器清空待定。** 主窗口禁用服务器清空并说明原因。点击本地清屏后旧记录从当前窗口消失，临时服务器缓冲仍有原记录，订阅继续收到下一条新增。旧清空接口仍是严格预期失败。 [日志控件](../app/ui/qml/views/log/LogHead.qml#L109) · [协议用例](../tests/test_ws_logs_reset.py#L7) · [服务端 404](/private/tmp/copper-qml-diagnostics.HUtJbV/still-open-404.txt:10) |
| T15 `test_ws_tasks_state_emits_changes` | 测试准备阶段缺 `hardware_task_queue`，没有消费有效的任务 WS 变更。旧接收循环也没有给阻塞接收设置超时。 | **夹具已修，测试通过。** 同一记录从空命令列表变为待执行，再用临时队列模拟消费者写入执行中。WS 回报同一个任务 ID、记录 ID 和状态，接收有超时。现场需真实消费者在隔离队列写入最终成功或失败并核对同一 ID。 [用例](../tests/test_ws_tasks_state.py#L10) · [接收超时](../tests/conftest.py#L92) |

## 界面复验与服务端待定项

离线主窗口用实际主菜单、对话框、日志控件和回环 HTTP、WebSocket 验证。选图时先检查打开目录和选中操作均未请求图片，只有点击“预览所选”才按文件名读取。模拟单图 404 与目录 503，确认对话框显示可重试的提示。日志用例确认本地清屏不影响服务器缓冲及后续订阅。两项缺少后端能力的按钮不可用，界面未发送旧的写入、清空或测试图加载请求。跟进后的全套运行结果为 **51 通过、2 项严格预期失败**。 [QML 测试](../tests/test_qml_diagnostics.py#L173) · [运行收据](/private/tmp/copper-qml-diagnostics.HUtJbV/full.txt) · [选图截图](/private/tmp/copper-qml-diagnostics.HUtJbV/verified-qml/test_diagnostic_menu_and_log_c0/selected-image.png) · [日志截图](/private/tmp/copper-qml-diagnostics.HUtJbV/verified-qml/test_diagnostic_menu_and_log_c0/log-controls.png) · [目录错误截图](/private/tmp/copper-qml-diagnostics.HUtJbV/verified-qml/test_diagnostic_menu_and_log_c0/image-catalog-error.png)

- **默认测试图片。** `POST /test/load_default` 仍返回 404。默认样本的来源、文件和使用条件待确认，当前可在随仓样本列表中显式选图。 [严格预期失败](../tests/test_api_http.py#L83) · [对话框](../app/ui/qml/dialogs/TestImagesDialog.qml#L29)
- **服务器日志清空。** `POST /test/log/clear` 仍返回 404。服务端需明确有权清空的角色、保留范围及快照语义，当前可清空本地显示。 [严格预期失败](../tests/test_ws_logs_reset.py#L24)

## 可复跑证据与现场验收

- 使用装有项目测试依赖的解释器执行 `python -m pytest -vv -rx`。测试配置在收集前指定本机 SQLite，每用例从 ORM 模型复制临时表，仅在这些表上适配 MySQL 方言并隔离建档目录。真实 MySQL 模型和配置模板沿用现有版本。 [夹具](../tests/conftest.py#L17) · [跟进后的全套结果](/private/tmp/copper-qml-diagnostics.HUtJbV/full.txt)
- 使用 `python -m pytest -s tests/test_qml_diagnostics.py` 单独复跑界面。用例以鼠标事件驱动主菜单和按钮，截图写入 pytest 的临时用例目录。 [界面用例](../tests/test_qml_diagnostics.py#L174)
- 执行 `python scripts/smoke_api.py` 会在回环地址启动项目 API 和 `--disable-db` 仿真控制器。实测文档入口、样本目录、8 个控制回执、控制器重启前后 `UNKNOWN → RUNNING → OFFLINE → IDLE`、日志历史及 3 条新增日志。 [项目冒烟入口](../scripts/smoke_api.py#L18) · [两进程冒烟日志](/private/tmp/copper-test-audit.JjS6kG/smoke.txt:1)
- **现场联锁与动作执行待验。** 条件包括获授权的目标工位和操作员、对应软件与 PLC 版本及设备 ID、隔离 MySQL 和真实队列表定义、执行器终态，以及同一轮 PLC 急停输入、复位许可、轴和主轴状态回读。现场记录需对应同一任务 ID，并覆盖急停、输入释放、显式复位及后续新指令的顺序。 [现场验收约定](http_bridge.md#L48)
