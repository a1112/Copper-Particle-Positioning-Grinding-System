import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../../../cores" as Cores

Label {
  font.pointSize: 15
  Layout.preferredWidth: Math.max(50, implicitWidth)
  Layout.alignment: Qt.AlignLeft | Qt.AlignVCenter
  elide: Text.ElideRight
  color: Cores.CoreStyle.muted
}
