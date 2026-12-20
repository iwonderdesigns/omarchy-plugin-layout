#!/usr/bin/env python3
"""Moves real windows about, so run it only inside a throwaway nested Hyprland:

  OMARCHY_LAYOUTS_TEST_INSTANCE=$HYPRLAND_INSTANCE_SIGNATURE tests/hyprland.py

It needs foot, and refuses to run where there are windows already.
"""
import importlib.util
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

work = Path(tempfile.mkdtemp(prefix="layouts-test-"))
os.environ.update(OMARCHY_LAYOUTS_FILE=str(work / "layouts.json"), OMARCHY_LAYOUTS_LAUNCHER="env",
                  OMARCHY_LAYOUTS_TIMEOUT="5")
spec = importlib.util.spec_from_file_location("layouts", Path(__file__).parent.parent / "scripts/layouts.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)

if os.environ.get("OMARCHY_LAYOUTS_TEST_INSTANCE") != os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or L.query("clients"):
    sys.exit("Run this in an empty nested Hyprland")

failures = 0


def until(condition, what):
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(what)
        time.sleep(0.02)


def classes():
    return sorted(c["class"] for c in L.query("clients"))


def start(*names, cwd="/"):
    for name in names:
        before = len(L.query("clients"))
        subprocess.Popen(["foot", "-a", name, "bash", "--norc"], cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        until(lambda: len(L.query("clients")) > before, name)


def close(*names):
    for client in L.query("clients"):
        if not names or client["class"] in names:
            os.kill(client["pid"], 15)
    until(lambda: not (set(classes()) & set(names) if names else classes()), "closing")


def ref(name):
    return next(L.window_ref(c) for c in L.query("clients") if c["class"] == name)


def rects():
    return {w["class"]: (w["workspace"], w["floating"], w["fullscreen"], w["rect"]) for w in L.snapshot()["windows"]}


def scramble(rng):
    for client in L.query("clients"):
        if client["fullscreen"]:
            L.dispatch("window.fullscreen", mode="fullscreen", action="unset", window=L.window_ref(client))
        L.dispatch("window.float", action=rng.choice(["on", "off", "off"]), window=L.window_ref(client))
        L.dispatch("window.move", workspace=str(rng.choice([1, 2, 3, 11])), follow=False, window=L.window_ref(client))


def check(label, saved, exact=2):
    global failures
    now, problems = rects(), []
    for name, want in saved.items():
        have = now.get(name)
        if not have or have[:3] != want[:3] or (exact is not None and max(abs(a - b) for a, b in zip(have[3], want[3])) > exact):
            problems.append(f"  {name}: {want} -> {have}")
    if not L.run(["status"])["layouts"][-1]["active"]:
        problems.append("  not shown as active")
    if any(w[0] == L.PARKING for w in now.values()):
        problems.append("  a window was left parked")
    failures += bool(problems)
    print("FAIL" if problems else "ok  ", label, *problems, sep="\n" if problems else " ")


def round_trip(label, rng, **options):
    saved = rects()
    layout_id = L.run(["save", label])["layouts"][-1]["id"]
    scramble(rng)
    result = L.run(["load", layout_id])
    if result["missing"]:
        print("missing", result)
    check(label, saved, **options)
    return layout_id


rng = random.Random(7)
second = next((m["name"] for m in L.query("monitors") if m["id"]), None)

for number in range(12):
    names = [f"w{i}" for i in range(rng.randint(2, 6))]
    L.dispatch("focus", workspace="1")
    for name in names:
        start(name)
        # Grow a tree of random shape, with splits of random size.
        L.dispatch("focus", window=ref(rng.choice(names[:names.index(name) + 1])))
        L.call(f'hl.dsp.layout("preselect {rng.choice("lrud")}")')
    for name in names:
        L.dispatch("focus", window=ref(name))
        L.call(f'hl.dsp.layout("splitratio {rng.uniform(0.6, 1.4):.3f} exact")')
    round_trip(f"random tiles {number} ({len(names)})", rng)
    close()

L.dispatch("focus", workspace="1")
start("a", "b", "c", "d", "e")
L.dispatch("window.move", workspace="3", follow=False, window=ref("c"))
L.dispatch("window.move", workspace="11", follow=False, window=ref("d"))
L.dispatch("workspace.move", workspace="11", monitor=second)
L.dispatch("window.float", action="on", window=ref("e"))
L.dispatch("window.resize", x=500, y=300, window=ref("e"))
L.dispatch("window.move", x=200, y=150, window=ref("e"))
mixed = round_trip("two monitors, hidden workspace and a floating window", rng)
before = {c["address"]: c["at"] for c in L.query("clients")}
L.run(["load", mixed])
failures += before != {c["address"]: c["at"] for c in L.query("clients")}
print("loading it again moves nothing:", before == {c["address"]: c["at"] for c in L.query("clients")})

saved = rects()
L.dispatch("focus", workspace="1")
start("stranger")
L.run(["load", mixed])
check("a window that isn't in the layout", saved)
print("the stranger went to", rects()["stranger"][0])

close("a", "stranger")
L.run(["load", mixed])
check("a closed app opens again", saved)

L.dispatch("window.fullscreen", mode="fullscreen", action="set", window=ref("a"))
round_trip("a fullscreen window", rng, exact=None)
close()

start("here", cwd="/usr/share")
moved = L.run(["save", "directory"])["layouts"][-1]["id"]
close()
L.run(["load", moved])
pid = L.query("clients")[0]["pid"]
until(lambda: L.shell_directory(pid), "the shell")
print("the terminal reopened in", L.shell_directory(pid))
failures += L.shell_directory(pid) != "/usr/share"
close()

L.dispatch("focus", workspace="5")
subprocess.run(["omarchy-hyprland-workspace-layout-toggle", "scrolling"], check=True)
start("s1", "s2", "s3")
for name, width in {"s1": 0.3, "s2": 0.6, "s3": 0.45}.items():
    L.dispatch("focus", window=ref(name))
    L.call(f'hl.dsp.layout("colresize {width}")')
order = lambda: [n for n, _ in sorted(rects().items(), key=lambda item: item[1][3][0])]
was = order()
strip = round_trip("a scrolling workspace", rng, exact=None)
print("columns in order:", was == order())
failures += was != order()
close()

sys.exit(f"{failures} failed" if failures else 0)
