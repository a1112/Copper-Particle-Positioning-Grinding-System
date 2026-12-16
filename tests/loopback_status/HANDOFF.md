# Qt Quick 状态页只读验收交接

基线 `18ef44ffbf5e6c853c4c7c84faf7bae392a08e28`。本目录保存本轮增量源码补丁和离屏测试，应用入口文件保持原样。

- `StatusHost.qml` 在独立窗口加载 `app/ui/qml/menu/states/StatePage.qml`。`qt_ui.py` 用 PySide6 6.8.3 点击刷新，合成服务只读 127.0.0.1 的 `/status` 与 `/data/tasks/state`。
- 2026-12-12 两轮均对照原版、已有补丁和候选。原版把登录 HTML 显示为刷新成功，已有补丁仍接收错误 JSON。候选在 7 个步骤中只采纳首个 IDLE 和恢复后的 FAULT，5 次异常均提示错误、显示“未核实”并保留最后有效样本及时间戳。
- 在基线副本中先应用已有的 `Copper-status-json.patch`，再应用本目录的 `Copper-status-guard.patch`。前置补丁未重复提交。2026-12-16 已复核 4 个结果文件及两份测试源码的摘要，均与验收版一致，未重跑 Qt。
- 在本目录执行下列命令。构建根目录需含 `cu-final/build.json` 和 `cu-final/app/ui/qml/`，环境中需有 Python 3.12 和 PySide6。

```sh
python3 -I -B qt_ui.py "$BUILDS" "$NEW_OUTPUT" cu-final
```

完整步骤、前置补丁和截图见私有交付 `a1112-ui-evidence-20261212.zip` 的 README 和 `--only cu`。未测整套主窗口、后台工作器、WebSocket 或设备。三个版本均出现 `CoreStyle.qml` 第 66 行主题警告。下一步单独核对任务数据为空时顶栏仍显示“就绪”的语义。
