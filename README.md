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
- The buttons on the right of each layout **update** it to the current windows, **delete** it (after asking), and **edit** its name and description.

With the keyboard: Up and Down choose, Enter switches, Delete deletes (Enter confirms), Escape closes.

To open the card with a key, bind it to:

```bash
omarchy-shell shell toggle iwonderdesigns.layout '{}'
```

## What a layout keeps

For each window: its app, workspace, monitor, size and position, and whether it is tiled, floating, pinned or fullscreen. For each workspace: its layout mode, and whether it was showing.

Switching to a layout:

- moves windows that are already open, and opens apps that aren't;
- **never closes a window**. Tiled windows that aren't part of the layout, but are in the way on one of its workspaces, move to an empty workspace on the same monitor;
- scales sizes to the monitor, if it has changed.

## Limits

- An app's contents are up to the app. Browser tabs and open files come back only if it restores them.
- A terminal reopens in its directory, but what it was running isn't started again.
- Windows of the same app are told apart by title, then by where they are.
- Tabbed window groups aren't recreated.
- Opening apps is given 20 seconds. A notification names any that didn't open.

## The file

Layouts are in `~/.config/omarchy/layouts.json`, readable only by you, with the version before the last change in `layouts.json.bak`. It contains window titles. If an app opens the wrong way, correct its `launch` there: either `"desktop"`, the name of a desktop entry, or `"command"`, a list of arguments.

The widget makes no network requests.

## Development

```bash
python3 -m unittest discover tests
omarchy plugin validate .
```

`tests/hyprland.py` moves real windows, so it runs only inside an empty nested Hyprland. `scripts/layouts.py` also works from a terminal; run it without arguments for its commands.

## License

[MIT](LICENSE)
