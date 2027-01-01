# Layouts for Omarchy

A bar widget that saves how your windows are arranged and puts them back later. Keep one layout for writing, one for meetings, one for code, and switch between them with a click.

![The card, with the active layout highlighted](docs/screenshots/layouts.png)

## Install

```bash
omarchy plugin add https://github.com/iwonderdesigns/omarchy-plugin-layout.git
omarchy bar put iwonderdesigns.layout --after omarchy.workspaces
```

## Use

Click the icon in the bar, then:

- **+** saves the current windows as a new layout, with a name and an optional description.
- **Click a layout** to switch to it. The one on screen now is highlighted.
- The eye on the right of each layout **previews** it: every screen with its workspaces drawn small, and an app icon on each window. It shows where loading the layout now would put things, and **Switch** loads it.
- The other buttons **update** it to the current windows, **delete** it (after asking), and **edit** its name and description.

### Monitor setups

Each layout belongs to one named monitor setup, such as **Laptop**, **Home desk**, or **Office**. A setup's fingerprint is the sorted list of all connected numeric Hyprland monitor IDs, including monitors with no windows. Only changing the IDs or monitor count changes the setup; resolution, scaling, rotation, position, and monitor query order do not.

![Layouts with their monitor setups, one for a different setup](docs/screenshots/monitor-setups-dropdown.png)

The card shows the current setup above the layouts. Use its edit button to name or rename it. Setup names are shared by every layout associated with that setup, and must be unique (ignoring case).

Saving a layout reuses the current setup, or asks for a setup name if it is new. **Update** saves the current windows and associates that layout with the current setup, asking for a name if needed. It never changes another setup's fingerprint or another layout's association.

![Naming a new setup while saving a layout](docs/screenshots/monitor-setup-save.png)
![Naming the current setup](docs/screenshots/monitor-setup-update.png)

The list groups layouts by monitor setup, with the current setup first and other setups in alphabetical order. Each group keeps its saved order. A **Current** badge marks the connected setup. Older layouts appear last under **Monitor setup not recorded** until updated. Layouts outside the current setup remain loadable but cannot be marked active. Editing only the layout's name or description does not change its monitor association.

![Layouts saved for other monitor setups](docs/screenshots/monitor-setups-mismatch.png)

You can save separate layouts with the same name for different setups. Numeric IDs identify Hyprland's monitor slots, not physical displays: a replacement retaining the same ID counts as the same setup. Plugging in a monitor does not automatically load a layout.

With the keyboard: Up and Down choose, Enter switches, V previews, Delete deletes (Enter confirms), Escape goes back or closes.

To open the card with a key, bind it to:

```bash
omarchy-shell shell toggle iwonderdesigns.layout '{}'
```

## What a layout keeps

For each window: its app, workspace, monitor, size and position, and whether it is tiled, floating, pinned or fullscreen. For each workspace: its layout mode, and whether it was showing.

Switching to a layout:

- moves windows that are already open, and opens apps that aren't;
- **never closes a window**. Tiled windows that aren't part of the layout, but are in the way on one of its workspaces, move to an empty workspace on the same monitor;
- keeps each monitor to its own ten workspaces. One that strayed from another monitor, which the bar shows after the rest with a repeated number, is renumbered to a free one, or moves to a monitor with room if all ten are taken;
- scales sizes to the monitor, if it has changed;
- watches for a few seconds afterwards, and puts back windows that open late or move as their app starts.

Meanwhile a card near the bottom of the screen shows which apps are opening and which window is being arranged. It doesn't take the focus, and clicks go through it.

The bar icon turns into a spinner until all of that is done, and meanwhile you can't choose another layout, save a new one or update one.

## Limits

- An app's contents are up to the app. Browser tabs and open files come back only if it restores them.
- A terminal reopens in its directory, but what it was running isn't started again.
- Windows of the same app are told apart by title, then by where they are.
- Tabbed window groups aren't recreated.
- Opening apps is given 20 seconds. A notification names any that didn't open.

## The file

Layouts are in `~/.config/omarchy/layouts.json`, readable only by you, with the version before the last change in `layouts.json.bak`. It contains window titles. If an app opens the wrong way, correct its `launch` there: either `"desktop"`, the name of a desktop entry, or `"command"`, a list of arguments.

The version 2 file keeps shared `monitorSetups` records (`id`, `name`, `fingerprint`), and each layout references one with `monitorSetup`. Version 1 layouts remain readable and gain an association only when updated.

The widget makes no network requests.

## Development

```bash
python3 -m unittest discover tests
omarchy plugin validate .
```

`tests/hyprland.py` moves real windows, so it runs only inside an empty nested Hyprland. `scripts/layouts.py` also works from a terminal; run it without arguments for its commands.

From the CLI, `save NAME DESCRIPTION SETUP_NAME` and `update ID SETUP_NAME` name a previously unknown setup. Omitting the setup name preserves the original command forms and creates a default name such as `Monitors 0, 1` if needed. `setup-name NAME` names or renames only the current setup.

## License

[MIT](LICENSE)
