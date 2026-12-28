"""Asks systemd about services, over D-Bus. Only reads: no call in this file changes a service."""
import os, time
from gi.repository import Gio, GLib

BUS = "org.freedesktop.systemd1"
PATH = "/org/freedesktop/systemd1"
MANAGER = BUS + ".Manager"
NEVER = 2 ** 64 - 1


def descriptions(path, cache={}):
    """The Description= of a unit file that systemd has not loaded."""
    try:
        stamp = os.stat(path).st_mtime_ns
        if cache.get(path, (None,))[0] != stamp:
            found = ""
            with open(path, encoding="utf-8", errors="replace") as file:
                for line in file:
                    if line.startswith("Description="):
                        found = line.partition("=")[2].strip()
            cache[path] = stamp, found
        return cache[path][1]
    except OSError:
        return ""


def merge(units, files, describe=descriptions, resolve=os.path.realpath):
    """Puts the loaded units and the unit files on disk together: {name: service}.

    Left out: names other units mention but that are not installed, and templates (name@.service), which are not
    services until something starts one. A second name for a service (sshd for ssh) becomes one of its aliases.
    """
    states, aliases, services = {}, {}, {}
    paths = {}
    for path, state in files:
        name = os.path.basename(path)
        if state == "alias":
            aliases.setdefault(os.path.basename(resolve(path)), []).append(name)
        else:
            states[name], paths[name] = state, path
    for name, description, load, active, sub, *_ in units:
        if load == "not-found":
            continue
        template = name.partition("@")[0] + "@.service" if "@" in name else name
        services[name] = {"name": name, "description": description, "load": load, "active": active, "sub": sub,
                          "start": states.get(name, states.get(template, ""))}
    for name, state in states.items():
        if name not in services and "@." not in name:
            load = "masked" if state.startswith("masked") else "loaded"
            services[name] = {"name": name, "description": describe(paths[name]) if load == "loaded" else "",
                              "load": load, "active": "inactive", "sub": "dead", "start": state}
    for name, service in services.items():
        if service["description"] == name:
            service["description"] = ""
        service["aliases"] = " ".join(sorted(aliases.get(name, [])))
    return services


class Manager:
    """One systemd: the computer's own, or the one that runs the user's services."""

    def __init__(self, user, changed):
        self.user, self.changed = user, changed
        self.bus = None
        self.waiting = 0
        self.busy = self.again = False

    def connect(self, done, failed):
        def ready(_source, result):
            try:
                self.bus = Gio.bus_get_finish(result)
            except GLib.Error as error:
                return failed(error.message)
            # Without Subscribe, systemd sends no signals.
            self.call("Subscribe", None, lambda _: None, lambda _: None)
            flags = Gio.DBusSignalFlags.NONE
            for signal in ("JobRemoved", "UnitFilesChanged", "Reloading"):
                self.bus.signal_subscribe(BUS, MANAGER, signal, PATH, None, flags, lambda *_: self.poke())
            self.bus.signal_subscribe(BUS, "org.freedesktop.DBus.Properties", "PropertiesChanged", None,
                                      BUS + ".Unit", flags, self.on_unit)
            done()
        Gio.bus_get(Gio.BusType.SESSION if self.user else Gio.BusType.SYSTEM, None, ready)

    def on_unit(self, _bus, _sender, path, *_):
        if path.endswith("_2eservice"):
            self.poke()

    def poke(self):
        """Something changed. Many signals come at once, so wait a moment and look once."""
        if not self.waiting:
            self.waiting = GLib.timeout_add(250, self.on_waited)

    def on_waited(self):
        self.waiting = 0
        self.changed(self)
        return GLib.SOURCE_REMOVE

    def call(self, method, args, done, failed, path=PATH, interface=MANAGER):
        def ready(bus, result):
            try:
                reply = bus.call_finish(result)
            except GLib.Error as error:
                return failed(Gio.DBusError.get_remote_error(error) and error.message.partition(": ")[2] or error.message)
            done(reply.unpack())
        self.bus.call(BUS, path, interface, method, args, None, Gio.DBusCallFlags.NONE, 10000, None, ready)

    def list(self, done, failed):
        """All services. A second request while one is running is done after it."""
        if self.busy:
            self.again = True
            return
        self.busy = True
        args = GLib.Variant("(asas)", ([], ["*.service"]))

        def finish(callback, value):
            self.busy = False
            if self.again:
                self.again = False
                self.poke()
            callback(value)

        def stop(message):
            finish(failed, message)

        def units(reply):
            self.call("ListUnitFilesByPatterns", args, lambda files: finish(done, merge(reply[0], files[0])), stop)
        self.call("ListUnitsByPatterns", args, units, stop)

    def details(self, name, done, failed):
        """Everything systemd knows about one service, with its processes and the next time a timer starts it."""
        props = {}
        everything = "org.freedesktop.DBus.Properties"

        def found(reply):
            path = reply[0]
            self.call("GetAll", GLib.Variant("(s)", (BUS + ".Unit",)), lambda r: unit(path, r), failed, path, everything)

        def unit(path, reply):
            props.update(reply[0])
            self.call("GetAll", GLib.Variant("(s)", (BUS + ".Service",)), service, failed, path, everything)

        def service(reply):
            props.update(reply[0])
            props["read"] = time.monotonic()
            self.call("GetUnitProcesses", GLib.Variant("(s)", (name,)), processes, lambda _: processes(([],)))

        def processes(reply):
            props["Processes"] = sorted((pid, line) for _group, pid, line in reply[0])
            timers = [unit for unit in props.get("TriggeredBy", []) if unit.endswith(".timer")]
            if timers:
                self.next_run(timers[0], lambda when: finish(when))
            else:
                finish(0)

        def finish(when):
            props["NextRun"] = when
            done(props)
        self.call("LoadUnit", GLib.Variant("(s)", (name,)), found, failed)

    def next_run(self, timer, done):
        """When a timer goes off next, in microseconds since 1970, or 0."""
        def found(reply):
            self.call("GetAll", GLib.Variant("(s)", (BUS + ".Timer",)), read, lambda _: done(0), reply[0],
                      "org.freedesktop.DBus.Properties")

        def read(reply):
            done(soonest(reply[0], time.time() * 1e6, time.monotonic() * 1e6))
        self.call("LoadUnit", GLib.Variant("(s)", (timer,)), found, lambda _: done(0))


def soonest(timer, now, monotonic):
    """A timer can have a clock time, a time counted from startup, or both. The first one to come counts."""
    times = []
    if timer.get("NextElapseUSecRealtime", 0) not in (0, NEVER):
        times.append(timer["NextElapseUSecRealtime"])
    if timer.get("NextElapseUSecMonotonic", 0) not in (0, NEVER):
        times.append(now + timer["NextElapseUSecMonotonic"] - monotonic)
    return int(min(times)) if times else 0


def unit_files(props):
    """[(path, text or None)] of the unit file and the files that change parts of it."""
    found = []
    for path in [props.get("FragmentPath", "")] + list(props.get("DropInPaths", [])):
        if path:
            try:
                with open(path, encoding="utf-8", errors="replace") as file:
                    found.append((path, file.read()))
            except OSError:
                found.append((path, None))
    return found
