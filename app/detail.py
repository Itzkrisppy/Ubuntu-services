"""The right side of the window: one service, with an overview, its log and its files."""
import collections, datetime, re
from gi.repository import Adw, GLib, Gtk, Pango

import files, journal, wording
from editor import Files
from paper import Paper, label

RELATIONS = [  # title, explanation, systemd's properties
    ("Started by", "Starts this service when it is time, or when something connects", ("TriggeredBy",)),
    ("Needs", "This service can't run without these", ("Requires", "Requisite", "BindsTo")),
    ("Also starts", "Started along with this service, but it runs without them too", ("Wants", "Upholds")),
    ("Used by", "These start this service, or need it", ("RequiredBy", "RequisiteOf", "BoundBy", "WantedBy", "UpheldBy")),
]
LEVELS = [("Everything", 7), ("Warnings and errors", 4), ("Errors", 3)]
LINKS = ("http", "https", "man", "info", "file")
KEEP = 5000  # log lines in memory


class Log(Gtk.Box):
    def __init__(self, toast):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.toast = toast
        self.entries = collections.deque(maxlen=KEEP)
        self.last = None  # the entry above the next one, to see where a day or a startup begins
        self.shown = 0
        self.bottom = True  # stay at the newest line
        self.level, self.words, self.waiting = 7, "", 0

        bar = Gtk.Box(spacing=8, css_classes=["bar"])
        self.search = Gtk.SearchEntry(placeholder_text="Search in log", hexpand=True)
        self.search.connect("search-changed", self.on_filter)
        self.levels = Gtk.DropDown.new_from_strings([name for name, _ in LEVELS])
        self.levels.set_tooltip_text("Which messages to show")
        self.levels.connect("notify::selected", self.on_filter)
        copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy the log shown here")
        copy.connect("clicked", self.on_copy)
        for child in (self.search, self.levels, copy):
            bar.append(child)
        self.append(bar)
        self.append(Gtk.Separator())

        self.paper = Paper()
        self.paper.tags["first"] = self.paper.text.create_tag("first")
        self.paper.tags["rest"] = self.paper.text.create_tag("rest")
        self.paper.tags["day"] = self.paper.text.create_tag("day", pixels_above_lines=14, pixels_below_lines=6,
                                                            weight=Pango.Weight.BOLD)
        self.paper.connect("realize", self.on_realize)
        self.scroller = Gtk.ScrolledWindow(child=self.paper, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        adjustment = self.scroller.get_vadjustment()
        adjustment.connect("value-changed", self.on_scroll)
        adjustment.connect("changed", self.on_grow)
        self.newest = Gtk.Button(label="Go to newest", halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=16,
                                 css_classes=["pill", "suggested-action"], visible=False)
        self.newest.connect("clicked", self.on_newest)
        overlay = Gtk.Overlay(child=self.scroller)
        overlay.add_overlay(self.newest)
        self.empty = Adw.StatusPage(icon_name="edit-find-symbolic")
        self.note = Adw.Banner()
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(overlay, "log")
        self.stack.add_named(self.empty, "empty")
        self.append(self.note)
        self.append(self.stack)
        self.clear()

    def on_realize(self, paper):
        """Long messages wrap next to the time, not under it."""
        layout = paper.create_pango_layout("00:00:00  ")
        width = layout.get_pixel_size()[0]
        paper.tags["first"].set_properties(left_margin=24, indent=-width)
        paper.tags["rest"].set_properties(left_margin=24 + width)

    def clear(self, note=""):
        self.entries.clear()
        self.note.set_title(note)
        self.note.set_revealed(bool(note))
        self.bottom = True
        self.newest.set_visible(False)
        self.redraw()

    def fits(self, entry):
        return entry[1] <= self.level and self.words in entry[2].casefold()

    def add(self, batch):
        if len(self.entries) + len(batch) > KEEP:
            self.entries.extend(batch)
            return self.redraw()
        self.entries.extend(batch)
        for entry in batch:
            self.write(entry)
        self.show_state()

    def write(self, entry):
        if not self.fits(entry):
            return
        when, priority, message, boot = entry
        paper, last = self.paper, self.last
        restarted = last and boot and last[3] and boot != last[3]
        if not last or restarted or last[0].date() != when.date():
            day = f"{when.strftime('%A')} {when.day} {when.strftime('%B %Y')}"
            paper.add(f"{day}{', after the computer restarted' if restarted else ''}\n", "day")
        color = ["error"] if priority <= 3 else ["warning"] if priority == 4 else []
        lines = message.split("\n")
        paper.add(when.strftime("%H:%M:%S  "), "first", "dim")
        paper.add(lines[0] + "\n", "first", *color)
        if len(lines) > 1:
            paper.add("\n".join(lines[1:]) + "\n", "rest", *color)
        self.last = entry
        self.shown += 1

    def redraw(self):
        self.paper.text.set_text("")
        self.last, self.shown = None, 0
        for entry in self.entries:
            self.write(entry)
        self.show_state()

    def show_state(self):
        self.stack.set_visible_child_name("log" if self.shown else "empty")
        self.empty.set_title("Nothing found" if self.entries else "The log is empty")
        self.empty.set_description("Try other words, or show everything." if self.entries
                                   else "This service has not written anything. New messages show up here.")

    def on_filter(self, *_):
        self.words = self.search.get_text().strip().casefold()
        self.level = LEVELS[self.levels.get_selected()][1]
        self.bottom = True
        self.redraw()

    def on_copy(self, _button):
        text = self.paper.text
        self.get_clipboard().set(text.get_text(text.get_start_iter(), text.get_end_iter(), False))
        self.toast("Log copied")

    def on_scroll(self, adjustment):
        self.bottom = adjustment.get_value() + adjustment.get_page_size() >= adjustment.get_upper() - 24
        self.newest.set_visible(not self.bottom)

    def on_grow(self, adjustment):
        if self.bottom and not self.waiting:
            self.waiting = GLib.idle_add(self.to_bottom)

    def to_bottom(self):
        self.waiting = 0
        adjustment = self.scroller.get_vadjustment()
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        return GLib.SOURCE_REMOVE

    def on_newest(self, _button):
        self.bottom = True
        self.to_bottom()


class Fact(Adw.ActionRow):
    """A name with a value under it. Hidden while there is no value."""

    def __init__(self, title):
        super().__init__(title=title, css_classes=["property"], use_markup=False, subtitle_selectable=True, visible=False)

    def show(self, value):
        value = str(value or "")
        if value != self.get_subtitle():
            self.set_subtitle(value)
        self.set_visible(bool(value))


class Several(Adw.ExpanderRow):
    """A row that opens to a list. It is only rebuilt when the list changes, so it stays open and in place."""

    def __init__(self, title, subtitle, make):
        super().__init__(title=title, subtitle=subtitle, use_markup=False, visible=False)
        self.make, self.items, self.rows = make, None, []
        self.count = Gtk.Label(css_classes=["dim-label", "numeric"])
        self.add_suffix(self.count)

    def show(self, items):
        if items == self.items:
            return
        self.items = items
        for row in self.rows:
            self.remove(row)
        self.rows = [self.make(item) for item in items]
        for row in self.rows:
            self.add_row(row)
        self.count.set_label(str(len(items)))
        self.set_visible(bool(items))


class Overview(Gtk.ScrolledWindow):
    def __init__(self, jump, known, show_log, toast):
        super().__init__(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.jump, self.known, self.toast = jump, known, toast
        self.cpu = None  # (when, nanoseconds used), to work out how busy it is

        self.trouble = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["problem"])
        self.trouble_title = label("", "heading", wrap=True)
        self.trouble_text = label("", wrap=True, selectable=True)
        self.trouble_lines = label("", "monospace", "lines", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                   selectable=True, margin_top=6)
        button = Gtk.Button(label="Show Log", halign=Gtk.Align.START, margin_top=6)
        button.connect("clicked", lambda _: show_log())
        for child in (self.trouble_title, self.trouble_text, self.trouble_lines, button):
            self.trouble.append(child)

        self.figures = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=12,
                                   row_spacing=12, min_children_per_line=2, max_children_per_line=4)
        self.values = {}
        for key, name in (("memory", "Memory"), ("cpu", "Processor"), ("tasks", "Tasks"), ("restarts", "Restarts")):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, css_classes=["card", "figure"])
            self.values[key] = label("–", "value")
            card.append(label(name, "dim-label", "caption"))
            card.append(self.values[key])
            self.figures.append(Gtk.FlowBoxChild(child=card, focusable=False))

        def group(title, rows):
            made = Adw.PreferencesGroup(title=title)
            for row in rows:
                made.add(row)
            return made
        self.facts = {key: Fact(title) for key, title in (
            ("start", "Starts by itself"), ("next", "Next run"), ("says", "It reports"), ("aliases", "Other names"),
            ("command", "Command"), ("pid", "Main process"), ("account", "Runs as"), ("restart", "Restarts by itself"))}
        self.processes = Several("Processes", "", self.process_row)
        self.relations = [(Several(title, text, self.unit_row), keys) for title, text, keys in RELATIONS]
        self.documents = Several("Documentation", "", self.document_row)
        facts = self.facts
        self.groups = [
            group("", [facts[key] for key in ("start", "next", "says", "aliases")]),
            group("Program", [facts[key] for key in ("command", "pid", "account", "restart")] + [self.processes]),
            group("Connections", [row for row, _ in self.relations] + [self.documents])]
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_start=24, margin_end=24,
                      margin_top=4, margin_bottom=32)
        for child in [self.trouble, self.figures] + self.groups:
            box.append(child)
        self.set_child(Adw.Clamp(child=box, maximum_size=900, tightening_threshold=700))
        self.box = box

    def reset(self):
        """Another service: show nothing until systemd has told about it."""
        self.box.set_visible(False)
        self.cpu = None
        self.trouble_lines.set_label("")
        self.trouble_lines.set_visible(False)
        self.get_vadjustment().set_value(0)
        for row in [self.processes, self.documents] + [row for row, _ in self.relations]:
            row.set_expanded(False)

    def process_row(self, process):
        pid, line = process
        return Adw.ActionRow(title=line or "?", subtitle=str(pid), use_markup=False, title_lines=2, title_selectable=True)

    def unit_row(self, name):
        row = Adw.ActionRow(title=name, use_markup=False)
        if self.known(name):
            row.set_activatable(True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic", css_classes=["dim-label"]))
            row.connect("activated", lambda _: self.jump(name))
        return row

    def document_row(self, link):
        page = re.fullmatch(r"man:([^()]+)\(([^()]+)\)", link)
        row = Adw.ActionRow(title=f"Manual page {page[1]} ({page[2]})" if page else link, use_markup=False)
        if link.partition(":")[0] in LINKS:
            row.set_activatable(True)
            row.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic", css_classes=["dim-label"]))
            row.connect("activated", lambda _: self.open(link))
        return row

    def open(self, link):
        def opened(launcher, result):
            try:
                launcher.launch_finish(result)
            except GLib.Error as error:
                if not error.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.toast("No app could open this link")
        Gtk.UriLauncher(uri=link).launch(self.get_root(), None, opened)

    def warn(self, entries):
        """The newest warnings and errors, for the box that says what went wrong."""
        lines = [entry[2].split("\n")[0][:300] for entry in entries if entry[1] <= 4][-3:]
        self.trouble_lines.set_label("\n".join(lines))
        self.trouble_lines.set_visible(bool(lines))

    def show(self, props, service, user):
        now = datetime.datetime.now()
        trouble = wording.problem(props)
        self.trouble.set_visible(bool(trouble))
        if trouble:
            self.trouble_title.set_label(trouble[0])
            self.trouble_text.set_label(trouble[1])
            self.trouble_text.set_visible(bool(trouble[1]))

        used, when = props.get("CPUUsageNSec", wording.NEVER), props["read"]
        busy = None
        if used != wording.NEVER:
            if self.cpu and when > self.cpu[0] and used >= self.cpu[1]:
                busy = (used - self.cpu[1]) / 1e7 / (when - self.cpu[0])
            self.cpu = when, used
        alive = bool(props.get("MainPID") or props["Processes"])
        self.figures.set_visible(alive)
        self.values["memory"].set_label(wording.size(props.get("MemoryCurrent")))
        self.values["cpu"].set_label(wording.percent(busy))
        self.values["tasks"].set_label(wording.number(props.get("TasksCurrent")))
        self.values["restarts"].set_label(wording.number(props.get("NRestarts")))

        facts = self.facts
        next_run = props["NextRun"]
        facts["start"].show(wording.start(props.get("UnitFileState") or service["start"], user, bool(next_run)))
        facts["next"].show(next_run and wording.moment(datetime.datetime.fromtimestamp(next_run / 1e6), now))
        facts["says"].show(props.get("StatusText"))
        facts["aliases"].show(service["aliases"].replace(" ", ", "))
        facts["command"].show(wording.command(props.get("ExecStart")))
        facts["pid"].show(props.get("MainPID"))
        account = props.get("User") or ("A temporary account" if props.get("DynamicUser") else "root")
        facts["account"].show("" if user or props.get("LoadState") != "loaded" else account)
        facts["restart"].show(wording.RESTARTS.get(props.get("Restart")))
        self.processes.show(props["Processes"])
        for row, keys in self.relations:
            names = {name for key in keys for name in props.get(key, [])}
            row.show(sorted(names, key=lambda name: (not name.endswith(".service"), name)))
        self.documents.show(list(props.get("Documentation", [])))
        self.box.set_visible(True)
        self.groups[1].set_visible(any(facts[key].get_visible() for key in ("command", "pid", "account", "restart")))
        self.groups[2].set_visible(self.documents.get_visible() or any(row.get_visible() for row, _ in self.relations))


class Detail(Gtk.Box):
    """jump(name) opens another service, known(name) says whether there is one with that name."""

    def __init__(self, jump, known, toast):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.toast = toast
        self.manager = self.service = self.props = self.follower = None
        self.starting = 0
        self.asked = None  # (manager, name) while systemd, or the person, has yet to agree to a start or stop

        self.icon = Gtk.Image(pixel_size=20, valign=Gtk.Align.CENTER)
        self.name = label("", "title-2", ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.about = label("", wrap=True)
        self.state = label("", "dim-label", wrap=True)
        title = Gtk.Box(spacing=10)
        title.append(self.icon)
        title.append(self.name)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        for child in (title, self.about, self.state):
            words.append(child)
        self.buttons = {}
        buttons = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
        for verb, text in (("start", "Start"), ("restart", "Restart"), ("stop", "Stop")):
            button = self.buttons[verb] = Gtk.Button(label=text, visible=False)
            button.connect("clicked", lambda _, verb: self.ask(verb), verb)
            buttons.append(button)
        self.buttons["start"].add_css_class("suggested-action")
        heading = self.heading = Gtk.Box(spacing=16, css_classes=["heading-box"])
        heading.append(words)
        heading.append(buttons)
        self.clamp = Adw.Clamp(child=heading, maximum_size=900, tightening_threshold=700)
        self.append(self.clamp)

        self.stack = Adw.ViewStack(vexpand=True)
        self.overview = Overview(jump, known, lambda: self.stack.set_visible_child_name("log"), toast)
        self.log = Log(toast)
        self.files = Files(self.saved, toast)
        self.stack.add_titled(self.overview, "overview", "Overview")
        self.stack.add_titled(self.log, "log", "Log")
        self.stack.add_titled(self.files, "file", "Files")
        # The log and the file use the full width, so the heading lines up with them.
        self.stack.connect("notify::visible-child-name", lambda stack, _: self.clamp.set_maximum_size(
            900 if stack.get_visible_child_name() == "overview" else 100000))
        self.append(self.stack)

    def open(self, manager, service):
        """Shows a service. What systemd knows about it comes a moment later."""
        self.close()
        self.manager, self.service, self.props = manager, service, None
        self.name.set_label(wording.short(service["name"]))
        self.name.set_tooltip_text(service["name"])
        self.overview.reset()
        self.files.reset()
        self.update(service)
        blind = not manager.user and not journal.readable()
        self.log.clear("Your account can't read the whole system log, so messages may be missing" if blind else "")
        # Not at once: with the arrow keys you pass many services.
        self.starting = GLib.timeout_add(120, self.follow)
        self.refresh()

    def follow(self):
        self.starting = 0
        self.follower = journal.Follower(self.service["name"], self.manager.user, self.on_entries,
                                         lambda message: self.toast("The log can't be read: " + message))
        return GLib.SOURCE_REMOVE

    def on_entries(self, batch):
        self.log.add(batch)
        self.overview.warn(self.log.entries)

    def close(self):
        if self.starting:
            GLib.source_remove(self.starting)
            self.starting = 0
        if self.follower:
            self.follower.stop()
        self.manager = self.service = self.props = self.follower = None

    def update(self, service):
        """The list has news about this service."""
        self.service = service
        self.about.set_label(service["description"])
        self.about.set_visible(bool(service["description"]))
        self.show_state(service["load"], service["active"], service["sub"])

    def show_state(self, load, active, sub):
        kind, words = wording.state(load, active, sub)
        self.icon.set_from_icon_name(f"services-{kind}-symbolic")
        self.icon.set_css_classes([kind])
        # The list can be ahead of the details: then the time in them belongs to the state before this one.
        if self.props and (self.props["ActiveState"], self.props["SubState"]) == (active, sub):
            words = wording.status(words, self.props, datetime.datetime.now())
        self.state.set_label(words)
        self.show_buttons(load, active)

    def show_buttons(self, load, active):
        props, on = self.props or {}, active not in ("inactive", "failed")
        waiting = self.asked == (self.manager, self.service["name"])
        for verb, button in self.buttons.items():
            button.set_visible(on == (verb != "start"))
            can = props.get("CanStart" if verb == "start" else "CanStop", False) and \
                (verb != "restart" or props.get("CanStart", False))
            button.set_sensitive(bool(can) and not waiting)
            button.set_tooltip_text("" if can or not props else "Starting this service is blocked" if load == "masked"
                                    else "This service does not allow that by hand")

    # Start, stop, restart

    def ask(self, verb):
        """Asks first if the desktop or the network would go with it."""
        manager, service = self.manager, self.service
        name = wording.short(service["name"])
        risk = wording.risk(verb, service["name"], service["aliases"])
        if not risk:
            return self.act(verb, manager, service["name"])
        dialog = Adw.AlertDialog(heading=f"{verb.capitalize()} {name}?", body=risk)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("go", verb.capitalize())
        dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _, answer: answer == "go" and self.act(verb, manager, service["name"]))
        dialog.present(self.get_root())

    def act(self, verb, manager, name):
        """Ubuntu asks for a password by itself when it is a service of the computer."""
        self.asked = manager, name
        sockets = [unit for unit in (self.props or {}).get("TriggeredBy", []) if unit.endswith((".socket", ".path"))]

        def answered():
            self.asked = None
            if self.service:
                self.show_state(self.service["load"], self.service["active"], self.service["sub"])

        def done(result):
            words = wording.outcome(verb, name, result, sockets)
            if words:
                self.toast(words)
            self.refresh()

        def failed(message):
            answered()
            self.toast(message or "Nothing changed, because permission was not given")
        manager.act(verb, name, answered, done, failed)
        if self.service:
            self.show_state(self.service["load"], self.service["active"], self.service["sub"])

    def saved(self, manager, name, words, unread):
        """A file of the service was changed. `unread`: systemd still has to read it."""
        def done():
            manager.poke()
            here = self.service and self.service["name"] == name and self.manager is manager
            if here and self.service["active"] not in ("inactive", "failed"):
                self.toast(words + ". Restart the service to use it.", "Restart",
                           lambda: self.service and self.service["name"] == name and self.ask("restart"))
            else:
                self.toast(words)
            self.refresh()
        if unread:
            manager.reload(done, lambda message: self.toast(
                f"{words}, but systemd has not read it: {message or 'permission was not given'}"))
        else:
            done()

    def refresh(self):
        if not self.service:
            return
        service, manager = self.service, self.manager

        def found(props):
            if self.service and self.service["name"] == service["name"] and self.manager is manager:
                self.props = props
                self.show_state(props["LoadState"], props["ActiveState"], props["SubState"])
                self.overview.show(props, self.service, manager.user)
                self.files.show(files.attached(props), manager, service["name"])

        def failed(message):
            if self.service and self.service["name"] == service["name"] and self.props is None:
                self.toast(f"systemd did not answer: {message}")
        manager.details(service["name"], found, failed)
