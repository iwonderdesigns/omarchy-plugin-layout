import QtQuick
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// A layout as loading it would leave it: each screen with its workspaces drawn
// small, and an app's icon on every window. The helper's view command has worked
// out where everything goes, as fractions of the screen.
Column {
  id: root

  property var view: null
  required property var strings
  readonly property int columns: Math.max(1, Math.floor((width + gap) / (Style.space(130) + gap)))
  readonly property int gap: Style.space(12)
  readonly property real thumbWidth: Math.floor((width - gap * (columns - 1)) / columns)

  spacing: Style.space(14)

  function iconSource(name) {
    var value = String(name || "")
    var found = value.charAt(0) === "/" ? Util.fileUrl(value) : value !== "" ? Quickshell.iconPath(value, true) : ""
    return found || Quickshell.iconPath("application-x-executable", true)
  }

  function screenName(screen) {
    if (screen.hidden) return strings.t("hiddenWorkspaces")
    return screen.internal ? strings.t("laptopScreen") : screen.description || screen.name
  }

  component PlainText: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
  }

  PlainText {
    visible: text !== ""
    width: parent.width
    text: root.view?.description ?? ""
    font.pixelSize: Style.font.bodySmall
    opacity: 0.75
    wrapMode: Text.Wrap
  }

  Repeater {
    model: root.view?.screens ?? []

    Column {
      id: screen
      required property var modelData
      width: root.width
      spacing: Style.space(8)

      Rectangle {
        width: parent.width
        height: screenTitle.implicitHeight + Style.space(10)
        radius: Style.cornerRadius
        color: Util.alpha(Commons.Color.popups.text, 0.10)

        PlainText {
          id: screenTitle
          anchors.left: parent.left
          anchors.leftMargin: Style.space(12)
          anchors.right: connector.left
          anchors.rightMargin: Style.space(10)
          anchors.verticalCenter: parent.verticalCenter
          text: root.screenName(screen.modelData)
          font.pixelSize: Style.font.bodySmall
          font.bold: true
        }
        PlainText {
          id: connector
          anchors.right: parent.right
          anchors.rightMargin: Style.space(12)
          anchors.verticalCenter: parent.verticalCenter
          text: screen.modelData.hidden ? "" : screen.modelData.connected ? screen.modelData.name : root.strings.t("notConnected")
          font.pixelSize: Style.font.caption
          opacity: 0.55
        }
      }

      Grid {
        columns: root.columns
        columnSpacing: root.gap
        rowSpacing: Style.space(10)

        Repeater {
          model: screen.modelData.workspaces

          Column {
            id: workspace
            required property var modelData
            width: root.thumbWidth
            spacing: Style.space(4)

            Row {
              width: parent.width
              spacing: Style.space(6)

              PlainText {
                id: number
                width: Math.min(implicitWidth, parent.width - (showing.visible ? showing.width + parent.spacing : 0))
                text: workspace.modelData.label
                color: workspace.modelData.visible ? Commons.Color.accent : Commons.Color.popups.text
                font.pixelSize: Style.font.bodySmall
                font.bold: true
              }
              PlainText {
                id: showing
                visible: workspace.modelData.visible
                anchors.baseline: number.baseline
                text: root.strings.t("showing")
                color: Commons.Color.accent
                font.pixelSize: Style.font.caption
              }
            }

            Rectangle {
              id: thumb
              width: parent.width
              height: Math.round(width / Math.min(3, Math.max(0.5, workspace.modelData.aspect)))
              radius: Math.min(Style.cornerRadius, Style.space(6))
              color: Util.alpha(Commons.Color.popups.text, 0.05)
              border.width: 1
              border.color: workspace.modelData.visible ? Commons.Color.accent : Util.alpha(Commons.Color.popups.text, 0.25)

              Item {
                id: area
                anchors.fill: parent
                anchors.margins: Style.space(3)
                clip: true
                // Positions are the screen's own, whichever way the language reads.
                LayoutMirroring.enabled: false
                LayoutMirroring.childrenInherit: true

                Repeater {
                  model: workspace.modelData.windows

                  Rectangle {
                    id: tile
                    required property var modelData
                    x: Math.round(modelData.x * area.width)
                    y: Math.round(modelData.y * area.height)
                    width: Math.max(Style.space(6), Math.round(modelData.w * area.width))
                    height: Math.max(Style.space(6), Math.round(modelData.h * area.height))
                    radius: Math.min(Style.cornerRadius, Style.space(3))
                    // A floating window covers what is under it.
                    color: Qt.tint(Commons.Color.popups.background,
                      Util.alpha(Commons.Color.popups.text, tileMouse.containsMouse ? 0.28 : modelData.floating ? 0.22 : 0.14))
                    border.width: 1
                    border.color: Util.alpha(Commons.Color.popups.text, 0.3)

                    Image {
                      anchors.centerIn: parent
                      width: Math.round(Math.min(Style.space(28), tile.width * 0.75, tile.height * 0.75))
                      height: width
                      sourceSize: Qt.size(Style.space(56), Style.space(56))
                      source: root.iconSource(tile.modelData.icon)
                      fillMode: Image.PreserveAspectFit
                      asynchronous: true
                    }

                    MouseArea {
                      id: tileMouse
                      anchors.fill: parent
                      hoverEnabled: true
                      acceptedButtons: Qt.NoButton
                    }
                    PanelToolTip {
                      visible: tileMouse.containsMouse
                      text: tile.modelData.title && tile.modelData.title !== tile.modelData.name
                        ? tile.modelData.name + "\n" + tile.modelData.title : tile.modelData.name
                    }
                  }
                }
              }
            }

            PlainText {
              width: parent.width
              text: workspace.modelData.windows.map(function(w) { return w.name }).join(", ")
              font.pixelSize: Style.font.caption
              opacity: 0.6
            }
          }
        }
      }
    }
  }
}
