"""Run with: python3 -m unittest discover tests"""
import importlib.util
import json
import os
import stat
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
        now = {"windows": [window("a", LEFT, address="0x1", pid=1)], "workspaces": arrangement(window("a", LEFT))["workspaces"]}
        for patch in (mock.patch.object(L, "STORE", self.file), mock.patch.object(L, "launch_info", return_value={}),
                      mock.patch.object(L, "snapshot", side_effect=lambda: json.loads(json.dumps(now)))):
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

    def test_a_broken_file_is_never_overwritten(self):
        self.file.parent.mkdir()
        self.file.write_text("{ not json")
        with self.assertRaises(L.LayoutError):
            L.run(["save", "x"])
        self.assertEqual(self.file.read_text(), "{ not json")


if __name__ == "__main__":
    unittest.main()
