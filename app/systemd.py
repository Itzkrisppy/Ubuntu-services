"""Talks to systemd over D-Bus: asks it about services, and starts and stops them.

Only `act` and `reload` change something. For the computer's own services systemd lets Ubuntu ask for a password first.
"""
import collections, os, time
from gi.repository import Gio, GLib

BUS = "org.freedesktop.systemd1"
PATH = "/org/freedesktop/systemd1"
MANAGER = BUS + ".Manager"
NEVER = 2 ** 64 - 1
VERBS = {"start": "StartUnit", "stop": "StopUnit", "restart": "RestartUnit"}
DENIED = ("org.freedesktop.DBus.Error.AccessDenied", "org.freedesktop.DBus.Error.InteractiveAuthorizationRequired",
          "org.freedesktop.DBus.Error.AuthFailed")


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
        self.jobs = {}  # starts and stops that systemd is working on: {path: what to do with the result}
        self.over = collections.OrderedDict()  # results that came before anybody waited for them

    def connect(self, done, failed):
        def ready(_source, result):
            try:
                self.bus = Gio.bus_get_finish(result)
            except GLib.Error as error:
                return failed(error.message)
            # Without Subscribe, systemd sends no signals.
            self.call("Subscribe", None, lambda _: None, lambda _: None)
            flags = Gio.DBusSignalFlags.NONE
            self.bus.signal_subscribe(BUS, MANAGER, "JobRemoved", PATH, None, flags, self.on_job)
            for signal in ("UnitFilesChanged", "Reloading"):
                self.bus.signal_subscribe(BUS, MANAGER, signal, PATH, None, flags, lambda *_: self.poke())
            self.bus.signal_subscribe(BUS, "org.freedesktop.DBus.Properties", "PropertiesChanged", None,
                                      BUS + ".Unit", flags, self.on_unit)
            done()
        Gio.bus_get(Gio.BusType.SESSION if self.user else Gio.BusType.SYSTEM, None, ready)

    def on_unit(self, _bus, _sender, path, *_):
        if path.endswith("_2eservice"):
            self.poke()

    def on_job(self, _bus, _sender, _path, _interface, _signal, args):
        _number, job, _unit, result = args.unpack()
        if job in self.jobs:
            self.jobs.pop(job)(result)
        else:
            self.over[job] = result
            if len(self.over) > 50:
                self.over.popitem(last=False)
        self.poke()

    def poke(self):
        """Something changed. Many signals come at once, so wait a moment and look once."""
        if not self.waiting:
            self.waiting = GLib.timeout_add(250, self.on_waited)

    def on_waited(self):
        self.waiting = 0
        self.changed(self)
        return GLib.SOURCE_REMOVE

    def call(self, method, args, done, failed, path=PATH, interface=MANAGER, ask=False):
        """`ask`: Ubuntu may ask for a password, and that can take as long as it takes. If the answer is no, `failed` gets
        an empty message."""
        def ready(bus, result):
            try:
                reply = bus.call_finish(result)
            except GLib.Error as error:
                name = Gio.DBusError.get_remote_error(error)
                return failed("" if name in DENIED else name and error.message.partition(": ")[2] or error.message)
            done(reply.unpack())
        flags = Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION if ask else Gio.DBusCallFlags.NONE
        self.bus.call(BUS, path, interface, method, args, None, flags, GLib.MAXINT32 if ask else 10000, None, ready)

    def act(self, verb, name, accepted, done, failed):
        """Starts, stops or restarts a service: accepted() when systemd begins, done(result) when it is ready."""
        def queued(reply):
            accepted()
            if reply[0] in self.over:
                done(self.over.pop(reply[0]))
            else:
                self.jobs[reply[0]] = done
        self.call(VERBS[verb], GLib.Variant("(ss)", (name, "replace")), queued, failed, ask=True)

    def reload(self, done, failed):
        """Lets systemd read all unit files again."""
        self.call("Reload", None, lambda _: done(), failed, ask=True)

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
