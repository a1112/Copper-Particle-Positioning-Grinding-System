import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

import "../../cores" as Cores
import "../../datas" as Datas
import "../../works" as Works
import "../../components/btns" as Btns
import "../../components/Base" as BaseComponents
import "../../components/Card"

/* 日志列表表头
 * 提供连接状态指示、等级筛选下拉框以及自动滚动开关。
 */
CardHead {
  id: root
  implicitHeight: headerLayout.implicitHeight
  Layout.preferredHeight: implicitHeight
  Layout.fillWidth: true

  property bool autoScroll: true

  ListModel {
    id: levelOptions
    ListElement { text: qsTr("全部"); value: "ALL" }
    ListElement { text: qsTr("INFO 及以上"); value: "INFO" }
    ListElement { text: qsTr("WARN 及以上"); value: "WARN" }
    ListElement { text: qsTr("ERROR"); value: "ERROR" }
  }

  ColumnLayout {
    id: headerLayout
    anchors.fill: parent
    spacing: 4

    RowLayout {
      Layout.fillWidth: true
      spacing: 10

      BaseComponents.CardTitleLabel {
        text: qsTr("日志")
      }

      Rectangle {
        width: 10
        height: 10
        radius: 5
        color: Datas.LogDatas.connected ? Cores.CoreStyle.success : Cores.CoreStyle.danger
      }

      Label {
        text: Datas.LogDatas.connected ? qsTr("已连接") : qsTr("未连接")
        color: Datas.LogDatas.connected ? Cores.CoreStyle.success : Cores.CoreStyle.danger
      }

      Label {
        text: qsTr("显示等级")
        color: Cores.CoreStyle.muted
      }

      BaseComponents.ComboBoxBase {
        id: levelCombo
        model: levelOptions
        textRole: "text"
        valueRole: "value"
        Layout.preferredWidth: 150

        function syncFromFilter() {
          var value = String(Datas.LogDatas.levelFilter || "ALL").toUpperCase()
          var idx = 0
          for (var i = 0; i < levelOptions.count; ++i) {
            if (String(levelOptions.get(i).value || "").toUpperCase() === value) {
              idx = i
              break
            }
          }
          if (currentIndex !== idx)
            currentIndex = idx
        }

        onActivated: {
          var element = levelOptions.get(currentIndex)
          Datas.LogDatas.levelFilter = element ? element.value : "ALL"
        }

        Component.onCompleted: syncFromFilter()
      }

      Connections {
        target: Datas.LogDatas
        function onLevelFilterChanged() {
          levelCombo.syncFromFilter()
        }
      }

      Item { Layout.fillWidth: true }

      BaseComponents.CheckDelegateBase {
        text: qsTr("自动滚动")
        checked: root.autoScroll
        onCheckedChanged: root.autoScroll = checked
      }
    }

    RowLayout {
      Layout.fillWidth: true
      spacing: 8

      Btns.ActionButton {
        text: qsTr("\u6e05\u7a7a\u672c\u5730")
        Layout.minimumWidth: implicitWidth + leftPadding + rightPadding
        ToolTip.visible: hovered
        ToolTip.text: qsTr("\u4ec5\u6e05\u7a7a\u5f53\u524d\u7a97\u53e3\u7684\u65e5\u5fd7\u663e\u793a")
        onClicked: Works.LogsWork.clearLocalLogs()
      }

      Btns.ActionButton {
        text: qsTr("\u6e05\u7a7a\u670d\u52a1\u5668")
        Layout.minimumWidth: implicitWidth + leftPadding + rightPadding
        enabled: false
        opacity: 0.5
      }

      Label {
        Layout.fillWidth: true
        color: Cores.CoreStyle.muted
        wrapMode: Text.Wrap
        text: qsTr("\u670d\u52a1\u5668\u65e5\u5fd7\u6682\u4e0d\u652f\u6301\u6e05\u7a7a")
      }
    }
  }
}
