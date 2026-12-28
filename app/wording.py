"""Turns what systemd reports into words. Nothing here talks to the computer, so all of it can be tested."""
import datetime, re, shlex

NEVER = 2 ** 64 - 1  # systemd's way of saying "not set"

# What a state looks like: kind -> the icon in app/icons and the CSS class
KINDS = ("running", "finished", "busy", "failed", "stopped", "blocked")

RESULTS = {
    "exit-code": "The program stopped with an error",
    "signal": "The program was ended by a signal",
    "core-dump": "The program crashed",
    "timeout": "It took too long to start or stop",
    "watchdog": "The program stopped responding",
    "start-limit-hit": "It failed too many times in a row, so systemd stopped trying",
    "oom-kill": "The computer ran out of memory and ended it",
    "resources": "systemd could not set up what it needs to run",
    "protocol": "The program did not report to systemd the way its unit file says it will",
    "exec-condition": "A check that has to pass before it starts did not pass",
}
# Exit codes that systemd itself gives when a program never got to start: `man systemd.exec`
EXITS = {
    200: "Its working folder could not be opened", 203: "Its program could not be run: missing, or not executable",
    209: "Its output could not be set up", 216: "Its group does not exist", 217: "Its user does not exist",
    226: "Its private view of the file system could not be set up", 238: "Its state folder could not be set up",
    239: "Its cache folder could not be set up", 240: "Its log folder could not be set up",
}
SIGNALS = {1: "SIGHUP", 2: "SIGINT", 3: "SIGQUIT", 4: "SIGILL", 6: "SIGABRT", 7: "SIGBUS", 8: "SIGFPE", 9: "SIGKILL",
           11: "SIGSEGV", 13: "SIGPIPE", 14: "SIGALRM", 15: "SIGTERM", 31: "SIGSYS"}
RESTARTS = {"no": "Never", "always": "Always", "on-success": "When it ends normally", "on-failure": "When it fails",
            "on-abnormal": "When it crashes or hangs", "on-abort": "When it crashes",
            "on-watchdog": "When it stops responding"}


def state(load, active, sub):
    """(kind, label) for a service."""
    if load == "masked":
        return "blocked", "Blocked"
    if load in ("error", "bad-setting"):
        return "failed", "Broken unit file"
    if active == "failed":
        return "failed", "Failed"
    if active in ("activating", "deactivating", "reloading", "refreshing", "maintenance"):
        if sub.startswith("auto-restart"):
            return "busy", "Waiting to restart"
        return "busy", {"activating": "Starting", "deactivating": "Stopping"}.get(active, "Reloading")
    if active == "active":
        return ("finished", "Finished") if sub == "exited" else ("running", "Running")
    return "stopped", "Stopped"


def start(file_state, user=False, timer=False):
    """When a service starts by itself. `timer`: a timer is set to start it."""
    if timer and file_state in ("static", "disabled", "indirect"):
        return "Yes, on a timer"
    login = "when you log in" if user else "when the computer starts"
    return {
        "enabled": f"Yes, {login}",
        "enabled-runtime": "Only until the computer restarts",
        "linked": "No", "linked-runtime": "No", "disabled": "No",
        "static": "Only when something else needs it",
        "indirect": "Only through another unit",
        "generated": f"Set up automatically, {login} or when needed",
        "transient": "No, it was made for one time only",
        "masked": "No, starting it is blocked", "masked-runtime": "No, blocked until the computer restarts",
    }.get(file_state, "Unknown")


def problem(props):
    """(title, explanation) when something is wrong with the service, otherwise None."""
    if props.get("LoadState") in ("error", "bad-setting"):
        detail = (props.get("LoadError") or ("", ""))[1]
        return "systemd can't read its unit file", detail or "The unit file has a mistake in it."
    waiting = props.get("SubState", "").startswith("auto-restart")
    if props.get("ActiveState") != "failed" and not waiting:
        return None
    result, code, status = props.get("Result", ""), props.get("ExecMainCode", 0), props.get("ExecMainStatus", 0)
    title = RESULTS.get(result, "It failed")
    if code == 1 and status in EXITS:
        title = "The program could not be started"
    parts = []
    if code == 1 and status:
        parts.append(f"{EXITS[status]} (exit code {status})." if status in EXITS else f"Exit code {status}.")
    elif code in (2, 3) and status:
        parts.append(f"Signal {SIGNALS.get(status, status)}.")
    if waiting:
        parts.append("systemd will start it again shortly.")
    return title, " ".join(parts)


DESKTOP = ("gdm", "gdm3", "lightdm", "sddm", "display-manager", "systemd-logind", "dbus", "dbus-broker")
NETWORK = ("NetworkManager", "systemd-networkd", "systemd-resolved", "wpa_supplicant")
VITAL = ("systemd-journald", "systemd-udevd", "polkit", "accounts-daemon")


def risk(verb, name, aliases=""):
    """What else goes when this service stops, to ask about it first. None if there is nothing special."""
    if verb == "start":
        return None
    names = [one.removesuffix(".service") for one in [name] + aliases.split()]
    if any(one in DESKTOP or one.startswith(("user@", "org.gnome.Shell@", "gnome-session")) for one in names):
        return "This can close your desktop at once, with everything that is open in it. Save your work first."
    if any(one in ("ssh", "sshd") for one in names):
        return None if verb == "restart" else "Nobody can log in to this computer over the network with SSH while it is stopped."
    if any(one in NETWORK for one in names):
        return "This interrupts the network connection" + (" for a moment." if verb == "restart" else " until you start it again.")
    if any(one in VITAL for one in names):
        return "Ubuntu needs this service to work properly. Without it other things can stop working too."
    return None


def outcome(verb, name, result, sockets=()):
    """What to say when a start or stop is over."""
    name, done = short(name), {"start": "started", "stop": "stopped", "restart": "restarted"}[verb]
    if result == "done":
        if verb == "stop" and sockets:
            return f"{name} stopped, but {sockets[0]} can start it again"
        return f"{name} {done}"
    if result == "canceled":  # something else was asked of it in the meantime
        return ""
    why = {"timeout": "it took too long", "dependency": "something it needs did not start",
           "skipped": "it does not have to run now"}.get(result)
    return f"{name} could not be {done}" + (f": {why}" if why else "")


def size(count):
    if count is None or count == NEVER:
        return "–"
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:.0f} {unit}" if unit in ("B", "KB") or count >= 100 else f"{count:.1f} {unit}"
        count /= 1024


def number(count):
    return "–" if count is None or count == NEVER else f"{count:,}"


def percent(value):
    if value is None:
        return "–"
    return "0 %" if value < .05 else f"{value:.1f} %" if value < 10 else f"{value:.0f} %"


def duration(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "less than a minute" if seconds < 5 else f"{seconds} seconds"
    for name, length in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= length:
            count = seconds // length
            return f"{count} {name}{'' if count == 1 else 's'}"


def moment(when, now):
    """A date and time, as short as it can be without being unclear."""
    days = (when.date() - now.date()).days
    clock = when.strftime("%H:%M")
    if days in (0, 1, -1):
        return f"{ {0: 'today', 1: 'tomorrow', -1: 'yesterday'}[days] } at {clock}"
    year = "" if when.year == now.year else f" {when.year}"
    return f"{when.day} {when.strftime('%B')}{year} at {clock}"


def status(words, props, now):
    """'Running for 2 hours, since today at 14:03' or 'Failed 2 hours ago, today at 14:03'."""
    active = props.get("ActiveState")
    lasting = active in ("active", "reloading", "refreshing") and props.get("SubState") != "exited"
    key = {"inactive": "InactiveEnterTimestamp", "failed": "InactiveEnterTimestamp"}.get(
        active, "ActiveEnterTimestamp" if lasting else "StateChangeTimestamp")
    stamp = props.get(key, 0)
    if not stamp or stamp == NEVER:
        return words  # never ran, or systemd has already forgotten when
    when = datetime.datetime.fromtimestamp(stamp / 1e6)
    length = duration((now - when).total_seconds())
    if lasting:
        return f"{words} for {length}, since {moment(when, now)}"
    return f"{words} {length} ago, {moment(when, now)}"


def quote(part):
    """Quotes a part of a command only if it has a space in it. For reading, not for pasting in a terminal."""
    if part and not re.search(r"\s", part):
        return part
    return f"'{part}'" if "'" not in part else '"' + part.replace('"', '\\"') + '"'


def command(exec_start):
    """The command lines in systemd's ExecStart property."""
    return "\n".join(" ".join(map(quote, entry[1])) for entry in exec_start or [])


def systemctl(verb, name, user):
    """A command to paste in a terminal. Only a change to the whole system needs sudo."""
    sudo = "" if user or verb == "status" else "sudo "
    return f"{sudo}systemctl {'--user ' if user else ''}{verb} {shlex.quote(name)}"


def short(name):
    """A name to show: without .service, and with systemd's codes like \\x2d turned back into characters."""
    name = name.removesuffix(".service")
    try:
        return re.sub(rb"\\x([0-9a-f]{2})", lambda match: bytes([int(match[1], 16)]), name.encode()).decode()
    except UnicodeDecodeError:
        return name


ESCAPES = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|[\x00-\x08\x0b-\x1f\x7f]")


def clean(message, limit=4000):
    """A log message without terminal colors and control characters. The journal gives odd bytes as a list."""
    if isinstance(message, list):
        try:
            message = bytes(message).decode("utf-8", "replace")
        except (TypeError, ValueError):
            message = "\n".join(str(part) for part in message)
    message = ESCAPES.sub("", str(message or "").replace("\r\n", "\n")).rstrip()
    return message if len(message) <= limit else message[:limit] + " …"
