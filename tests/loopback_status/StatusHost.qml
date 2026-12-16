// Test window. No backend, simulator, control actions or worker startAll.
import QtQuick
import QtQuick.Controls
import "./Api" as Api
import "./cores" as Cores
import "./datas" as Datas
import "./menu/states" as States
import "./dialogs" as Dialogs

ApplicationWindow {
    id: host
    visible: true
    width: 1480
    height: 920
    color: "#090f18"
    property var panel
    readonly property bool busy: panel ? panel.statePageCore.refreshing : true
    readonly property string message: panel ? panel.statePageCore.actionMessage : ""
    readonly property string sample: JSON.stringify(Datas.StatusDatas.lastMessage)
    readonly property double received: Datas.StatusDatas.lastMsgTs
    readonly property bool errorVisible: errors.visible
    readonly property string errorText: Cores.CoreError.globErrorText
    readonly property bool opened: panel ? panel.opened : false
    Component { id: stateComponent; States.StatePage {} }
    Dialogs.GlobErrorDialog { id: errors }
    function dismissError() { errors.accept() }
    function showPage() { panel.open() }
    Component.onCompleted: {
        Cores.CoreSettings.apiHost = "127.0.0.1"
        Cores.CoreSettings.apiPort = loopPort
        Api.ApiClient.root = host
        Api.ApiClient.showError = function(msg) { Cores.CoreError.showError(msg) }
        Api.ApiClient.setBase(Api.Urls.base())
        panel = stateComponent.createObject(host.contentItem)
    }
}
