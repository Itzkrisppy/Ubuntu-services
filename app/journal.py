"""Follows the log of one service, with journalctl."""
import datetime, grp, json, os
from gi.repository import Gio, GLib

from wording import clean

LINES = 1000


def parse(line):
    """One line of journalctl's JSON as (time, priority, message, boot), or None."""
    try:
        entry = json.loads(line)
        when = datetime.datetime.fromtimestamp(int(entry["__REALTIME_TIMESTAMP"]) / 1e6)
        priority = entry.get("PRIORITY", 6)
        priority = int(priority) if str(priority).isdigit() else 6
        return when, priority, clean(entry.get("MESSAGE")), entry.get("_BOOT_ID", "")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def readable():
    """Whether this account may read the whole system's log."""
    if os.geteuid() == 0:
        return True
    names = set()
    for group in os.getgroups():
        try:
            names.add(grp.getgrgid(group).gr_name)
        except KeyError:
            pass
    return bool(names & {"adm", "systemd-journal", "wheel"})


class Follower:
    """Gives entries in batches, the old ones first and then new ones as they come, until stop()."""

    def __init__(self, name, user, entries, failed):
        self.entries, self.failed = entries, failed
        self.batch, self.timer = [], 0
        self.cancel = Gio.Cancellable()
        self.process = None
        args = ["journalctl", "--all", "--quiet", "--follow", f"--lines={LINES}", "--output=json",
                "--output-fields=MESSAGE,PRIORITY,_BOOT_ID", f"--{'user-' if user else ''}unit={name}"]
        try:
            self.process = Gio.Subprocess.new(args, Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error as error:
            failed(error.message)
            return
        self.stream = Gio.DataInputStream.new(self.process.get_stdout_pipe())
        self.read()

    def read(self):
        self.stream.read_line_async(GLib.PRIORITY_DEFAULT_IDLE, self.cancel, self.on_line)

    def on_line(self, stream, result):
        if self.cancel.is_cancelled():
            return
        try:
            line, _length = stream.read_line_finish(result)
        except GLib.Error as error:
            return self.failed(error.message)
        if line is None:
            self.flush()
            return self.failed("journalctl stopped")
        entry = parse(line)
        if entry:
            self.batch.append(entry)
            if not self.timer:
                self.timer = GLib.timeout_add(60, self.flush)
        self.read()

    def flush(self):
        self.timer = 0
        if self.batch:
            batch, self.batch = self.batch, []
            self.entries(batch)
        return GLib.SOURCE_REMOVE

    def stop(self):
        self.cancel.cancel()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.process:
            self.process.force_exit()
