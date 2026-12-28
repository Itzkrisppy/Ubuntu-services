"""The files of a service in the window: a tab to look at them, and a dialog to edit one."""
import json, os, shutil, tempfile
from gi.repository import Adw, Gio, GLib, Gtk, Pango

import files, save
from paper import Paper, label

SAVE = ["pkexec", "--disable-internal-agent", os.path.join(os.path.dirname(os.path.realpath(__file__)), "save.py")]
VERIFY = ["systemd-analyze", "verify", "--man=no", "--recursive-errors=no"]


def run(command, data, done):
    """Runs a command without waiting for it: done(exit code, everything it said)."""
    flags = Gio.SubprocessFlags
    try:
        process = Gio.Subprocess.new(command, flags.STDIN_PIPE | flags.STDOUT_PIPE | flags.STDERR_MERGE)
    except GLib.Error as error:
        return done(-1, error.message)

    def ready(process, result):
        try:
            _, output, _ = process.communicate_finish(result)
        except GLib.Error as error:  # it stopped before it had read everything
            return done(process.get_exit_status() if process.get_if_exited() else -1, error.message)
        done(process.get_exit_status() if process.get_if_exited() else -1,
             output.get_data().decode("utf-8", "replace").strip() if output.get_size() else "")
    process.communicate_async(GLib.Bytes.new(data), None, ready)


def store(path, data, old, unit, user, done, delete=False):
    """Saves or deletes a file, with a password if it is not the user's own: done(problem, unread). The problem is None if
    it worked. `unread`: systemd still has to be told."""
    if files.mine(path):
        try:
            save.remove(path, old) if delete else save.write(path, data, old)
        except save.Refused as why:
            return done(str(why), False)
        except OSError as error:
            return done(error.strerror or str(error), False)
        return done(None, unit)
    order = {"old": old, "remove": delete, "reload": unit and not user}

    def finished(code, output):
        if code in (0, 4):
            done(None, code == 4 or unit and user)
        elif code in (126, 127):  # pkexec's own
            done("Permission was not given.", False)
        else:
            done(output or "It could not be saved.", False)
    run(SAVE + [path], json.dumps(order).encode() + b"\n" + data, finished)


def confirm(parent, heading, body, answer, go, cancel="Cancel"):
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", cancel)
    dialog.add_response("go", answer)
    dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.connect("response", lambda _, chosen: chosen == "go" and go())
    dialog.present(parent)
    return dialog


class Editor(Adw.Dialog):
    """Edits one file. Nothing happens to it until Save, and a unit file is checked by systemd before that."""

    def __init__(self, entry, entries, user, saved):
        name = os.path.basename(entry["path"])
        super().__init__(title=f"Edit {name}", content_width=860, content_height=680)
        self.entry, self.entries, self.user, self.saved = entry, entries, user, saved
        self.target, note = files.place(entry, user)
        self.unit = files.is_unit(entry)
        self.coloring = 0

        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _: self.close())
        self.button = Gtk.Button(label="Save", css_classes=["suggested-action"], sensitive=False, tooltip_text="Save (Ctrl+S)")
        self.button.connect("clicked", self.on_save)
        head = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False,
                             title_widget=Adw.WindowTitle(title=name, subtitle=entry["kind"]))
        head.pack_start(cancel)
        head.pack_end(self.button)
        self.paper = Paper(editable=True)
        self.paper.update_property([Gtk.AccessibleProperty.LABEL], [f"Text of {name}"])
        text = self.paper.text
        text.begin_irreversible_action()  # Ctrl+Z stops at the text of the file
        text.set_text(entry["text"])
        text.end_irreversible_action()
        text.place_cursor(text.get_start_iter())
        text.connect("changed", self.on_changed)
        self.paint()
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=self.paper, vexpand=True))
        view.add_top_bar(head)
        where = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, css_classes=["note"])
        where.append(label(f"Saves to {self.target}", "caption-heading", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                           selectable=True))
        if note:
            where.append(label(note, "caption", "dim-label", wrap=True))
        view.add_top_bar(where)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_child(self.toasts)
        self.set_focus(self.paper)
        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>s"),
                                           Gtk.CallbackAction.new(lambda *_: self.on_save() or True)))
        self.add_controller(keys)
        self.connect("close-attempt", self.on_close_attempt)
        self.connect("closed", self.on_closed)

    def text(self):
        text = self.paper.text.get_property("text")
        return text if not text or text.endswith("\n") or not self.entry["text"].endswith("\n") else text + "\n"

    def on_changed(self, _buffer):
        changed = self.text() != self.entry["text"]
        self.button.set_sensitive(changed and bool(self.text().strip()))
        self.set_can_close(not changed)
        if not self.coloring:
            self.coloring = GLib.timeout_add(150, self.paint)

    def paint(self):
        self.coloring = 0
        self.paper.paint_spans(files.colors(self.paper.text.get_property("text"), self.unit))
        return GLib.SOURCE_REMOVE

    def on_closed(self, _dialog):
        if self.coloring:
            GLib.source_remove(self.coloring)
            self.coloring = 0

    def on_close_attempt(self, _dialog):
        if self.paper.get_editable():  # not while it is being saved
            confirm(self, "Discard your changes?", "They have not been saved.", "Discard", self.force_close, "Keep Editing")

    def busy(self, busy):
        self.paper.set_editable(not busy)
        self.button.set_sensitive(not busy)
        self.button.set_label("Saving…" if busy else "Save")

    def on_save(self, *_):
        if not self.button.get_sensitive():
            return
        self.busy(True)
        text = self.text()
        if not self.unit:
            return self.store(text)
        folder = tempfile.mkdtemp(prefix="krisppy-services-")

        def checked(code, output):
            shutil.rmtree(folder, ignore_errors=True)
            found = files.mistakes(output, folder, self.entry) if code == 1 else []
            if not found:
                return self.store(text)
            self.busy(False)
            more = f"\n\nAnd {len(found) - 6} more." if len(found) > 6 else ""
            confirm(self, "systemd sees a problem", "\n\n".join(found[:6]) + more, "Save Anyway",
                    lambda: (self.busy(True), self.store(text)), "Keep Editing")
        try:
            unit = files.rehearse(folder, self.entries, self.entry, text)
        except OSError:
            return checked(0, "")
        # A check that hangs may not keep anybody from saving.
        run(["timeout", "15"] + VERIFY + (["--user"] if self.user else []) + [unit], b"", checked)

    def store(self, text):
        new = self.target != os.path.realpath(self.entry["path"])
        old = None if new else save.fingerprint(self.entry["data"])

        def done(problem, unread):
            if problem:
                self.busy(False)
                return self.toasts.add_toast(Adw.Toast(title="Not saved. " + problem, use_markup=False, timeout=6))
            self.force_close()
            self.saved(f"Saved {os.path.basename(self.entry['path'])}", unread)
        store(self.target, text.encode(), old, self.unit, self.user, done)


class Files(Gtk.Stack):
    """The tab: a choice of files, and the text of the chosen one. saved(manager, service, words, unread) after a change."""

    def __init__(self, saved, toast):
        super().__init__()
        self.saved, self.toast = saved, toast
        self.entries, self.manager, self.service = [], None, ""
        self.path = ""  # the file that is shown

        self.names = Gtk.StringList()
        self.choice = Gtk.DropDown(model=self.names, hexpand=True, tooltip_text="Which file to show")
        for setter, closed in ((self.choice.set_factory, True), (self.choice.set_list_factory, False)):
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", self.on_setup, closed)
            factory.connect("bind", self.on_bind)
            setter(factory)
        self.choice.connect("notify::selected", self.on_choice)
        self.back = Gtk.Button(label="Use Original", visible=False,
                               tooltip_text="Delete your version of this file, and use the one from the package again")
        self.back.connect("clicked", self.on_back)
        self.edit = Gtk.Button(label="Edit")
        self.edit.connect("clicked", self.on_edit)
        bar = Gtk.Box(spacing=8, css_classes=["bar"])
        for child in (self.choice, self.back, self.edit):
            bar.append(child)
        self.where = label("", "caption", "dim-label", "where", wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
        self.paper = Paper()
        self.scroller = Gtk.ScrolledWindow(child=self.paper, vexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for child in (bar, self.where, Gtk.Separator(), self.scroller):
            box.append(child)
        self.add_named(Gtk.Box(), "wait")
        self.add_named(box, "text")
        self.add_named(Adw.StatusPage(icon_name="text-x-generic-symbolic", title="No files",
                                      description="systemd made this service without a file."), "none")

    def on_setup(self, _factory, cell, closed):
        name = label("", ellipsize=Pango.EllipsizeMode.MIDDLE, width_chars=8 if closed else -1)
        kind = label("", "dim-label", "caption", ellipsize=Pango.EllipsizeMode.END)
        row = Gtk.Box(spacing=8) if closed else Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=4, margin_bottom=4)
        row.append(name)
        row.append(kind)
        cell.parts = name, kind
        cell.set_child(row)

    def on_bind(self, _factory, cell):
        path, _, kind = cell.get_item().get_string().partition("\n")
        cell.parts[0].set_label(os.path.basename(path))
        cell.parts[1].set_label(kind)

    def reset(self):
        """Another service: show nothing until systemd has told about it."""
        self.entries, self.path = [], ""
        self.set_visible_child_name("wait")

    def show(self, entries, manager, service):
        fresh = self.get_visible_child_name() == "wait"
        self.manager, self.service = manager, service
        if entries == self.entries and not fresh:
            return
        paths = [entry["path"] for entry in entries]
        # After the first edit of a package's unit file, the edited version has the same name and another path.
        names = [os.path.basename(path) for path in paths]
        position = paths.index(self.path) if self.path in paths else \
            names.index(os.path.basename(self.path)) if os.path.basename(self.path) in names else 0
        self.entries = []  # not on_choice while the list is being replaced
        self.names.splice(0, self.names.get_n_items(), [f"{entry['path']}\n{entry['kind']}" for entry in entries])
        self.entries = entries
        self.set_visible_child_name("text" if entries else "none")
        if entries:
            self.choice.set_selected(position)
            self.present_entry()

    def on_choice(self, *_):
        if self.entries:
            self.present_entry()

    def chosen(self):
        position = self.choice.get_selected()
        return self.entries[position] if position < len(self.entries) else None

    def present_entry(self):
        entry = self.chosen()
        if not entry:
            return
        paper = self.paper
        text = entry["text"] if entry["text"] is not None else entry["why"]
        if text != paper.text.get_property("text"):
            paper.text.set_text(text)
            paper.paint_spans(files.colors(text, files.is_unit(entry)) if entry["text"] is not None else [(0, len(text), "dim")])
        if entry["path"] != self.path:
            self.path = entry["path"]
            self.scroller.get_vadjustment().set_value(0)
        self.where.set_label(entry["path"])
        target, note = files.place(entry, self.manager.user)
        self.edit.set_sensitive(bool(target))
        self.edit.set_tooltip_text("Change this file" if target else note)
        self.back.set_visible(bool(files.original(entry, self.manager.user)))

    def on_edit(self, _button):
        manager, service = self.manager, self.service
        Editor(self.chosen(), self.entries, manager.user,
               lambda words, unread: self.saved(manager, service, words, unread)).present(self.get_root())

    def on_back(self, _button):
        entry, manager, service = self.chosen(), self.manager, self.service

        def done(problem, unread):
            if problem:
                return self.toast("Nothing changed. " + problem)
            self.saved(manager, service, "Using the original again", unread)
        confirm(self.get_root(), "Use the original again?",
                f"Your version is deleted: {entry['path']}\n\nThe one from the package is used instead: "
                f"{files.original(entry, manager.user)}", "Delete My Version",
                lambda: store(os.path.realpath(entry["path"]), b"", save.fingerprint(entry["data"]), True, manager.user, done,
                              delete=True))
