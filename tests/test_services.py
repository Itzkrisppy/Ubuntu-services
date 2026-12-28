"""python3 -m unittest discover tests"""
import ast, datetime, glob, json, os, re, sys, tempfile, unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import journal, systemd, wording

NOW = datetime.datetime(2026, 5, 20, 15, 0, 0)


def unit(name, description="", load="loaded", active="active", sub="running"):
    return name, description, load, active, sub, "", "/path", 0, "", "/"


def stamp(**ago):
    return int((NOW - datetime.timedelta(**ago)).timestamp() * 1e6)


class Merge(unittest.TestCase):
    def merge(self, units, files, links={}):
        return systemd.merge(units, files, lambda path: "from " + path, lambda path: links.get(path, path))

    def test_loaded_and_only_on_disk(self):
        found = self.merge([unit("a.service", "A")], [("/x/a.service", "enabled"), ("/x/b.service", "disabled")])
        self.assertEqual((found["a.service"]["start"], found["a.service"]["active"]), ("enabled", "active"))
        self.assertEqual((found["b.service"]["description"], found["b.service"]["active"]), ("from /x/b.service", "inactive"))

    def test_not_installed_and_templates_are_left_out(self):
        self.assertEqual(self.merge([unit("gone.service", load="not-found")], [("/x/t@.service", "enabled")]), {})

    def test_instance_starts_like_its_template(self):
        found = self.merge([unit("t@1.service")], [("/x/t@.service", "enabled")])
        self.assertEqual(found["t@1.service"]["start"], "enabled")

    def test_second_name_belongs_to_the_service(self):
        found = self.merge([unit("ssh.service")], [("/x/ssh.service", "enabled"), ("/x/sshd.service", "alias")],
                           {"/x/sshd.service": "/x/ssh.service"})
        self.assertEqual(list(found), ["ssh.service"])
        self.assertEqual(found["ssh.service"]["aliases"], "sshd.service")

    def test_masked_file(self):
        found = self.merge([], [("/x/m.service", "masked")])["m.service"]
        self.assertEqual((found["load"], found["description"]), ("masked", ""))

    def test_name_as_description_is_no_description(self):
        self.assertEqual(self.merge([unit("a.service", "a.service")], [])["a.service"]["description"], "")


class Files(unittest.TestCase):
    def test_description_and_unreadable_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.service")
            with open(path, "w") as file:
                file.write("[Unit]\nDescription=Old\nDescription=The last one = counts\n")
            self.assertEqual(systemd.descriptions(path), "The last one = counts")
            self.assertEqual(systemd.descriptions(path + ".none"), "")
            shown = systemd.unit_files({"FragmentPath": path, "DropInPaths": [path + ".none"]})
            self.assertEqual([text is None for _, text in shown], [False, True])
        self.assertEqual(systemd.unit_files({"FragmentPath": ""}), [])

    def test_soonest_timer(self):
        never = systemd.NEVER
        self.assertEqual(systemd.soonest({"NextElapseUSecRealtime": 500, "NextElapseUSecMonotonic": 60}, 100, 50), 110)
        self.assertEqual(systemd.soonest({"NextElapseUSecRealtime": 500, "NextElapseUSecMonotonic": never}, 100, 50), 500)
        self.assertEqual(systemd.soonest({"NextElapseUSecRealtime": 0, "NextElapseUSecMonotonic": never}, 100, 50), 0)


class Words(unittest.TestCase):
    def test_states(self):
        for given, kind in ((("loaded", "active", "running"), "running"), (("loaded", "active", "exited"), "finished"),
                            (("loaded", "failed", "failed"), "failed"), (("loaded", "inactive", "dead"), "stopped"),
                            (("masked", "inactive", "dead"), "blocked"), (("bad-setting", "inactive", "dead"), "failed"),
                            (("loaded", "activating", "auto-restart"), "busy")):
            self.assertEqual(wording.state(*given)[0], kind)

    def test_problems(self):
        failed = {"LoadState": "loaded", "ActiveState": "failed", "Result": "exit-code", "ExecMainCode": 1}
        self.assertEqual(wording.problem(failed | {"ExecMainStatus": 7})[1], "Exit code 7.")
        self.assertIn("could not be run", wording.problem(failed | {"ExecMainStatus": 203})[1])
        self.assertIn("SIGSEGV", wording.problem(failed | {"Result": "core-dump", "ExecMainCode": 3, "ExecMainStatus": 11})[1])
        again = failed | {"ActiveState": "activating", "SubState": "auto-restart", "ExecMainStatus": 1}
        self.assertIn("start it again", wording.problem(again)[1])
        broken = {"LoadState": "bad-setting", "LoadError": ("org.x", "Unit has a bad setting.")}
        self.assertEqual(wording.problem(broken)[1], "Unit has a bad setting.")
        self.assertIsNone(wording.problem({"LoadState": "loaded", "ActiveState": "active", "SubState": "running"}))

    def test_start(self):
        self.assertEqual(wording.start("static", timer=True), "Yes, on a timer")
        self.assertEqual(wording.start("masked", timer=True), "No, starting it is blocked")
        self.assertEqual(wording.start("enabled", user=True), "Yes, when you log in")

    def test_status(self):
        running = {"ActiveState": "active", "SubState": "running", "ActiveEnterTimestamp": stamp(hours=2)}
        self.assertEqual(wording.status("Running", running, NOW), "Running for 2 hours, since today at 13:00")
        failed = {"ActiveState": "failed", "SubState": "failed", "InactiveEnterTimestamp": stamp(days=1)}
        self.assertEqual(wording.status("Failed", failed, NOW), "Failed 1 day ago, yesterday at 15:00")
        self.assertIn("has not run", wording.status("Stopped", {"ActiveState": "inactive"}, NOW))

    def test_numbers(self):
        self.assertEqual([wording.size(count) for count in (None, wording.NEVER, 0, 2048, 15.1 * 1024 ** 2, 3 * 1024 ** 4)],
                         ["–", "–", "0 B", "2 KB", "15.1 MB", "3072 GB"])
        self.assertEqual([wording.percent(value) for value in (None, 0, .5, 140)], ["–", "0 %", "0.5 %", "140 %"])
        self.assertEqual([wording.duration(value) for value in (0, 59, 60, 7200)],
                         ["less than a minute", "59 seconds", "1 minute", "2 hours"])

    def test_dates(self):
        self.assertEqual(wording.moment(NOW + datetime.timedelta(days=1), NOW), "tomorrow at 15:00")
        self.assertEqual(wording.moment(datetime.datetime(2025, 1, 2, 3, 4), NOW), "2 January 2025 at 03:04")

    def test_names_and_commands(self):
        self.assertEqual(wording.short(r"app-my\x2dapp@x.service"), "app-my-app@x")
        self.assertEqual(wording.short(r"bad\xff.service"), r"bad\xff")
        self.assertEqual(wording.systemctl("restart", r"a\x2db.service", False), r"sudo systemctl restart 'a\x2db.service'")
        self.assertEqual(wording.systemctl("status", "a.service", False), "systemctl status a.service")
        self.assertEqual(wording.systemctl("stop", "a.service", True), "systemctl --user stop a.service")
        self.assertEqual(wording.command([("/bin/sh", ["sh", "-c", "echo $A", "$B", "it's here"])]), "sh -c 'echo $A' $B \"it's here\"")


class Journal(unittest.TestCase):
    def test_entries(self):
        entry = {"__REALTIME_TIMESTAMP": str(stamp()), "PRIORITY": "3", "MESSAGE": "\x1b[31mred\x1b[0m\n", "_BOOT_ID": "b"}
        self.assertEqual(journal.parse(json.dumps(entry)), (NOW, 3, "red", "b"))
        self.assertEqual(journal.parse(json.dumps(entry | {"MESSAGE": [104, 105, 255]}))[2], "hi\ufffd")
        self.assertEqual(journal.parse(json.dumps(entry | {"MESSAGE": None, "PRIORITY": None}))[1:3], (6, ""))

    def test_nonsense_is_skipped(self):
        for line in (b"", b"{", b"[]", b"{}", b'{"__REALTIME_TIMESTAMP": "x"}'):
            self.assertIsNone(journal.parse(line))


class FreshUbuntu(unittest.TestCase):
    def test_nothing_to_install(self):
        """Only Python's own modules, the app's files, and gi, which Ubuntu Desktop comes with."""
        files = glob.glob(os.path.join(os.path.dirname(__file__), "..", "app", "*.py"))
        allowed = sys.stdlib_module_names | {"gi"} | {os.path.basename(path)[:-3] for path in files}
        for path in files:
            with open(path) as file:
                for node in ast.walk(ast.parse(file.read())):
                    names = [name.name for name in node.names] if isinstance(node, ast.Import) else \
                        [node.module] if isinstance(node, ast.ImportFrom) else []
                    for name in names:
                        self.assertIn(name.partition(".")[0], allowed, path)


class ReadOnly(unittest.TestCase):
    def test_only_asks(self):
        """The promise in the README: no call to systemd that changes anything."""
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "systemd.py")) as file:
            text = file.read()
        self.assertEqual(set(re.findall(r'self\.call\("(\w+)"', text)),
                         {"Subscribe", "ListUnitsByPatterns", "ListUnitFilesByPatterns", "LoadUnit", "GetAll", "GetUnitProcesses"})


if __name__ == "__main__":
    unittest.main()
