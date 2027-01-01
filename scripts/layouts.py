#!/usr/bin/env python3
"""Save and restore window arrangements on Hyprland.

  layouts.py status                       the saved layouts, and which is on screen
  layouts.py view ID                      where a layout's windows would go, by screen
  layouts.py save NAME [DESCRIPTION [SETUP_NAME]]
                                         save the windows as a new layout
  layouts.py update ID [SETUP_NAME]        save the windows over a layout
  layouts.py setup-name NAME              name or rename the current monitor setup
  layouts.py edit ID NAME [DESCRIPTION]   rename a layout
  layouts.py delete ID
  layouts.py load ID [MISSING FAILED]     put the windows back, opening missing apps;
                                          with those two headlines, it notifies of trouble
  layouts.py wait                         return once no layout is loading

Every command prints one JSON object, but wait prints another first if it has to
wait. No window is ever closed.
"""
import fcntl
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
STORE = Path(os.environ.get("OMARCHY_LAYOUTS_FILE") or CONFIG / "omarchy/layouts.json")
# Apps start in units of their own, so restarting the shell doesn't close them.
LAUNCHER = shlex.split(os.environ.get("OMARCHY_LAYOUTS_LAUNCHER", "uwsm-app --"))
# Which block of ten workspaces each monitor has, as Omarchy keeps it.
BLOCKS = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "omarchy/monitors/workspaces"
SLOTS = 10
LAUNCH_TIMEOUT = float(os.environ.get("OMARCHY_LAYOUTS_TIMEOUT", "20"))
# Apps swap a splash for their real window, or move it, just after opening.
SETTLE, SETTLE_LAUNCHED = 1.0, 6.0
CORRECTIONS = 2

PARKING = "special:layout-parking"
FLOATING_MODE_TAG = "omarchy-floating-workspace"
TOLERANCE = 0.02  # of the monitor's size
MISPLACED = 0.1  # looser: gaps weigh differently at another scale
NAME_MAX, DESCRIPTION_MAX = 60, 200
SHELLS = {"bash", "zsh", "fish", "sh", "nu", "dash"}
# Their flags for the directory to start in and for the window class.
TERMINALS = {"foot": ("--working-directory", "--app-id"), "footclient": ("--working-directory", "--app-id"),
             "ghostty": ("--working-directory", "--class"), "alacritty": ("--working-directory", "--class"),
             "kitty": ("--directory", "--class")}


class LayoutError(Exception):
    pass


# --- Hyprland ---------------------------------------------------------------

def request(message):
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    path = f"{runtime}/hypr/{os.environ.get('HYPRLAND_INSTANCE_SIGNATURE', '')}/.socket.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(path)
        sock.sendall(message.encode())
        reply = b""
        while chunk := sock.recv(65536):
            reply += chunk
    return reply.decode(errors="replace")


def query(what):
    return json.loads(request("j/" + what))


def lua(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    return '"' + re.sub(r'[\\"]', r"\\\g<0>", str(value)).replace("\n", " ") + '"'


def dispatch(name, **args):
    body = ", ".join(f"{key} = {lua(value)}" for key, value in args.items())
    return call(f"hl.dsp.{name}({{ {body} }})")


def call(expression):
    reply = request("/dispatch " + expression).strip()
    if reply != "ok":
        print(f"{expression}: {reply}", file=sys.stderr)
    return reply == "ok"


def window_ref(client):
    return "address:" + client["address"]


def workspace_ref(name):
    return name if re.fullmatch(r"\d+|special:.*", name) else "name:" + name


def logical_size(monitor):
    width, height = monitor["width"] / monitor["scale"], monitor["height"] / monitor["scale"]
    return [round(height), round(width)] if monitor.get("transform", 0) % 2 else [round(width), round(height)]


# --- The windows on screen ---------------------------------------------------

def snapshot():
    """Every window and workspace as they are, positions relative to the monitor."""
    monitors = {m["id"]: m for m in query("monitors")}
    modes = {w["name"]: w.get("tiledLayout") or "dwindle" for w in query("workspaces")}
    visible = {m["activeWorkspace"]["name"] for m in monitors.values()}
    windows, workspaces = [], {}
    for client in query("clients"):
        monitor = monitors.get(client["monitor"])
        name = client["workspace"]["name"]
        if not client["mapped"] or not client["class"] or not monitor or name == PARKING:
            continue
        if FLOATING_MODE_TAG in [tag.rstrip("*") for tag in client.get("tags") or []]:
            modes[name] = "floating"
        windows.append({
            "address": client["address"], "pid": client["pid"],
            "class": client["class"], "title": client["title"],
            "workspace": name,
            "floating": client["floating"], "pinned": client["pinned"],
            "fullscreen": client["fullscreen"],
            "rect": [client["at"][0] - monitor["x"], client["at"][1] - monitor["y"], *client["size"]],
            "screen": logical_size(monitor),
        })
        workspaces[name] = {"name": name, "monitor": monitor["name"],
                            "description": monitor.get("description", ""),
                            "visible": name in visible}
    for name, workspace in workspaces.items():
        workspace["mode"] = modes.get(name, "dwindle")
    return {"windows": windows, "workspaces": list(workspaces.values()),
            "monitorFingerprint": sorted(monitors)}


# --- Comparing ----------------------------------------------------------------

def fractions(window):
    width, height = window["screen"]
    x, y, w, h = window["rect"]
    return [x / width, y / height, w / width, h / height]


def same_place(saved, current, mode="dwindle", tolerance=TOLERANCE):
    if saved["workspace"] != current["workspace"] or saved["fullscreen"] != current["fullscreen"]:
        return False
    if saved["workspace"].startswith("special:") or saved["fullscreen"]:
        return True
    if saved["floating"] != current["floating"]:
        return False
    a, b = fractions(saved), fractions(current)
    if mode == "scrolling" and not saved["floating"]:
        a, b = a[2:], b[2:]  # the strip scrolls, so only sizes hold still
    return all(abs(p - q) <= tolerance for p, q in zip(a, b))


def match(saved, current, modes, prefer_title):
    """Pair saved windows with open ones of the same class: {saved index: open index}."""
    pairs = []
    for i, want in enumerate(saved):
        for j, have in enumerate(current):
            if want["class"] != have["class"]:
                continue
            in_place = same_place(want, have, modes.get(want["workspace"], "dwindle"))
            title = bool(want["title"]) and want["title"] == have["title"]
            on_workspace = want["workspace"] == have["workspace"]
            score = (title, in_place, on_workspace) if prefer_title else (in_place, on_workspace, title)
            pairs.append((score, -i, -j))
    taken_saved, taken_open, result = set(), set(), {}
    for _, i, j in sorted(pairs, reverse=True):
        if -i not in taken_saved and -j not in taken_open:
            taken_saved.add(-i)
            taken_open.add(-j)
            result[-i] = -j
    return result


def is_active(layout, now):
    saved, current = layout["windows"], now["windows"]
    modes = {w["name"]: w["mode"] for w in layout["workspaces"]}
    now_modes = {w["name"]: w["mode"] for w in now["workspaces"]}
    if not saved or any(now_modes.get(name) != mode for name, mode in modes.items() if not name.startswith("special:")):
        return False
    pairs = match(saved, current, modes, prefer_title=False)
    return len(pairs) == len(saved) and all(
        same_place(saved[i], current[j], modes.get(saved[i]["workspace"], "dwindle")) for i, j in pairs.items())


def active_ids(layouts, now):
    """The layouts on screen. One that is part of another gives way to the fuller one."""
    # As it was saved, or as loading it would number it.
    monitors = blocks()
    active = [layout for layout in layouts if is_active(layout, now) or is_active(renumbered(layout, monitors), now)]
    most = max((len(layout["windows"]) for layout in active), default=0)
    return {layout["id"] for layout in active if len(layout["windows"]) == most}


# --- Tiling -------------------------------------------------------------------

def bounds(windows):
    rects = [w["rect"] for w in windows]
    return [min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[0] + r[2] for r in rects), max(r[1] + r[3] for r in rects)]


def split_tree(windows, border=0):
    """The dwindle tree behind a set of tiles.

    A leaf is a window. A split is {axis, ratio, first, second}, with the ratio
    as Hyprland counts it: 1 is half each.
    """
    outer = bounds(windows)

    def edge(value, side, gap):
        # A tile on the rim of the workspace has no inner gap on that side.
        rim = abs(value - outer[side]) <= 2
        reach = border if rim else gap / 2
        return value - reach if side < 2 else value + reach

    def build(group):
        if len(group) == 1:
            return group[0]
        best = None
        for axis in (0, 1):
            ordered = sorted(group, key=lambda w: w["rect"][axis])
            for cut in range(1, len(ordered)):
                end = max(w["rect"][axis] + w["rect"][axis + 2] for w in ordered[:cut])
                gap = min(w["rect"][axis] for w in ordered[cut:]) - end
                if best is None or gap > best[0]:
                    best = (gap, axis, ordered[:cut], ordered[cut:], end)
        gap, axis, first, second, end = best
        if gap < -2:  # overlapping, as grouped windows are: no tree fits exactly
            return {"axis": axis, "ratio": 1.0, "first": build(first), "second": build(second)}
        box = bounds(group)
        start, stop = edge(box[axis], axis, gap), edge(box[axis + 2], axis + 2, gap)
        ratio = 2 * (end + gap / 2 - start) / max(1, stop - start)
        return {"axis": axis, "ratio": min(1.9, max(0.1, ratio)), "first": build(first), "second": build(second)}

    return build(windows)


def first_leaf(node):
    while "axis" in node:
        node = node["first"]
    return node


def tile_steps(node):
    """The moves that grow the tree from its first leaf, as (beside, axis, ratio, window)."""
    if "axis" not in node:
        return []
    beside, window = first_leaf(node["first"]), first_leaf(node["second"])
    return [(beside, node["axis"], node["ratio"], window), *tile_steps(node["first"]), *tile_steps(node["second"])]


# --- Opening apps ---------------------------------------------------------------

def desktop_dirs():
    data_home = os.environ.get("XDG_DATA_HOME") or str(HOME / ".local/share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(d) / "applications" for d in [data_home, *data_dirs.split(":")] if d]


def read_entry(path):
    """A desktop file as {section: {key: value}}."""
    sections, section = {}, None
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = sections.setdefault(line[1:-1], {})
        elif section is not None and "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            section.setdefault(key.strip(), value.strip())
    return sections


def find_entry(window_class, dirs=None):
    """The file name of the desktop entry whose windows have this class."""
    best = None
    for rank, directory in enumerate(dirs or desktop_dirs()):
        for path in sorted(directory.glob("*.desktop")):
            entry = read_entry(path).get("Desktop Entry", {})
            if not entry.get("Exec") or entry.get("Hidden") == "true":
                continue
            wm_class = entry.get("StartupWMClass", "")
            scores = [wm_class == window_class, path.stem == window_class,
                      wm_class.lower() == window_class.lower(), path.stem.lower() == window_class.lower()]
            if not any(scores):
                continue
            key = (scores.index(True), entry.get("NoDisplay") == "true", rank, path.name)
            if best is None or key < best:
                best = key
    return best[3] if best else None


def entry_command(name, another, dirs=None):
    """A desktop entry's command, or the one for another window of a running app."""
    for directory in dirs or desktop_dirs():
        sections = read_entry(directory / name)
        if not sections.get("Desktop Entry", {}).get("Exec"):
            continue
        command = sections["Desktop Entry"]["Exec"]
        if another:
            for action in ("new-window", "new-empty-window", "NewWindow"):
                command = sections.get(f"Desktop Action {action}", {}).get("Exec") or command
        return [re.sub("%%", "%", part) for part in shlex.split(command) if not re.fullmatch(r"%[a-zA-Z]", part)]
    return None


def process(pid, what):
    try:
        if what == "cwd":
            return os.readlink(f"/proc/{pid}/cwd")
        return Path(f"/proc/{pid}/{what}").read_bytes().decode(errors="replace")
    except OSError:
        return ""


def shell_directory(pid):
    """Where the shell in a terminal window is."""
    queue = [pid]
    while queue:
        current = queue.pop(0)
        if current != pid and process(current, "comm").strip() in SHELLS:
            return process(current, "cwd")
        queue += [int(child) for child in process(current, f"task/{current}/children").split()]
    return ""


def launch_info(window, shared):
    """How to open this window's app again."""
    argv = [part for part in process(window["pid"], "cmdline").split("\0") if part]
    program = os.path.basename(argv[0]) if argv else ""
    info = {}
    entry = find_entry(window["class"])
    if entry:
        info["desktop"] = entry
    elif program in TERMINALS:
        # Only the terminal: what it was running isn't run again unasked.
        info["command"] = [argv[0], f"{TERMINALS[program][1]}={window['class']}"]
    elif argv:
        info["command"] = argv
    if program in TERMINALS and not shared:
        directory = shell_directory(window["pid"])
        if directory and not directory.endswith(" (deleted)"):
            info["directory"] = directory
    return info


def launch(window, another):
    info = window.get("launch") or {}
    command = entry_command(info["desktop"], another) if info.get("desktop") else info.get("command")
    if not command:
        return False
    command = list(command)
    directory = info.get("directory")
    if directory and os.path.isdir(directory):
        flags = TERMINALS.get(os.path.basename(command[0]))
        if flags:
            command.insert(1, f"{flags[0]}={directory}")
        command = ["env", f"--chdir={directory}", *command]
    try:
        subprocess.Popen([*LAUNCHER, *command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as error:
        print(f"{command}: {error}", file=sys.stderr)
        return False
    return True


# --- Telling the bar what a load is doing ---------------------------------------

class Progress:
    """What a load is doing, written to the busy file for the overlay to show."""
    def __init__(self):
        self.file, self.now = None, {}

    def start(self, file):
        self.file, self.now = file, {}
        self.show(step="starting")

    def show(self, **changes):
        now = {**self.now, **changes}
        if not self.file or now == self.now:
            return
        self.now = now
        try:
            self.file.truncate(0)
            self.file.write(json.dumps(now))
            self.file.flush()
        except OSError as error:
            print(f"progress: {error}", file=sys.stderr)

    def opening(self, saved, missing, pairs):
        self.show(opening=[{"name": app_name(saved[i]), "open": i in pairs} for i in missing])


progress = Progress()


# --- Loading --------------------------------------------------------------------

def spare_workspace(near, used, wanted):
    """An empty workspace in the same block of ten, which Omarchy keeps per monitor,
    or in a full block one that the layout doesn't want."""
    if not near.isdigit():
        return None
    start = (int(near) - 1) // 10 * 10 + 1
    block = [str(n) for n in range(start, start + SLOTS)]
    return next((n for n in block if n not in used), None) or next((n for n in block if n not in wanted), None)


def block_of(name):
    return (int(name) - 1) // SLOTS if name.isdigit() and int(name) else None


def blocks():
    """The connected monitors with their blocks. None on an Omarchy without them."""
    try:
        rows = [line.split("\t") for line in BLOCKS.read_text().splitlines()]
        # Monitors that are alike have a number after the description.
        return [{"name": row[1], "description": re.sub(r" #\d+$", "", row[2]), "block": int(row[0])}
                for row in rows if len(row) == 3 and row[1]]
    except (OSError, ValueError):
        return []


def renumbered(layout, monitors):
    """The layout with each workspace in the block of its monitor. One of another
    monitor's shows in the bar after the monitor's own, under a number twice.
    Those that don't fit in a full block go to a monitor that has room."""
    owned = {m["name"]: m["block"] for m in monitors}
    names = [w["name"] for w in layout["workspaces"]]
    strays, new, moved = [], {}, {}
    for workspace in layout["workspaces"]:
        block, home = block_of(workspace["name"]), owned.get(monitor_for(workspace, monitors))
        if None not in (block, home) and block != home:
            strays.append((not workspace["visible"], int(workspace["name"]), home))
    if not strays:
        return layout
    # The strays leave their numbers, so others can have those.
    taken = set(names) - {str(number) for _, number, _ in strays}

    def settle(number, candidates):
        free = next((str(n) for n in candidates if str(n) not in taken), None)
        if free:
            new[str(number)] = free
            taken.add(free)
        return free

    def slots(block):
        return range(block * SLOTS + 1, (block + 1) * SLOTS + 1)

    # Those that were showing choose first, so what is moved elsewhere was hidden.
    # The same number on its own monitor if it can, or the first that is free.
    crowded = [number for _, number, home in sorted(strays)
               if not settle(number, [slots(home)[(number - 1) % SLOTS], *slots(home)])]
    for number in crowded:
        # On the monitor that has its number, if that is connected, or any other.
        blocks_left = sorted(owned.values(), key=lambda block: block != block_of(str(number)))
        own = [number] if block_of(str(number)) in owned.values() else []
        if free := settle(number, [*own, *(n for block in blocks_left for n in slots(block))]):
            moved[str(number)] = next(name for name, block in owned.items() if block == block_of(free))
        elif str(number) in taken:
            return layout  # every monitor is full, and its number went to another
        else:
            taken.add(str(number))
    if not new:
        return layout

    def placed(workspace):
        name = workspace["name"]
        result = {**workspace, "name": new.get(name, name)}
        if name in moved:
            result.update(monitor=moved[name], description="", visible=False)
        return result

    return {**layout, "workspaces": [placed(w) for w in layout["workspaces"]],
            "windows": [{**w, "workspace": new.get(w["workspace"], w["workspace"])} for w in layout["windows"]]}


def tidy(layout, monitors):
    """Have Omarchy put workspaces that aren't in the layout in their monitor's block."""
    owned = {m["name"]: m["block"] for m in monitors}
    # It would send away one of the layout's own that found no room.
    if any(block_of(w["name"]) not in (None, owned.get(monitor_for(w, monitors), block_of(w["name"])))
           for w in layout["workspaces"]):
        return
    if any(w["monitor"] in owned and block_of(w["name"]) not in (None, owned[w["monitor"]])
           for w in snapshot()["workspaces"]):
        reply = request("/eval if o and o.workspaces and o.workspaces.reconcile then o.workspaces.reconcile() end").strip()
        if reply != "ok":
            print(f"reconcile: {reply}", file=sys.stderr)


def open_missing(saved, modes):
    """Open the apps that have no window, and wait for them.

    Returns the pairs, the windows, and those that had to be opened.
    """
    now = snapshot()["windows"]
    pairs = match(saved, now, modes, prefer_title=True)
    missing = [i for i in range(len(saved)) if i not in pairs]
    if not missing:
        return pairs, now, []
    progress.opening(saved, missing, pairs)
    progress.show(step="opening")
    running = {w["class"] for w in now}
    waiting = False  # whether anything was opened
    for i in missing:
        waiting = launch(saved[i], saved[i]["class"] in running) or waiting
        running.add(saved[i]["class"])
    deadline = time.monotonic() + LAUNCH_TIMEOUT
    while waiting and len(pairs) < len(saved) and time.monotonic() < deadline:
        time.sleep(0.2)
        now = snapshot()["windows"]
        pairs = match(saved, now, modes, prefer_title=True)
        progress.opening(saved, missing, pairs)
    return pairs, now, missing if waiting else []


def monitor_for(workspace, monitors):
    """The name of the connected monitor a saved workspace belongs on."""
    # A dock renames its connectors, so the monitor itself comes first.
    by_description = {m["description"]: m["name"] for m in monitors if m.get("description")}
    return by_description.get(workspace["description"]) or next(
        (m["name"] for m in monitors if m["name"] == workspace["monitor"]), None)


def arrange(layout, pairs, now):
    saved = layout["windows"]
    modes = {w["name"]: w["mode"] for w in layout["workspaces"]}
    state = snapshot()
    now_modes = {w["name"]: w["mode"] for w in state["workspaces"]}
    monitors = {m["name"]: m for m in query("monitors")}
    focused = next((name for name, m in monitors.items() if m["focused"]), None)
    border = (query("getoption general:border_size") or {}).get("int", 0)

    def home(workspace):
        return monitor_for(workspace, monitors.values())

    placed = [(saved[i], now[j]) for i, j in pairs.items()]
    ours = {have["address"] for _, have in placed}
    names = {have["address"]: app_name(want) for want, have in placed}
    used = {w["workspace"] for w in now} | set(modes)

    for want, have in placed:
        if have["fullscreen"] and not same_place(want, have):
            dispatch("window.fullscreen", mode="fullscreen" if have["fullscreen"] >= 2 else "maximized",
                     action="unset", window=window_ref(have))
        if have["pinned"] and not want["pinned"]:
            dispatch("window.pin", window=window_ref(have))

    for workspace in layout["workspaces"]:
        name = workspace["name"]
        special = name.startswith("special:")
        target = None if special else home(workspace)
        here = [(want, have) for want, have in placed if want["workspace"] == name]
        if not here:
            continue

        changing_mode = not special and now_modes.get(name, "dwindle") != workspace["mode"]
        settled = not changing_mode and all(same_place(want, have, workspace["mode"]) for want, have in here)
        strangers = [w for w in now if w["workspace"] == name and w["address"] not in ours and not w["floating"]]
        if settled and not strangers:
            if target:
                dispatch("workspace.move", workspace=workspace_ref(name), monitor=target)
            continue

        if special:
            for _, have in here:
                dispatch("window.move", workspace=name, follow=False, window=window_ref(have))
            continue

        # Tiles that aren't in the layout would take part of its splits.
        if strangers and (spare := spare_workspace(name, used, modes)):
            used.add(spare)
            for window in strangers:
                dispatch("window.move", workspace=spare, follow=False, window=window_ref(window))

        for _, have in here:
            dispatch("window.move", workspace=PARKING, follow=False, window=window_ref(have))
        if target:
            dispatch("focus", monitor=target)
        dispatch("focus", workspace=workspace_ref(name))
        if target:
            dispatch("workspace.move", workspace=workspace_ref(name), monitor=target)
        if changing_mode or workspace["mode"] != "dwindle":
            subprocess.run(["omarchy-hyprland-workspace-layout-toggle", workspace["mode"]],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)

        def put(have):
            progress.show(step="arranging", window=names[have["address"]])
            dispatch("window.move", workspace=workspace_ref(name), follow=False, window=window_ref(have))

        tiles = [{**want, "have": have} for want, have in here if not want["floating"]]
        for tile in tiles:
            dispatch("window.float", action="off", window=window_ref(tile["have"]))
        if tiles and workspace["mode"] == "scrolling":
            columns = sorted(tiles, key=lambda t: (t["rect"][0], t["rect"][1]))
            for tile in columns:
                put(tile["have"])
                dispatch("focus", window=window_ref(tile["have"]))
            # A column alone fills the screen whatever its share, so sizes come after.
            for tile in columns if len(columns) > 1 else []:
                dispatch("focus", window=window_ref(tile["have"]))
                share = fractions(tile)[2]
                call(f'hl.dsp.layout("colresize {share:.4f}")')
                # A share counts the column's gaps, so the first try falls short by them.
                got = next((w for w in snapshot()["windows"] if w["address"] == tile["have"]["address"]), None)
                if got:
                    share += share - fractions(got)[2]
                    call(f'hl.dsp.layout("colresize {min(1.0, max(0.1, share)):.4f}")')
        elif tiles:
            tree = split_tree(tiles, border)
            put(first_leaf(tree)["have"])
            for beside, axis, ratio, tile in tile_steps(tree):
                dispatch("focus", window=window_ref(beside["have"]))
                call(f'hl.dsp.layout("preselect {"rd"[axis]}")')
                put(tile["have"])
                dispatch("focus", window=window_ref(beside["have"]))
                call(f'hl.dsp.layout("splitratio {ratio:.4f} exact")')

        place = next((m for m in query("monitors") if m["activeWorkspace"]["name"] == name), None)
        for want, have in here:
            if not want["floating"]:
                continue
            put(have)
            ref = window_ref(have)
            dispatch("window.float", action="on", window=ref)
            if place:
                width, height = logical_size(place)
                x, y, w, h = fractions(want)
                dispatch("window.resize", x=round(w * width), y=round(h * height), window=ref)
                dispatch("window.move", x=place["x"] + round(x * width), y=place["y"] + round(y * height), window=ref)

    for want, have in placed:
        if want["pinned"] and not have["pinned"]:
            dispatch("window.pin", window=window_ref(have))
        if want["fullscreen"] and not same_place(want, have):
            dispatch("window.fullscreen", mode="fullscreen" if want["fullscreen"] >= 2 else "maximized",
                     action="set", window=window_ref(have))

    # Show the workspaces that were showing, and end on the monitor in use.
    showing = [w for w in layout["workspaces"] if w["visible"] and not w["name"].startswith("special:")]
    for workspace in sorted(showing, key=lambda w: home(w) == focused):
        dispatch("focus", workspace=workspace_ref(workspace["name"]))
    if focused and focused not in [home(w) for w in showing]:
        dispatch("focus", monitor=focused)


def notify(headline, body):
    # Drawn by the notification card, which may read markup.
    body = re.sub("[<>&]", " ", body)
    subprocess.run(["omarchy-notification-send", "-g", "\U000f0574", headline, body],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10, check=False)


def app_info(window, key):
    entry = (window.get("launch") or {}).get("desktop")
    for directory in desktop_dirs() if entry else []:
        if value := read_entry(directory / entry).get("Desktop Entry", {}).get(key):
            return value
    return window["class"]


def app_name(window):
    return app_info(window, "Name")


def unpark(origins):
    """Nothing may stay hidden, whatever went wrong."""
    for client in query("clients"):
        if client["workspace"]["name"] == PARKING:
            home = origins.get(client["address"]) or query("activeworkspace")["name"]
            dispatch("window.move", workspace=workspace_ref(home), follow=False, window=window_ref(client))


def misplaced(layout, pairs, now, monitors):
    """Whether any window that is open is clearly not where the layout has it."""
    saved, windows = layout["windows"], now["windows"]
    modes = {w["name"]: w["mode"] for w in layout["workspaces"]}
    if not all(same_place(saved[i], windows[j], modes.get(saved[i]["workspace"], "dwindle"), MISPLACED)
               for i, j in pairs.items()):
        return True
    current = {w["name"]: w["monitor"] for w in now["workspaces"]}
    for workspace in layout["workspaces"]:
        name = workspace["name"]
        target = None if name.startswith("special:") else monitor_for(workspace, monitors)
        if target and current.get(name, target) != target:
            return True
    return False


def load(layout):
    monitors = blocks()
    layout = renumbered(layout, monitors)
    saved = layout["windows"]
    modes = {w["name"]: w["mode"] for w in layout["workspaces"]}
    progress.show(layout=str(layout["name"]),
                  monitor=next((m["name"] for m in query("monitors") if m.get("focused")), ""))
    deadline = time.monotonic() + LAUNCH_TIMEOUT
    pairs, windows, launched = open_missing(saved, modes)

    def place():
        try:
            arrange(layout, pairs, windows)
        finally:
            unpark({w["address"]: w["workspace"] for w in windows})
        progress.show(step="settling")

    place()
    # Watch for windows that were replaced, came late, or moved themselves.
    settle = SETTLE_LAUNCHED if launched else SETTLE
    until = time.monotonic() + settle
    corrections, wrong = 0, False
    while time.monotonic() < until or (launched and len(pairs) < len(saved) and time.monotonic() < deadline):
        time.sleep(0.25)
        now = snapshot()
        windows = now["windows"]
        pairs = match(saved, windows, modes, prefer_title=True)
        progress.opening(saved, launched, pairs)
        was_wrong, wrong = wrong, misplaced(layout, pairs, now, query("monitors"))
        # Twice in a row, so as not to act on a window in the middle of opening.
        if wrong and was_wrong and corrections < CORRECTIONS:
            place()
            corrections, wrong = corrections + 1, False
            until = time.monotonic() + settle
    tidy(layout, monitors)
    return sorted({app_name(w) for i, w in enumerate(saved) if i not in pairs})


# --- The file ---------------------------------------------------------------------

def read_data():
    try:
        data = json.loads(STORE.read_text())
        layouts = data["layouts"]
        for layout in layouts:
            layout["id"], layout["name"], layout["windows"], layout["workspaces"]
        setups = data.get("monitorSetups", [])
        for setup in setups:
            setup["id"], setup["name"]
            fingerprint = setup["fingerprint"]
            if not isinstance(fingerprint, list) or not all(type(n) is int for n in fingerprint):
                raise ValueError("Invalid monitor fingerprint")
            if fingerprint != sorted(set(fingerprint)):
                raise ValueError("Invalid monitor fingerprint")
    except FileNotFoundError:
        return {"layouts": [], "monitorSetups": []}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise LayoutError(f"Can't read {STORE}: {error}") from error
    return {**data, "monitorSetups": setups}


def read_store():
    return read_data()["layouts"]


def write_store(layouts, setups=None):
    data = read_data()
    data.update(version=2, layouts=layouts,
                monitorSetups=data["monitorSetups"] if setups is None else setups)
    STORE.parent.mkdir(parents=True, exist_ok=True)
    # Written through a link, so a file kept in a dotfiles repo stays there.
    target = STORE.resolve()
    if target.exists():
        backup = STORE.with_name(STORE.name + ".bak")
        backup.touch(0o600)
        backup.write_bytes(target.read_bytes())
    # Window titles and commands are private, and mkstemp's files are too.
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".layouts.")
    try:
        with os.fdopen(handle, "w") as file:
            json.dump(data, file, indent=2, ensure_ascii=False)
            file.write("\n")
        os.replace(temporary, target)
    except BaseException:
        os.unlink(temporary)
        raise


@contextmanager
def locked(name, wait):
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    with open(runtime / f"iwonderdesigns.layout.{name}.lock", "a") as file:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError as error:
            raise LayoutError("A layout is already loading") from error
        yield file


@contextmanager
def busy():
    """Held while a layout loads. The bar watches the file for the write, then
    runs wait, which is let go even if the load is killed. It is apart from the
    load lock so that a waiter taking it can't turn away the next load."""
    with locked("busy", wait=True) as file:
        progress.start(file)
        try:
            yield
        finally:
            progress.file = None


def wait():
    try:
        with locked("busy", wait=False):
            pass
    except LayoutError:
        print(json.dumps({"ok": True, "busy": True}), flush=True)
        with locked("busy", wait=True):
            pass
    return {"ok": True, "busy": False}


def captured():
    now = snapshot()
    if not now["windows"]:
        raise LayoutError("No windows to save")
    pids = [w["pid"] for w in now["windows"]]
    for window in now["windows"]:
        window["launch"] = launch_info(window, pids.count(window["pid"]) > 1)
        del window["address"], window["pid"]
    return now


def clean(text, limit):
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:limit]


def find(layouts, layout_id):
    for layout in layouts:
        if layout["id"] == layout_id:
            return layout
    raise LayoutError("That layout no longer exists")


def named(args):
    name = clean(args[0], NAME_MAX)
    if not name:
        raise LayoutError("A layout needs a name")
    return {"name": name, "description": clean(args[1] if len(args) > 1 else "", DESCRIPTION_MAX)}


def setup_for(setups, fingerprint, name=""):
    setup = next((s for s in setups if s["fingerprint"] == fingerprint), None)
    if setup:
        return setup
    name = clean(name, NAME_MAX) or ("Monitors " + ", ".join(map(str, fingerprint)))
    if any(s["name"].casefold() == name.casefold() for s in setups):
        raise LayoutError("That monitor setup name is already used by a different setup")
    setup = {"id": uuid.uuid4().hex[:12], "name": name, "fingerprint": fingerprint}
    setups.append(setup)
    return setup


def status():
    data = read_data()
    layouts, setups = data["layouts"], data["monitorSetups"]
    now = snapshot()
    fingerprint = now["monitorFingerprint"]
    by_id = {s["id"]: s for s in setups}
    current = next((s for s in setups if s["fingerprint"] == fingerprint), None)
    matching = [layout for layout in layouts
                if (setup := by_id.get(layout.get("monitorSetup")))
                and setup["fingerprint"] == fingerprint]
    active = active_ids(matching, now)

    def setup_order(layout):
        setup = by_id.get(layout.get("monitorSetup"))
        if not setup:
            return (2, "", "")
        return (0 if setup == current else 1, setup["name"].casefold(), setup["id"])

    layouts.sort(key=setup_order)
    return {"ok": True, "layouts": [
        {"id": layout["id"], "name": str(layout["name"]), "description": str(layout.get("description") or ""),
         "windows": len(layout["windows"]), "workspaces": len(layout["workspaces"]),
         "monitorSetup": by_id.get(layout.get("monitorSetup")),
         "monitorMatch": (by_id[layout["monitorSetup"]]["fingerprint"] == fingerprint
                          if layout.get("monitorSetup") in by_id else None),
         "active": layout["id"] in active} for layout in layouts],
        "currentMonitorSetup": current, "monitorFingerprint": fingerprint}


def drawn(windows, mode):
    """Windows as fractions of their screen, from left to right, the topmost last."""
    boxes = []
    for window in windows:
        x, y, w, h = (0, 0, 1, 1) if window["fullscreen"] else fractions(window)
        boxes.append([x, y, x + w, y + h])
    if mode == "scrolling":
        # The strip runs past the screen, so the whole of it is fitted in.
        left, right = min(0, *(b[0] for b in boxes)), max(1, *(b[2] for b in boxes))
        boxes = [[(b[0] - left) / (right - left), b[1], (b[2] - left) / (right - left), b[3]] for b in boxes]
    result = []
    for window, box in zip(windows, boxes):
        left, top, right, bottom = (min(1, max(0, edge)) for edge in box)
        result.append({"name": clean(app_name(window), 60), "icon": app_info(window, "Icon"),
                       "title": clean(window["title"], 120), "floating": bool(window["floating"]),
                       "fullscreen": bool(window["fullscreen"]),
                       "x": left, "y": top, "w": right - left, "h": bottom - top})
    return sorted(result, key=lambda w: (w["fullscreen"], w["floating"], w["x"], w["y"]))


def view(layout):
    """The layout as loading it now would leave it, by screen from left to right."""
    owners = blocks()
    layout = renumbered(layout, owners)
    connected = {m["name"]: m for m in query("monitors")}
    screens = {}
    for workspace in layout["workspaces"]:
        name = workspace["name"]
        windows = [w for w in layout["windows"] if w["workspace"] == name]
        if not windows:
            continue
        hidden = name.startswith("special:")
        target = None if hidden else monitor_for(workspace, connected.values())
        monitor = connected.get(target)
        # One that is gone is told apart by what it is, as its connector may be another's now.
        key = (hidden, "" if hidden else target or workspace["description"] or workspace["monitor"])
        connector = target or workspace["monitor"]
        screen = screens.setdefault(key, {
            "name": "" if hidden else connector, "hidden": hidden, "connected": bool(monitor),
            "description": "" if hidden else (monitor or workspace).get("description", ""),
            "internal": not hidden and bool(re.match("eDP|LVDS|DSI", connector)),
            "order": [hidden, not monitor, *([monitor["x"], monitor["y"]] if monitor else [0, 0]), connector],
            "workspaces": []})
        number = int(name) if name.isdigit() else None
        # Omarchy's bar counts each monitor's workspaces from 1.
        label = str((number - 1) % SLOTS + 1) if number and owners else name.removeprefix("special:")
        width, height = windows[0]["screen"]
        screen["workspaces"].append({
            "label": label, "visible": bool(workspace["visible"]) and not hidden, "mode": workspace["mode"],
            "aspect": width / height, "order": [number is None, number or 0, name],
            "windows": drawn(windows, workspace["mode"])})
    ordered = sorted(screens.values(), key=lambda s: s.pop("order"))
    for screen in ordered:
        screen["workspaces"].sort(key=lambda w: w.pop("order"))
    return {"ok": True, "id": layout["id"], "name": str(layout["name"]),
            "description": str(layout.get("description") or ""), "screens": ordered}


def run(argv):
    command, args = (argv[0], argv[1:]) if argv else ("", [])
    needs = {"status": 0, "save": 1, "update": 1, "edit": 2, "delete": 1, "load": 1, "view": 1, "setup-name": 1, "wait": 0}
    if command not in needs or len(args) < needs[command]:
        raise LayoutError(__doc__.strip())
    if command == "wait":
        return wait()
    if command == "view":
        return view(find(read_store(), args[0]))
    if command == "load":
        headlines = args[1:3] if len(args) >= 3 else None
        try:
            with locked("load", wait=False), busy():
                missing = load(find(read_store(), args[0]))
        except Exception as error:
            if headlines:
                notify(headlines[1], str(error))
            raise
        if missing and headlines:
            notify(headlines[0], ", ".join(missing))
        return {"ok": True, "missing": missing}
    if command != "status":
        with locked("store", wait=True):
            data = read_data()
            layouts, setups = data["layouts"], data["monitorSetups"]
            if command == "save":
                names = named(args)
                now = captured()
                setup = setup_for(setups, now.pop("monitorFingerprint"), args[2] if len(args) > 2 else "")
                layouts.append({"id": uuid.uuid4().hex[:12], **names, **now, "monitorSetup": setup["id"]})
            elif command == "update":
                layout = find(layouts, args[0])
                now = captured()
                setup = setup_for(setups, now.pop("monitorFingerprint"), args[1] if len(args) > 1 else "")
                layout.update(**now, monitorSetup=setup["id"])
            elif command == "edit":
                find(layouts, args[0]).update(named(args[1:]))
            elif command == "setup-name":
                name = clean(args[0], NAME_MAX)
                if not name:
                    raise LayoutError("A monitor setup needs a name")
                fingerprint = snapshot()["monitorFingerprint"]
                if any(s["name"].casefold() == name.casefold() and s["fingerprint"] != fingerprint for s in setups):
                    raise LayoutError("That monitor setup name is already used by a different setup")
                setup_for(setups, fingerprint, name)["name"] = name
            else:
                layouts.remove(find(layouts, args[0]))
            write_store(layouts, setups)
    return status()


def main():
    try:
        print(json.dumps(run(sys.argv[1:])))
    except (LayoutError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(json.dumps({"ok": False, "error": str(error) or type(error).__name__}))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
