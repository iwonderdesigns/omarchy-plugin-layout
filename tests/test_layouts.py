"""Run with: python3 -m unittest discover tests"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("layouts", Path(__file__).parent.parent / "scripts/layouts.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)


def window(name, rect, workspace="1", **extra):
    return {"class": name, "title": name, "workspace": workspace, "floating": False, "pinned": False,
            "fullscreen": 0, "rect": rect, "screen": [1920, 1080], **extra}


def arrangement(*windows, mode="dwindle", **extra):
    names = sorted({w["workspace"] for w in windows})
    return {"id": "x", "name": "n", "windows": list(windows),
            "workspaces": [{"name": n, "monitor": "A", "description": "", "visible": True, "mode": mode} for n in names], **extra}


LEFT, RIGHT = [12, 36, 941, 1032], [967, 36, 941, 1032]


class Trees(unittest.TestCase):
    def test_one_window_is_a_leaf(self):
        self.assertEqual(L.split_tree([window("a", LEFT)])["class"], "a")

    def test_halves_split_evenly(self):
        tree = L.split_tree([window("b", RIGHT), window("a", LEFT)], border=2)
        self.assertEqual((tree["axis"], tree["first"]["class"], tree["second"]["class"]), (0, "a", "b"))
        self.assertAlmostEqual(tree["ratio"], 1, places=2)

    def test_nested_splits_grow_outermost_first(self):
        tree = L.split_tree([window("a", LEFT), window("b", [967, 36, 941, 509]), window("c", [967, 559, 941, 509])], border=2)
        self.assertEqual([(s[0]["class"], s[1], s[3]["class"]) for s in L.tile_steps(tree)], [("a", 0, "b"), ("b", 1, "c")])

    def test_grouped_windows_dont_break_it(self):
        self.assertEqual(len(L.tile_steps(L.split_tree([window(n, LEFT) for n in "abc"]))), 2)


class Active(unittest.TestCase):
    def test_small_differences_and_other_windows_are_fine(self):
        saved = arrangement(window("a", LEFT))
        self.assertTrue(L.is_active(saved, arrangement(window("a", [14, 36, 939, 1032]), window("z", LEFT, "2"))))

    def test_moved_resized_or_missing_is_not(self):
        saved = arrangement(window("a", LEFT))
        self.assertFalse(L.is_active(saved, arrangement(window("a", RIGHT))))
        self.assertFalse(L.is_active(saved, arrangement(window("a", LEFT, "2"))))
        self.assertFalse(L.is_active(saved, arrangement(window("a", LEFT, floating=True))))
        self.assertFalse(L.is_active(saved, arrangement(window("b", LEFT))))
        self.assertFalse(L.is_active(saved, arrangement(window("a", LEFT), mode="scrolling")))

    def test_two_windows_of_one_app_may_swap_titles(self):
        saved = arrangement(window("a", LEFT, title="1"), window("a", RIGHT, title="2"))
        self.assertTrue(L.is_active(saved, arrangement(window("a", RIGHT, title="1"), window("a", LEFT, title="9"))))

    def test_the_fuller_layout_wins(self):
        part, full = arrangement(window("a", LEFT)), arrangement(window("a", LEFT), window("b", RIGHT))
        part["id"], full["id"] = "part", "full"
        self.assertEqual(L.active_ids([part, full], full), {"full"})

    def test_a_scrolled_strip_is_still_in_place(self):
        saved = arrangement(window("a", LEFT), mode="scrolling")
        self.assertTrue(L.is_active(saved, arrangement(window("a", [-900, 36, 941, 1032]), mode="scrolling")))

    def test_loading_tells_windows_apart_by_title(self):
        saved = [window("a", LEFT, title="1"), window("a", RIGHT, title="2")]
        self.assertEqual(L.match(saved, [window("a", LEFT, title="2"), window("a", RIGHT, title="1")], {}, True), {0: 1, 1: 0})


class Apps(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.write("web.desktop", "StartupWMClass=chrome-x.com__-Default\nExec=launch https://x.com/?a=1%%20b %U")
        self.write("handler.desktop", "StartupWMClass=Code\nNoDisplay=true\nExec=code --open-url %u")
        self.write("thecode.desktop", "StartupWMClass=Code\nExec=code %F\n[Desktop Action new-empty-window]\nExec=code --new-window %F")
        self.write("slack.desktop", "StartupWMClass=Slack\nExec=slack %U")

    def write(self, name, body):
        (self.dir / name).write_text("[Desktop Entry]\n" + body + "\n")

    def test_entries_by_class(self):
        for window_class, name in {"chrome-x.com__-Default": "web.desktop", "Code": "thecode.desktop", "slack": "slack.desktop"}.items():
            self.assertEqual(L.find_entry(window_class, [self.dir]), name)
        self.assertIsNone(L.find_entry("nope", [self.dir]))

    def test_commands(self):
        self.assertEqual(L.entry_command("web.desktop", False, [self.dir]), ["launch", "https://x.com/?a=1%20b"])
        self.assertEqual(L.entry_command("thecode.desktop", False, [self.dir]), ["code"])
        self.assertEqual(L.entry_command("thecode.desktop", True, [self.dir]), ["code", "--new-window"])

    def test_a_terminal_forgets_what_it_ran(self):
        with mock.patch.object(L, "find_entry", return_value=None), \
             mock.patch.object(L, "process", side_effect=lambda pid, what: "/usr/bin/foot\0-e\0rm\0-rf\0x\0" if what == "cmdline" else ""):
            self.assertEqual(L.launch_info({"class": "mine", "pid": 1}, False), {"command": ["/usr/bin/foot", "--app-id=mine"]})


class Store(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.file = Path(directory.name) / "deep/layouts.json"
        self.now = {"windows": [window("a", LEFT, address="0x1", pid=1)],
                    "workspaces": arrangement(window("a", LEFT))["workspaces"], "monitorFingerprint": [0, 1]}
        for patch in (mock.patch.object(L, "STORE", self.file), mock.patch.object(L, "launch_info", return_value={}),
                      mock.patch.object(L, "snapshot", side_effect=lambda: json.loads(json.dumps(self.now)))):
            patch.start()
            self.addCleanup(patch.stop)

    def test_save_edit_delete(self):
        saved = L.run(["save", "  My\nlayout ", "<b>x</b>"])["layouts"][0]
        self.assertEqual((saved["name"], saved["description"], saved["active"]), ("My layout", "<b>x</b>", True))
        self.assertEqual(stat.S_IMODE(os.stat(self.file).st_mode), 0o600)
        edited = L.run(["edit", saved["id"], "Other"])["layouts"][0]
        self.assertEqual((edited["id"], edited["name"], edited["description"]), (saved["id"], "Other", ""))
        self.assertEqual(L.run(["update", saved["id"]])["layouts"][0]["name"], "Other")
        self.assertEqual(L.run(["delete", saved["id"]])["layouts"], [])

    def test_bad_input(self):
        for args in (["save", "  "], ["delete", "nope"], ["load", "nope"], ["bogus"], []):
            with self.assertRaises(L.LayoutError):
                L.run(args)

    def test_wait_reports_a_load_until_it_ends(self):
        with tempfile.TemporaryDirectory() as runtime, mock.patch.dict(os.environ, XDG_RUNTIME_DIR=runtime):
            saved = L.run(["save", "One"])["layouts"][0]
            script = Path(__file__).parent.parent / "scripts/layouts.py"
            waiters = []

            def load(layout):
                waiter = subprocess.Popen([sys.executable, script, "wait"], stdout=subprocess.PIPE, text=True)
                self.addCleanup(waiter.stdout.close)
                waiters.append(waiter)
                self.assertTrue(json.loads(waiter.stdout.readline())["busy"])
                self.assertIsNone(waiter.poll())
                raise L.LayoutError("trouble")

            with mock.patch.object(L, "load", side_effect=load), self.assertRaises(L.LayoutError):
                L.run(["load", saved["id"]])
            self.assertFalse(json.loads(waiters[0].stdout.readline())["busy"])
            self.assertEqual(waiters[0].wait(5), 0)
            self.assertEqual(L.run(["wait"]), {"ok": True, "busy": False})

    def test_a_broken_file_is_never_overwritten(self):
        self.file.parent.mkdir()
        self.file.write_text("{ not json")
        with self.assertRaises(L.LayoutError):
            L.run(["save", "x"])
        self.assertEqual(self.file.read_text(), "{ not json")

    def test_layouts_share_a_named_setup_and_can_share_layout_names(self):
        first = L.run(["save", "Coding", "", "Home desk"])["layouts"][0]
        second = L.run(["save", "Coding"])["layouts"][1]
        self.assertEqual(first["monitorSetup"], second["monitorSetup"])
        self.assertEqual(first["monitorSetup"]["name"], "Home desk")
        self.assertTrue(first["monitorMatch"])
        self.assertEqual(len(L.read_data()["monitorSetups"]), 1)
        L.run(["setup-name", "  My\n desk  "])
        self.assertEqual([l["monitorSetup"]["name"] for l in L.status()["layouts"]], ["My desk", "My desk"])
        self.assertEqual(L.read_data()["monitorSetups"][0]["fingerprint"], [0, 1])

    def test_status_groups_layouts_without_reordering_the_store(self):
        L.run(["save", "First", "", "Office"])
        self.now["monitorFingerprint"] = [0]
        L.run(["save", "Travel", "", "Laptop"])
        self.now["monitorFingerprint"] = [0, 1]
        L.run(["save", "Another"])
        self.now["monitorFingerprint"] = [1]
        L.run(["save", "Desk", "", "home"])
        self.now["monitorFingerprint"] = [2]
        L.run(["save", "Client", "", "Cabin"])
        layouts = L.read_store()
        layouts[1].pop("monitorSetup")
        L.write_store(layouts)
        self.now["monitorFingerprint"] = [0, 1]
        self.assertEqual([l["name"] for l in L.status()["layouts"]],
                         ["First", "Another", "Client", "Desk", "Travel"])
        self.assertEqual(L.read_store(), layouts)

    def test_update_reassociates_only_its_layout_and_resyncs_windows(self):
        first = L.run(["save", "Coding", "", "Home desk"])["layouts"][0]
        second = L.run(["save", "Meetings"])["layouts"][1]
        original = L.read_data()["monitorSetups"][0].copy()
        self.now["monitorFingerprint"] = [0]
        mismatched = L.status()["layouts"]
        self.assertTrue(all(l["monitorMatch"] is False and not l["active"] for l in mismatched))
        self.now["windows"][0]["rect"] = RIGHT
        updated = L.run(["update", first["id"], "Laptop"])["layouts"]
        self.assertEqual(updated[0]["monitorSetup"]["name"], "Laptop")
        self.assertTrue(updated[0]["monitorMatch"])
        self.assertTrue(updated[0]["active"])
        self.assertFalse(updated[1]["monitorMatch"])
        self.assertEqual(updated[1]["monitorSetup"], second["monitorSetup"])
        self.assertEqual(L.read_store()[0]["windows"][0]["rect"], RIGHT)
        self.assertEqual(L.read_data()["monitorSetups"][0], original)
        self.now["monitorFingerprint"] = [0, 1]
        L.run(["update", first["id"]])
        self.assertEqual(len(L.read_data()["monitorSetups"]), 2)
        self.assertEqual(L.status()["layouts"][0]["monitorSetup"], original)

    def test_changed_ids_with_same_count_are_a_mismatch(self):
        L.run(["save", "Coding"])
        self.now["monitorFingerprint"] = [0, 2]
        self.assertFalse(L.status()["layouts"][0]["monitorMatch"])
        self.assertIsNone(L.status()["currentMonitorSetup"])
        self.now["monitorFingerprint"] = [0, 1, 2]
        self.assertFalse(L.status()["layouts"][0]["monitorMatch"])

    def test_resolution_change_keeps_the_setup_and_normalized_active_state(self):
        L.run(["save", "Coding", "", "Home desk"])
        self.now["windows"][0]["screen"] = [3840, 2160]
        self.now["windows"][0]["rect"] = [n * 2 for n in LEFT]
        saved = L.status()["layouts"][0]
        self.assertTrue(saved["monitorMatch"])
        self.assertTrue(saved["active"])
        self.assertEqual(saved["monitorSetup"]["name"], "Home desk")

    def test_legacy_layout_is_unknown_until_updated_and_stays_loadable(self):
        legacy = arrangement(window("a", LEFT))
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"version": 1, "layouts": [legacy]}))
        status = L.status()["layouts"][0]
        self.assertIsNone(status["monitorMatch"])
        self.assertIsNone(status["monitorSetup"])
        self.assertFalse(status["active"])
        with mock.patch.object(L, "load", return_value=[]) as load:
            self.assertTrue(L.run(["load", "x"])["ok"])
            load.assert_called_once_with(legacy)
        edited = L.run(["edit", "x", "Renamed"])["layouts"][0]
        self.assertIsNone(edited["monitorMatch"])
        updated = L.run(["update", "x", "Home desk"])["layouts"][0]
        self.assertTrue(updated["monitorMatch"])
        self.assertEqual(updated["monitorSetup"]["name"], "Home desk")
        self.assertEqual(json.loads(self.file.with_name("layouts.json.bak").read_text())["layouts"][0]["name"], "Renamed")

    def test_rename_and_edit_do_not_change_associations_or_fingerprints(self):
        layout = L.run(["save", "Coding", "", "Home desk"])["layouts"][0]
        self.now["monitorFingerprint"] = [0]
        L.run(["setup-name", "Laptop"])
        edited = L.run(["edit", layout["id"], "Work"])["layouts"][0]
        self.assertEqual(edited["monitorSetup"], layout["monitorSetup"])
        self.assertFalse(edited["monitorMatch"])
        L.run(["setup-name", "Travel"])
        self.assertEqual(L.status()["layouts"][0]["monitorSetup"], layout["monitorSetup"])

    def test_duplicate_setup_name_does_not_overwrite_store(self):
        L.run(["save", "Coding", "", "Home desk"])
        before = self.file.read_bytes()
        self.now["monitorFingerprint"] = [0]
        for args in (["save", "Other", "", "home DESK"], ["setup-name", "home desk"], ["update", L.read_store()[0]["id"], "HOME DESK"]):
            with self.assertRaises(L.LayoutError):
                L.run(args)
            self.assertEqual(self.file.read_bytes(), before)
        for name in ("", " \n "):
            with self.assertRaises(L.LayoutError):
                L.run(["setup-name", name])

    def test_mismatched_layout_remains_loadable(self):
        saved = L.run(["save", "Coding"])["layouts"][0]
        self.now["monitorFingerprint"] = [0]
        with mock.patch.object(L, "load", return_value=[]) as load:
            self.assertTrue(L.run(["load", saved["id"]])["ok"])
            self.assertEqual(load.call_args[0][0]["monitorSetup"], saved["monitorSetup"]["id"])

    def test_missing_setup_reference_is_unknown(self):
        L.run(["save", "Coding"])
        data = L.read_data()
        data["layouts"][0]["monitorSetup"] = "missing"
        L.write_store(data["layouts"])
        self.assertIsNone(L.status()["layouts"][0]["monitorMatch"])


class Monitors(unittest.TestCase):
    def test_snapshot_fingerprint_includes_empty_monitors_and_ignores_other_fields(self):
        monitors = [
            {"id": 1, "name": "B", "activeWorkspace": {"name": "11"}, "width": 1920, "height": 1080, "scale": 1},
            {"id": 0, "name": "A", "activeWorkspace": {"name": "1"}, "width": 1920, "height": 1080, "scale": 1},
        ]
        def query(what):
            return monitors if what == "monitors" else []
        with mock.patch.object(L, "query", side_effect=query):
            self.assertEqual(L.snapshot()["monitorFingerprint"], [0, 1])
            monitors.reverse()
            monitors[0].update(width=3840, height=2160, scale=2, transform=1, x=-1080, y=200,
                               name="renamed", description="replacement")
            self.assertEqual(L.snapshot()["monitorFingerprint"], [0, 1])
            monitors.pop()
            self.assertEqual(L.snapshot()["monitorFingerprint"], [0])


class Loading(unittest.TestCase):
    """Loads against a made-up desktop, where arranging puts matched windows in place."""

    def load(self, layout, frames, launched=True, obeys=True):
        self.clock, self.frame, self.arranged = 0.0, 0, []

        def state():
            now = frames[min(self.frame, len(frames) - 1)]
            for w in now:
                if obeys and w["address"] in self.placed:
                    w.update(self.placed[w["address"]])
            return {"windows": [dict(w) for w in now],
                    "workspaces": [{"name": n, "monitor": "A"} for n in {w["workspace"] for w in now}]}

        def sleep(seconds):
            self.clock += seconds
            self.frame += 1

        def arrange(_, pairs, now):
            self.arranged.append([now[j]["address"] for j in pairs.values()])
            for i, j in pairs.items():
                want = layout["windows"][i]
                self.placed[now[j]["address"]] = {"workspace": want["workspace"], "rect": want["rect"]}

        self.placed = {}
        first = state()["windows"]
        pairs = L.match(layout["windows"], first, {}, prefer_title=True)
        with mock.patch.multiple(L, snapshot=state, arrange=arrange, unpark=mock.DEFAULT,
                                 open_missing=lambda *_: (pairs, first, launched),
                                 query=lambda _: [{"name": "A", "description": ""}]), \
             mock.patch.object(L.time, "sleep", sleep), \
             mock.patch.object(L.time, "monotonic", lambda: self.clock):
            return L.load(layout)

    def test_a_splash_replaced_by_the_real_window_is_placed_again(self):
        layout = arrangement(window("slack", LEFT, "5"))
        splash, real = window("slack", RIGHT, "1", address="s"), window("slack", RIGHT, "1", address="r")
        self.assertEqual(self.load(layout, [[splash]] * 3 + [[]] * 3 + [[real]]), [])
        self.assertEqual(self.arranged, [["s"], ["r"]])

    def test_a_late_window_is_placed(self):
        layout = arrangement(window("a", LEFT), window("b", RIGHT, "2"))
        a, b = window("a", LEFT, address="a"), window("b", LEFT, address="b")
        self.assertEqual(self.load(layout, [[a]] * 8 + [[a, b]]), [])
        self.assertEqual(len(self.arranged), 2)

    def test_a_good_load_is_arranged_once(self):
        layout = arrangement(window("a", LEFT))
        self.load(layout, [[window("a", RIGHT, "3", address="a")]], launched=False)
        self.assertEqual(len(self.arranged), 1)
        self.assertLess(self.clock, 1.5)

    def test_a_window_that_wont_go_is_given_up_on(self):
        layout = arrangement(window("a", LEFT))
        self.load(layout, [[window("a", RIGHT, "3", address="a")]], obeys=False)
        self.assertEqual(len(self.arranged), 1 + L.CORRECTIONS)

    def test_the_wrong_monitor_is_misplaced(self):
        layout = arrangement(window("a", LEFT))
        now = {"windows": [window("a", LEFT)], "workspaces": [{"name": "1", "monitor": "B"}]}
        monitors = [{"name": "A"}, {"name": "B"}]
        self.assertTrue(L.misplaced(layout, {0: 0}, now, monitors))
        self.assertFalse(L.misplaced(layout, {0: 0}, now, monitors[1:]))


if __name__ == "__main__":
    unittest.main()
