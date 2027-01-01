import QtQuick
import QtQuick.Controls as Controls
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// The saved layouts, in a card under a bar icon. scripts/layouts.py reads and
// moves the windows; this shows what it reports and passes on what was asked.
BarWidget {
  id: root
  moduleName: "iwonderdesigns.layout"

  readonly property string helper: decodeURIComponent(String(Qt.resolvedUrl("scripts/layouts.py")).replace(/^file:\/\//, ""))
  property string version: ""
  property var layouts: []
  property var currentMonitorSetup: null
  property string error: ""

  // "" shows the list, "new" the form for a new layout, an id that layout's.
  property string editing: ""
  property string confirming: ""
  // The layout being previewed, as the helper describes it, or null.
  property var viewing: null
  readonly property var texts: strings
  readonly property bool listing: editing === "" && viewing === null
  property string updated: ""
  property string pendingUpdate: ""
  property int cursor: -1
  // A layout is loading, or its windows are still being waited for.
  property bool busy: false
  // What the load is doing, as the helper tells it.
  property var progress: null
  readonly property string monitorName: root.QsWindow.window?.screen?.name ?? ""
  // Saving the form would record the windows, which are on the move while busy.
  readonly property bool savesWindows: editing === "new" || pendingUpdate !== ""

  property bool popupOpen: false
  // open, close and opened let a key binding toggle the card:
  // omarchy-shell shell toggle iwonderdesigns.layout
  readonly property bool opened: popupOpen
  function open() { popupOpen = true }
  function close() { popupOpen = false }
  onPopupOpenChanged: {
    if (!popupOpen) return
    editing = ""
    viewing = null
    confirming = ""
    updated = ""
    pendingUpdate = ""
    error = ""
    cursor = -1
    refresh()
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // The version that is running, from the manifest beside this file.
  FileView {
    path: decodeURIComponent(String(Qt.resolvedUrl("manifest.json")).replace(/^file:\/\//, ""))
    printErrors: false
    onLoaded: {
      try { root.version = String(JSON.parse(text()).version || "") } catch (e) { root.version = "" }
    }
  }

  function refresh() {
    if (status.running) status.again = true
    else status.running = true
  }

  function receive(text) {
    var reply
    try { reply = JSON.parse(text) } catch (e) { return false }
    error = reply.ok ? "" : String(reply.error)
    if (reply.ok) {
      var selected = layouts[cursor]
      layouts = reply.layouts
      if (selected) cursor = layouts.findIndex(function(layout) { return layout.id === selected.id })
      currentMonitorSetup = reply.currentMonitorSetup || null
    }
    return reply.ok === true
  }

  function change(args, done) {
    if (changer.running) return
    changer.done = done
    changer.command = [helper].concat(args)
    changer.running = true
  }

  // On its own, so that a reloading shell can't stop it with windows half moved.
  function load(id) {
    if (busy) return
    close()
    Quickshell.execDetached([helper, "load", id, strings.t("missingTitle"), strings.t("failed")])
  }

  function update(id) {
    if (busy) return
    if (!currentMonitorSetup) {
      editSetup(id)
      return
    }
    saveUpdate(id, "")
  }

  function saveUpdate(id, setupName) {
    change(["update", id, setupName], function() {
      showList()
      updated = id
      updatedTimer.restart()
    })
  }

  function remove(id) {
    change(["delete", id], function() {
      confirming = ""
      cursor = -1
    })
  }

  function edit(id) {
    var layout = layouts.find(function(l) { return l.id === id })
    confirming = ""
    error = ""
    pendingUpdate = ""
    setupField.text = ""
    nameField.text = layout ? layout.name : ""
    descriptionField.text = layout ? layout.description : ""
    descriptionField.cursorPosition = 0
    editing = id
    nameField.forceActiveFocus()
    nameField.selectAll()
  }

  function editSetup(updateId) {
    confirming = ""
    error = ""
    pendingUpdate = updateId
    editing = "setup"
    nameField.text = currentMonitorSetup ? currentMonitorSetup.name : ""
    nameField.forceActiveFocus()
    nameField.selectAll()
  }

  function submit() {
    var name = nameField.text.trim()
    if (name === "" || (busy && savesWindows)) return
    if (editing === "setup") {
      if (pendingUpdate !== "") saveUpdate(pendingUpdate, name)
      else change(["setup-name", name], showList)
      return
    }
    var args = (editing === "new" ? ["save"] : ["edit", editing]).concat([name, descriptionField.text.trim()])
    if (editing === "new" && !currentMonitorSetup) {
      if (setupField.text.trim() === "") return
      args.push(setupField.text.trim())
    }
    change(args, showList)
  }

  function preview(id) {
    if (viewer.running) return
    confirming = ""
    viewer.command = [helper, "view", id]
    viewer.running = true
  }

  function showList() {
    editing = ""
    viewing = null
    confirming = ""
    pendingUpdate = ""
    keys.forceActiveFocus()
  }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  Process {
    id: status
    property bool again: false
    command: [root.helper, "status"]
    stdout: StdioCollector { onStreamFinished: if (!changer.running) root.receive(text) }
    onExited: if (again) {
      again = false
      running = true
    }
  }

  Process {
    id: changer
    property var done: null
    stdout: StdioCollector { onStreamFinished: if (root.receive(text) && changer.done) changer.done() }
  }

  Process {
    id: viewer
    stdout: StdioCollector {
      onStreamFinished: {
        var reply
        try { reply = JSON.parse(text) } catch (e) { return }
        root.error = reply.ok ? "" : String(reply.error)
        // A form may have been opened meanwhile.
        if (!reply.ok || !root.popupOpen || root.editing !== "") return
        list.contentY = 0
        root.viewing = reply
      }
    }
  }

  // Loads run on their own, and may have been started from another monitor's bar
  // or before the shell reloaded, so the helper's lock says when one is going.
  Process {
    id: waiter
    property bool again: false
    property bool ready: false
    command: [root.helper, "wait"]
    running: true
    stdout: SplitParser {
      onRead: function(line) {
        try { root.busy = JSON.parse(line).busy === true } catch (e) {}
        waiter.ready = true
      }
    }
    onExited: {
      root.busy = false
      root.progress = null
      ready = true
      if (root.popupOpen) root.refresh()
      if (again) {
        again = false
        running = true
      }
    }
  }
  FileView {
    id: progressFile
    // The first wait creates the file.
    path: waiter.ready ? (Quickshell.env("XDG_RUNTIME_DIR") || "/tmp") + "/iwonderdesigns.layout.busy.lock" : ""
    watchChanges: true
    printErrors: false
    // Caught halfway through a write it doesn't parse, and another change follows.
    onLoaded: try { root.progress = JSON.parse(text()) } catch (e) {}
    onFileChanged: {
      reload()
      if (waiter.running) waiter.again = true
      else waiter.running = true
    }
  }

  Timer { id: updatedTimer; interval: 1500; onTriggered: root.updated = "" }

  // Windows moving while the card is open can change which layout is active.
  Timer { id: settle; interval: 200; onTriggered: root.refresh() }
  Connections {
    target: Hyprland
    enabled: root.popupOpen
    function onRawEvent(event) {
      if (/^(openwindow|closewindow|movewindow|changefloatingmode|fullscreen|moveworkspace|monitor)/.test(event.name)) settle.restart()
    }
  }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.busy ? "\u{F0772}" : "󰕴"
    tooltipText: root.busy ? strings.t("loading") : strings.t("title")
    textRotation: root.busy ? spin : 0
    onPressed: root.popupOpen = !root.popupOpen

    property real spin: 0
    NumberAnimation on spin {
      from: 0
      to: 360
      duration: Style.duration(900)
      loops: Animation.Infinite
      running: root.busy && !Style.reduceMotion
    }
  }

  // What the load is doing, on the monitor it was started from. Every monitor's
  // bar has this widget, so the others keep theirs closed.
  OverlayWindow {
    id: overlay
    readonly property var opening: root.progress?.opening ?? []
    readonly property string step: root.progress?.step ?? ""

    screen: root.QsWindow.window?.screen ?? null
    shown: root.busy && root.monitorName !== "" && root.progress?.monitor === root.monitorName
    shownKeyboardFocus: WlrKeyboardFocus.None
    WlrLayershell.namespace: "iwonderdesigns-layout-progress"
    // Only to be looked at: clicks go to what is under it.
    mask: Region {}

    BorderSurface {
      id: card
      readonly property int pad: Style.space(16)
      width: Style.space(320)
      height: steps.implicitHeight + pad * 2 + borderTop + borderBottom
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.bottom: parent.bottom
      anchors.bottomMargin: Style.space(67)
      color: Util.alpha(Commons.Color.background, 0.97)
      borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius

      Column {
        id: steps
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.leftMargin: card.pad + card.borderLeft
        anchors.rightMargin: card.pad + card.borderRight
        spacing: Style.space(6)

        PlainText {
          width: parent.width
          text: strings.t("switchingTo").arg(root.progress?.layout ?? "")
          font.pixelSize: Style.font.subtitle
          font.bold: true
        }

        Repeater {
          // By number, so that a change doesn't start every spinner over.
          model: overlay.opening.length

          Step {
            required property int index
            readonly property var app: overlay.opening[index]
            done: app?.open === true
            text: strings.t(done ? "opened" : "opening").arg(app?.name ?? "")
          }
        }

        Step {
          visible: overlay.step === "arranging" || overlay.step === "settling"
          text: overlay.step === "arranging" ? strings.t("arranging").arg(root.progress?.window ?? "") : strings.t("settling")
        }
      }
    }
  }

  component Step: Row {
    id: stepRow
    property bool done: false
    property alias text: stepText.text
    width: parent.width
    spacing: Style.space(10)
    opacity: done ? 0.6 : 1

    PlainText {
      id: mark
      width: Style.space(18)
      horizontalAlignment: Text.AlignHCenter
      text: stepRow.done ? "\u{F012C}" : "\u{F0772}"
      color: Commons.Color.accent
      elide: Text.ElideNone
      rotation: stepRow.done ? 0 : button.spin
    }
    PlainText {
      id: stepText
      width: parent.width - mark.width - parent.spacing
    }
  }

  component PlainText: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    elide: Text.ElideRight
  }

  KeyboardPanel {
    id: popup
    anchorItem: root
    bar: root.bar
    owner: root
    open: root.popupOpen
    focusTarget: keys
    contentWidth: popup.fittedContentWidth(Style.space(root.viewing ? 620 : 400))
    contentHeight: popup.fittedContentHeight(header.height + Style.space(10) + body.implicitHeight
      + (footer.visible ? footer.height + Style.space(8) : 0), Style.space(root.viewing ? 760 : 560))

    PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      blocked: root.editing !== ""
      onMoveRequested: function(dx, dy) {
        if (root.viewing) {
          list.contentY = Math.max(0, Math.min(list.contentHeight - list.height, list.contentY + dy * Style.space(60)))
          return
        }
        if (dy === 0 || root.layouts.length === 0) return
        root.confirming = ""
        root.cursor = root.cursor < 0 ? (dy > 0 ? 0 : root.layouts.length - 1)
          : Math.max(0, Math.min(root.layouts.length - 1, root.cursor + dy))
      }
      onActivateRequested: {
        if (root.viewing) {
          root.load(root.viewing.id)
          return
        }
        var layout = root.layouts[root.cursor]
        if (!layout) return
        if (root.confirming === layout.id) root.remove(layout.id)
        else root.load(layout.id)
      }
      onDeleteRequested: if (root.listing && root.layouts[root.cursor]) root.confirming = root.layouts[root.cursor].id
      onCloseRequested: {
        if (root.viewing) root.showList()
        else if (root.confirming !== "") root.confirming = ""
        else root.close()
      }
      onTextKey: function(text) {
        if (text === "v" && root.listing && root.layouts[root.cursor]) root.preview(root.layouts[root.cursor].id)
      }

      Item {
        id: header
        width: parent.width
        height: Math.max(title.implicitHeight, add.height, switchButton.visible ? switchButton.height : 0)

        PanelActionButton {
          id: back
          visible: root.viewing !== null
          anchors.left: parent.left
          anchors.verticalCenter: parent.verticalCenter
          iconText: Commons.I18n.rightToLeft ? "\u{F0054}" : "\u{F004D}"
          tooltipText: strings.t("back")
          foreground: Commons.Color.popups.text
          onClicked: root.showList()
        }
        PlainText {
          id: title
          anchors.left: back.visible ? back.right : parent.left
          anchors.leftMargin: back.visible ? Style.space(6) : 0
          anchors.right: switchButton.visible ? switchButton.left : add.left
          anchors.rightMargin: Style.space(8)
          anchors.verticalCenter: parent.verticalCenter
          text: root.viewing ? root.viewing.name : root.editing === "" ? strings.t("title") : root.editing === "new" ? strings.t("newTitle")
            : root.editing === "setup" ? strings.t("setupTitle") : strings.t("editTitle")
          font.pixelSize: Style.font.subtitle
          font.bold: true
        }
        PanelActionButton {
          id: add
          visible: root.listing
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          iconText: "󰐕"
          tooltipText: strings.t("new")
          enabled: !root.busy
          foreground: Commons.Color.popups.text
          onClicked: root.edit("new")
        }
        Button {
          id: switchButton
          visible: root.viewing !== null
          anchors.right: parent.right
          anchors.verticalCenter: parent.verticalCenter
          text: strings.t("switch")
          foreground: Commons.Color.popups.text
          bordered: true
          enabled: !root.busy
          opacity: enabled ? 1 : 0.5
          onClicked: root.load(root.viewing.id)
        }
      }

      PlainText {
        id: footer
        visible: root.version !== ""
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        horizontalAlignment: Text.AlignRight
        text: strings.t("version").arg(root.version)
        font.pixelSize: Style.font.caption
        opacity: 0.45
      }

      Flickable {
        id: list
        anchors.top: header.bottom
        anchors.topMargin: Style.space(10)
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: footer.visible ? footer.top : parent.bottom
        anchors.bottomMargin: footer.visible ? Style.space(8) : 0
        contentWidth: width
        contentHeight: body.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        // A pixel of slack, as the card's height is rounded.
        interactive: contentHeight > height + 1
        Controls.ScrollBar.vertical: Controls.ScrollBar {
          id: scrollBar
          policy: list.interactive ? Controls.ScrollBar.AlwaysOn : Controls.ScrollBar.AlwaysOff
          contentItem: Rectangle {
            implicitWidth: Style.space(4)
            radius: width / 2
            color: Commons.Color.popups.text
            opacity: scrollBar.pressed ? 0.8 : scrollBar.hovered ? 0.6 : 0.4
          }
        }

        WheelScroll { flickable: list }

        Column {
          id: body
          width: list.width - (list.interactive ? scrollBar.width + Style.space(4) : 0)
          spacing: Style.space(6)

          PlainText {
            visible: root.error !== ""
            width: parent.width
            text: root.error
            color: Commons.Color.urgent
            wrapMode: Text.Wrap
            maximumLineCount: 4
          }

          PlainText {
            visible: root.busy && (root.editing === "" || root.savesWindows)
            width: parent.width
            text: strings.t("loading")
            color: Commons.Color.accent
            wrapMode: Text.Wrap
          }

          LayoutView {
            visible: root.viewing !== null
            width: parent.width
            view: root.viewing
            strings: root.texts
          }

          Item {
            visible: root.listing
            width: parent.width
            height: Math.max(setupLabel.implicitHeight, setupAction.height)

            PlainText {
              id: setupLabel
              anchors.left: parent.left
              anchors.right: setupAction.left
              anchors.rightMargin: Style.space(8)
              anchors.verticalCenter: parent.verticalCenter
              text: root.currentMonitorSetup ? strings.t("currentSetup").arg(root.currentMonitorSetup.name)
                : strings.t("unnamedSetup")
              font.pixelSize: Style.font.bodySmall
              wrapMode: Text.Wrap
            }
            PanelActionButton {
              id: setupAction
              anchors.right: parent.right
              anchors.verticalCenter: parent.verticalCenter
              iconText: "󰲶"
              tooltipText: strings.t("nameSetup")
              foreground: Commons.Color.popups.text
              onClicked: root.editSetup("")
            }
          }

          Column {
            visible: root.editing !== ""
            width: parent.width
            spacing: Style.space(8)

            TextField {
              id: nameField
              width: parent.width
              placeholderText: root.editing === "setup" ? strings.t("setupName") : strings.t("name")
              maximumLength: 60
              foreground: Commons.Color.popups.text
              onAccepted: root.submit()
              Keys.onEscapePressed: root.showList()
              KeyNavigation.tab: root.editing === "setup" ? cancelButton : descriptionField
            }
            TextField {
              id: descriptionField
              visible: root.editing !== "setup"
              width: parent.width
              placeholderText: strings.t("description")
              maximumLength: 200
              foreground: Commons.Color.popups.text
              onAccepted: root.submit()
              Keys.onEscapePressed: root.showList()
              KeyNavigation.tab: setupField.visible ? setupField : cancelButton
              KeyNavigation.backtab: nameField
            }
            TextField {
              id: setupField
              visible: root.editing === "new" && !root.currentMonitorSetup
              width: parent.width
              placeholderText: strings.t("setupName")
              maximumLength: 60
              foreground: Commons.Color.popups.text
              onAccepted: root.submit()
              Keys.onEscapePressed: root.showList()
              KeyNavigation.tab: cancelButton
              KeyNavigation.backtab: descriptionField
            }
            PlainText {
              visible: root.editing === "setup" || root.editing === "new"
              width: parent.width
              text: root.editing === "setup" ? strings.t("setupHelp")
                : root.currentMonitorSetup ? strings.t("currentSetup").arg(root.currentMonitorSetup.name) : strings.t("newSetupHelp")
              font.pixelSize: Style.font.bodySmall
              opacity: 0.75
              wrapMode: Text.Wrap
            }
            Row {
              anchors.right: parent.right
              spacing: Style.space(8)
              Button {
                id: cancelButton
                text: strings.t("cancel")
                foreground: Commons.Color.popups.text
                focusable: true
                bordered: true
                onClicked: root.showList()
                Keys.onEscapePressed: root.showList()
                KeyNavigation.tab: saveButton
              }
              Button {
                id: saveButton
                text: strings.t("save")
                foreground: Commons.Color.popups.text
                enabled: nameField.text.trim() !== "" && !changer.running && !(root.busy && root.savesWindows)
                  && !(root.editing === "new" && !root.currentMonitorSetup && setupField.text.trim() === "")
                opacity: enabled ? 1 : 0.5
                focusable: true
                bordered: true
                onClicked: root.submit()
                Keys.onEscapePressed: root.showList()
                KeyNavigation.tab: nameField
              }
            }
          }

          PlainText {
            visible: root.listing && root.layouts.length === 0 && root.error === ""
            width: parent.width
            text: strings.t("empty")
            wrapMode: Text.Wrap
            opacity: 0.7
          }

          Repeater {
            model: root.listing ? root.layouts : []

            Column {
              id: row
              required property var modelData
              required property int index
              readonly property var setup: modelData.monitorSetup
              readonly property bool active: modelData.active === true
              readonly property bool confirm: root.confirming === modelData.id
              width: body.width

              Rectangle {
                visible: row.index === 0 || row.setup?.id !== root.layouts[row.index - 1]?.monitorSetup?.id
                width: parent.width
                height: Math.max(setupName.implicitHeight, currentBadge.height) + Style.space(10)
                radius: Style.cornerRadius
                color: Util.alpha(Commons.Color.popups.text, 0.10)

                PlainText {
                  id: setupName
                  anchors.left: parent.left
                  anchors.leftMargin: Style.space(12)
                  anchors.right: currentBadge.visible ? currentBadge.left : parent.right
                  anchors.rightMargin: Style.space(10)
                  anchors.verticalCenter: parent.verticalCenter
                  text: row.setup ? row.setup.name : strings.t("unknownSetup")
                  font.pixelSize: Style.font.bodySmall
                  font.bold: true
                  wrapMode: Text.Wrap
                }

                Rectangle {
                  id: currentBadge
                  visible: row.modelData.monitorMatch === true
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  width: badgeText.implicitWidth + Style.space(14)
                  height: badgeText.implicitHeight + Style.space(4)
                  radius: height / 2
                  color: Commons.Color.accent

                  PlainText {
                    id: badgeText
                    anchors.centerIn: parent
                    text: strings.t("current")
                    color: Commons.Color.background
                    font.pixelSize: Style.font.caption
                    font.bold: true
                  }
                }
              }

              Rectangle {
                width: parent.width
                height: Math.max(words.implicitHeight, actions.height) + Style.space(16)
                radius: Style.cornerRadius
                color: rowMouse.containsMouse || root.cursor === row.index ? Style.hoverFill
                  : row.active ? Style.selectedFillFor(Commons.Color.popups.text, Commons.Color.accent) : "transparent"

                MouseArea {
                  id: rowMouse
                  anchors.fill: parent
                  enabled: !row.confirm && !root.busy
                  hoverEnabled: true
                  cursorShape: Qt.PointingHandCursor
                  onClicked: root.load(row.modelData.id)
                }

                // The mark of the layout that is on screen.
                Rectangle {
                  visible: row.active
                  anchors.left: parent.left
                  anchors.top: parent.top
                  anchors.bottom: parent.bottom
                  width: Style.space(3)
                  radius: Math.min(Style.cornerRadius, width / 2)
                  color: Commons.Color.accent
                }

                Column {
                  id: words
                  anchors.left: parent.left
                  anchors.leftMargin: Style.space(12)
                  anchors.right: row.confirm ? confirmActions.left : actions.left
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(2)
                  opacity: root.busy && !row.confirm ? 0.5 : 1

                  PlainText {
                    width: parent.width
                    text: row.confirm ? strings.t("confirmDelete").arg(row.modelData.name) : row.modelData.name
                    color: row.active && !row.confirm ? Commons.Color.accent : Commons.Color.popups.text
                    font.bold: !row.confirm
                    wrapMode: row.confirm ? Text.Wrap : Text.NoWrap
                    maximumLineCount: row.confirm ? 3 : 1
                  }
                  PlainText {
                    visible: text !== "" && !row.confirm
                    width: parent.width
                    text: row.modelData.description
                    font.pixelSize: Style.font.bodySmall
                    opacity: 0.75
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                  }
                  PlainText {
                    visible: !row.confirm
                    width: parent.width
                    text: (row.active ? strings.t("active") + "  ·  " : "")
                      + strings.tn("windows", row.modelData.windows).arg(Commons.I18n.formatNumber(row.modelData.windows))
                    font.pixelSize: Style.font.caption
                    opacity: 0.55
                  }
                }

                Row {
                  id: actions
                  visible: !row.confirm
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(2)

                  PanelActionButton {
                    iconText: "\u{F0208}"
                    tooltipText: strings.t("view")
                    foreground: Commons.Color.popups.text
                    onClicked: root.preview(row.modelData.id)
                  }
                  PanelActionButton {
                    iconText: root.updated === row.modelData.id ? "󰄬" : "󰑐"
                    tooltipText: root.updated === row.modelData.id ? strings.t("updated") : strings.t("update")
                    enabled: !root.busy
                    foreground: Commons.Color.popups.text
                    onClicked: root.update(row.modelData.id)
                  }
                  PanelActionButton {
                    iconText: "󰩺"
                    tooltipText: strings.t("delete")
                    foreground: Commons.Color.popups.text
                    hoverColor: Commons.Color.urgent
                    onClicked: root.confirming = row.modelData.id
                  }
                  PanelActionButton {
                    iconText: "󰲶"
                    tooltipText: strings.t("edit")
                    foreground: Commons.Color.popups.text
                    onClicked: root.edit(row.modelData.id)
                  }
                }

                Row {
                  id: confirmActions
                  visible: row.confirm
                  anchors.right: parent.right
                  anchors.rightMargin: Style.space(8)
                  anchors.verticalCenter: parent.verticalCenter
                  spacing: Style.space(6)

                  Button {
                    text: strings.t("cancel")
                    foreground: Commons.Color.popups.text
                    bordered: true
                    onClicked: root.confirming = ""
                  }
                  Button {
                    text: strings.t("delete")
                    foreground: Commons.Color.urgent
                    bordered: true
                    onClicked: root.remove(row.modelData.id)
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
