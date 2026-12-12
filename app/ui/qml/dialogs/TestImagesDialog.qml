import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "../Api" as Api
import "../cores" as Cores

Dialog {
  id: testDialog
  objectName: "testImagesDialog"
  title: qsTr("\u6d4b\u8bd5\u56fe\u7247\u9009\u62e9")
  parent: Overlay.overlay
  anchors.centerIn: parent
  modal: true
  width: Math.min(920, parent ? parent.width - 48 : 920)
  height: Math.min(600, parent ? parent.height - 48 : 600)

  background: Rectangle {
    color: Cores.CoreStyle.surface
    border.color: Cores.CoreStyle.border
    radius: 8
  }

  property string selectedImage: ""
  property string previewName: ""
  property string catalogError: ""
  property bool loadingCatalog: false
  property int catalogRequest: 0

  onOpened: refreshImages()
  onClosed: {
    ++catalogRequest
    samplePreview.source = ""
  }

  function refreshImages() {
    const request = ++catalogRequest
    imagesModel.clear()
    imageList.currentIndex = -1
    selectedImage = ""
    previewName = ""
    samplePreview.source = ""
    catalogError = ""
    loadingCatalog = true

    Api.ApiClient.listTestImages(function(response) {
      if (request !== catalogRequest)
        return
      loadingCatalog = false
      if (!response || !Array.isArray(response.files)) {
        catalogError = qsTr("\u6837\u672c\u5217\u8868\u683c\u5f0f\u65e0\u6548\uff0c\u8bf7\u91cd\u8bd5\u3002")
        return
      }
      for (const filename of response.files)
        imagesModel.append({ filename: filename })
    }, function(status) {
      if (request !== catalogRequest)
        return
      loadingCatalog = false
      catalogError = status >= 400
          ? qsTr("\u65e0\u6cd5\u8bfb\u53d6\u6837\u672c\u5217\u8868\uff08HTTP %1\uff09\uff0c\u8bf7\u91cd\u8bd5\u3002").arg(status)
          : qsTr("\u65e0\u6cd5\u8fde\u63a5\u6837\u672c\u670d\u52a1\uff0c\u8bf7\u91cd\u8bd5\u3002")
    })
  }

  function previewSelectedImage() {
    if (!selectedImage)
      return
    previewName = selectedImage
    samplePreview.source = ""
    samplePreview.source = Api.Urls.api("/test/images/" + encodeURIComponent(previewName))
  }

  contentItem: ColumnLayout {
    spacing: 12

    RowLayout {
      Layout.fillWidth: true
      Layout.fillHeight: true
      spacing: 12

      Frame {
        Layout.preferredWidth: testDialog.availableWidth * 0.36
        Layout.fillHeight: true

        ListView {
          id: imageList
          anchors.fill: parent
          clip: true
          currentIndex: -1
          model: ListModel { id: imagesModel }
          ScrollBar.vertical: ScrollBar {}

          delegate: ItemDelegate {
            required property int index
            required property string filename
            width: ListView.view.width
            text: filename
            highlighted: filename === testDialog.selectedImage
            onClicked: {
              imageList.currentIndex = index
              testDialog.selectedImage = filename
            }
          }
        }

        Label {
          anchors.fill: parent
          anchors.margins: 8
          visible: testDialog.loadingCatalog || imagesModel.count === 0
          horizontalAlignment: Text.AlignHCenter
          verticalAlignment: Text.AlignVCenter
          wrapMode: Text.Wrap
          text: testDialog.loadingCatalog ? qsTr("\u6b63\u5728\u8bfb\u53d6\u6837\u672c\u5217\u8868\u2026")
              : testDialog.catalogError || qsTr("\u6ca1\u6709\u53ef\u7528\u7684\u6d4b\u8bd5\u56fe\u7247\u3002")
        }
      }

      Frame {
        Layout.fillWidth: true
        Layout.fillHeight: true

        ColumnLayout {
          anchors.fill: parent

          Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            Image {
              id: samplePreview
              objectName: "sampleImagePreview"
              anchors.fill: parent
              asynchronous: true
              cache: false
              fillMode: Image.PreserveAspectFit
              sourceSize: Qt.size(960, 720)
            }

            Label {
              anchors.fill: parent
              anchors.margins: 8
              visible: samplePreview.status !== Image.Ready
                       && (testDialog.previewName.length > 0 || imagesModel.count > 0)
              horizontalAlignment: Text.AlignHCenter
              verticalAlignment: Text.AlignVCenter
              wrapMode: Text.Wrap
              text: {
                if (!testDialog.previewName)
                  return qsTr("\u8bf7\u4ece\u5217\u8868\u9009\u62e9\u56fe\u7247\uff0c\u518d\u70b9\u51fb\u201c\u9884\u89c8\u6240\u9009\u201d\u3002")
                if (samplePreview.status === Image.Error)
                  return qsTr("\u65e0\u6cd5\u9884\u89c8\u8fd9\u5f20\u56fe\u7247\uff0c\u8bf7\u91cd\u8bd5\u6216\u9009\u62e9\u5176\u4ed6\u56fe\u7247\u3002")
                return qsTr("\u6b63\u5728\u52a0\u8f7d\u9884\u89c8\u2026")
              }
            }
          }

          Label {
            Layout.fillWidth: true
            visible: testDialog.previewName.length > 0
            text: testDialog.previewName
            elide: Text.ElideMiddle
          }
        }
      }
    }

    Label {
      Layout.fillWidth: true
      color: Cores.CoreStyle.muted
      wrapMode: Text.Wrap
      text: imagesModel.count > 0
            ? qsTr("\u670d\u52a1\u7aef\u6682\u672a\u63d0\u4f9b\u9ed8\u8ba4\u56fe\uff0c\u8bf7\u4ece\u5217\u8868\u9009\u56fe\u3002")
            : qsTr("\u670d\u52a1\u7aef\u6682\u672a\u63d0\u4f9b\u9ed8\u8ba4\u56fe\u3002")
    }

    RowLayout {
      Layout.fillWidth: true
      Button {
        text: qsTr("\u5237\u65b0\u5217\u8868")
        enabled: !testDialog.loadingCatalog
        onClicked: testDialog.refreshImages()
      }
      Button {
        text: qsTr("\u52a0\u8f7d\u9ed8\u8ba4")
        enabled: false
      }
      Button {
        text: qsTr("\u9884\u89c8\u6240\u9009")
        enabled: !testDialog.loadingCatalog && testDialog.selectedImage.length > 0
        onClicked: testDialog.previewSelectedImage()
      }
      Item { Layout.fillWidth: true }
      Button {
        text: qsTr("\u5173\u95ed")
        onClicked: testDialog.close()
      }
    }
  }
}
