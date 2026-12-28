"""python3 -m unittest discover tests"""
import ast, datetime, glob, io, json, os, re, stat, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import files, journal, save, systemd, wording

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
            shown = files.attached({"FragmentPath": path, "DropInPaths": [path + ".none"]})
            self.assertEqual([entry["text"] is None for entry in shown], [False, True])
        self.assertEqual(files.attached({"FragmentPath": ""}), [])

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
        self.assertEqual(wording.status("Stopped", {"ActiveState": "inactive"}, NOW), "Stopped")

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


class Folder(unittest.TestCase):
    """Tests with files, in a folder of their own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = os.path.realpath(folder.name)

    def file(self, name, data=b"text\n", mode=0o644):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as file:
            file.write(data)
        os.chmod(path, mode)
        return path

    def content(self, path):
        with open(path, "rb") as file:
            return file.read()


class Scripts(Folder):
    def found(self, *words, **props):
        return files.scripts({"ExecStart": [(words[0], list(words))]} | props)

    def test_which_files(self):
        run, conf = self.file("run", b"#!/bin/sh\n"), self.file("app.conf")
        self.file("bot/main.py")
        self.assertEqual(self.found(run), [(run, "Script")])
        self.assertEqual(self.found("/bin/true", "--config=" + conf), [(conf, "Used by the command")])
        self.assertEqual(self.found("/bin/sh", "-c", f"cd / && {run} --now; echo $X{conf}"), [(run, "Script")])
        self.assertEqual(self.found("/bin/true", "main.py", "-x", WorkingDirectory=self.folder + "/bot"),
                         [(self.folder + "/bot/main.py", "Script")])
        self.assertEqual(self.found(run, RootDirectory="/srv"), [])

    def test_programs_folders_and_missing_files_are_left_out(self):
        program = self.file("program", b"\x7fELF\0\0")
        self.assertEqual(self.found(program, self.folder, self.folder + "/none", "/dev/null"), [])

    def test_read_notices_a_change(self):
        path = self.file("a")
        self.assertEqual(files.read(path)[1], "text\n")
        self.file("a", b"other text\n")
        self.assertEqual(files.read(path)[1], "other text\n")


class Places(Folder):
    def entry(self, path, kind="Unit file", data=b"[Unit]\n"):
        return {"path": path, "kind": kind, "data": data, "text": data.decode("utf-8", "replace"), "why": ""}

    def test_package_files_are_not_touched(self):
        path, note = files.place(self.entry("/usr/lib/systemd/system/a.service"), False)
        self.assertEqual(path, "/etc/systemd/system/a.service")
        self.assertIn("original stays", note)
        change = self.entry("/usr/lib/systemd/system/a.service.d/b.conf", "Change to the unit file")
        self.assertEqual(files.place(change, False)[0], "/etc/systemd/system/a.service.d/b.conf")
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=self.folder):
            self.assertEqual(files.place(self.entry("/usr/lib/systemd/user/a.service"), True)[0],
                             self.folder + "/systemd/user/a.service")

    def test_own_files_are_saved_in_place(self):
        self.assertEqual(files.place(self.entry("/etc/systemd/system/a.service"), False), ("/etc/systemd/system/a.service", ""))
        path = self.file("run.sh")
        self.assertEqual(files.place(self.entry(path, "Script"), False), (path, ""))
        self.assertTrue(files.mine(path))
        self.assertTrue(files.mine(self.folder + "/new/folder/file"))
        self.assertFalse(files.mine("/etc/passwd"))

    def test_what_cannot_be_edited(self):
        for entry in (self.entry("/run/systemd/transient/a.service"), self.entry("/etc/systemd/system/a.service", data=b"\xff"),
                      self.entry("/usr/lib/systemd/system/service.d/a.conf", "Change to the unit file"),
                      self.entry("/x") | {"text": None, "why": "No."}):
            path, why = files.place(entry, False)
            self.assertIsNone(path)
            self.assertTrue(why)

    def test_original(self):
        own = self.file("config/systemd/user/a.service")
        package = self.file("data/systemd/user/a.service")
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=self.folder + "/config", XDG_DATA_HOME=self.folder + "/data"):
            self.assertEqual(files.original(self.entry(own), True), package)
            self.assertIsNone(files.original(self.entry(package), True))
            os.unlink(package)
            self.assertIsNone(files.original(self.entry(own), True))

    def test_check(self):
        entries = [self.entry("/x/a.service"), self.entry("/y/a.service.d/b.conf", "Change to the unit file"),
                   self.entry("/z/run.sh", "Script")]
        unit = files.rehearse(self.folder, entries, entries[1], "[Service]\n")
        self.assertEqual((self.content(unit), self.content(unit + ".d/b.conf")), (b"[Unit]\n", b"[Service]\n"))
        self.assertEqual(len(os.listdir(self.folder)), 2)
        said = f"{unit}:5: Unknown key.\n{unit}.d/b.conf:2: Bad.\na.service: Command /nope is not executable\n"
        self.assertEqual(files.mistakes(said, self.folder, entries[0]),
                         ["Line 5: Unknown key.", "b.conf, line 2: Bad.", "a.service: Command /nope is not executable"])

    def test_colors(self):
        self.assertEqual(files.colors("# x\n[Unit]\nA=b", True),
                         [(0, 3, "dim"), (4, 10, "section"), (4, 10, "bold"), (11, 12, "key"), (12, 13, "dim")])
        self.assertEqual(files.colors("a=1\n # x", False), [(4, 8, "dim")])


class Saving(Folder):
    def refuses(self, *args, run=save.write):
        with self.assertRaises(save.Refused):
            run(*args)

    def test_replaces_and_keeps_permissions(self):
        path = self.file("a", mode=0o750)
        os.setxattr(path, "user.note", b"x")
        save.write(path, b"new", save.fingerprint(b"text\n"))
        self.assertEqual((self.content(path), stat.S_IMODE(os.stat(path).st_mode)), (b"new", 0o750))
        self.assertEqual(os.getxattr(path, "user.note"), b"x")
        self.assertEqual(os.listdir(self.folder), ["a"])

    def test_never_over_something_else(self):
        path, old = self.file("a"), save.fingerprint(b"text\n")
        self.refuses(path, b"new", save.fingerprint(b"older"))
        self.refuses(path, b"new", None)
        self.refuses(self.folder + "/none", b"new", old)
        self.refuses(self.folder, b"new", old)
        self.refuses(path, save.fingerprint(b"older"), run=save.remove)
        self.assertEqual((self.content(path), os.listdir(self.folder)), (b"text\n", ["a"]))

    def test_not_through_links(self):
        path, old = self.file("real/a"), save.fingerprint(b"text\n")
        os.symlink(path, self.folder + "/link")
        os.symlink(self.folder + "/real", self.folder + "/folder")
        for link in ("/link", "/folder/a"):
            with self.assertRaises((save.Refused, OSError)):
                save.write(self.folder + link, b"new", old)
        self.assertEqual(self.content(path), b"text\n")

    def order(self, path, data=b"", own="/etc/systemd/system/", **order):
        line = json.dumps({"old": None, "remove": False, "reload": False} | order).encode()
        with mock.patch("sys.stdout", io.StringIO()) as said:
            return save.main(path, io.BytesIO(line + b"\n" + data), own), said.getvalue()

    def test_as_root(self):
        path, old = self.file("a"), save.fingerprint(b"text\n")
        self.assertEqual(self.order(path, b"line\nline", old=old), (0, ""))
        self.assertEqual(self.content(path), b"line\nline")
        self.assertEqual(self.order(self.folder + "/new", b"x")[0], 3)
        self.assertEqual(self.order(path, old=save.fingerprint(b"line\nline"), remove=True)[0], 3)
        own = self.folder + "/"
        self.assertEqual(self.order(self.folder + "/a.service.d/new", b"x", own)[0], 0)
        self.assertEqual(self.order(self.folder + "/a.service.d/../../new", b"x", own)[0], 3)
        self.assertEqual(self.order(path, b"", own, old=save.fingerprint(b"line\nline"), remove=True)[0], 0)
        self.assertFalse(os.path.exists(path))
        self.assertIn("too large", self.order(path, b"x" * (save.LIMIT + 1), own)[1])


class Control(unittest.TestCase):
    def test_nothing_changes_unasked(self):
        """The only calls that change something are in Manager.act and Manager.reload."""
        with open(os.path.join(os.path.dirname(__file__), "..", "app", "systemd.py")) as file:
            text = file.read()
        self.assertEqual(set(re.findall(r'self\.call\("(\w+)"', text)),
                         {"Subscribe", "ListUnitsByPatterns", "ListUnitFilesByPatterns", "LoadUnit", "GetAll", "GetUnitProcesses",
                          "Reload"})
        self.assertEqual((text.count("VERBS["), text.count("ask=True")), (1, 2))
        self.assertEqual(set(systemd.VERBS.values()), {"StartUnit", "StopUnit", "RestartUnit"})

    def test_risk(self):
        self.assertIn("desktop", wording.risk("stop", "gdm.service"))
        self.assertIn("desktop", wording.risk("restart", "gdm3.service", "display-manager.service"))
        self.assertIn("for a moment", wording.risk("restart", "NetworkManager.service"))
        self.assertIsNone(wording.risk("start", "gdm.service"))
        self.assertIsNone(wording.risk("stop", "systemd-timesyncd.service", "dbus-org.freedesktop.timesync1.service"))

    def test_outcome(self):
        self.assertEqual(wording.outcome("restart", "a.service", "done"), "a restarted")
        self.assertEqual(wording.outcome("stop", "a.service", "done", ["a.socket"]), "a stopped, but a.socket can start it again")
        self.assertEqual(wording.outcome("start", "a.service", "failed"), "a could not be started")
        self.assertIn("too long", wording.outcome("start", "a.service", "timeout"))
        self.assertEqual(wording.outcome("start", "a.service", "canceled"), "")


if __name__ == "__main__":
    unittest.main()
