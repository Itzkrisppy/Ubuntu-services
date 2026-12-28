#!/usr/bin/python3
"""Services: shows what systemd runs on this computer, and why something does not run. Starts and stops services, and
edits their files.

services.py [--user] [service]
"""
import json, os, sys
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

import wording
from detail import Detail
from paper import label
from systemd import Manager

APP_ID = "local.krisppy.Services"
HERE = os.path.dirname(os.path.realpath(__file__))
STATE = os.path.join(GLib.get_user_state_dir(), "krisppy-services", "window.json")
FILTERS = {  # name: (label, tooltip, kinds)
    "all": ("All", "Every installed service", wording.KINDS),
    "active": ("Active", "Running, or finished without problems", ("running", "finished", "busy")),
    "failed": ("Failed", "Something went wrong", ("failed",)),
    "off": ("Off", "Not running", ("stopped", "blocked")),
}
COMMANDS = [("Start", "start"), ("Stop", "stop"), ("Restart", "restart"), ("Start by Itself", "enable"),
            ("Don't Start by Itself", "disable"), ("Show Status", "status")]
SHORTCUTS = [
    ("Find", [("Search services", "<Control>f"), ("Overview, log, files", "<Alt>1 <Alt>2 <Alt>3"),
              ("System services, your services", "<Control>1 <Control>2")]),
    ("Window", [("Look again now", "<Control>r F5"), ("Copy the service's name", "<Control><Shift>c"),
                ("Keyboard shortcuts", "<Control>question"), ("Close", "<Control>w")]),
]


def included(name):
    """A text file that comes with the app: next to it when it is installed, otherwise one folder up."""
    for path in (os.path.join(HERE, name), os.path.join(HERE, "..", name)):
        if os.path.exists(path):
            with open(path) as file:
                return file.read().strip()
    return ""


def version():
    return included("VERSION")


class Item(GObject.Object):
    """A service in the list. `news` goes up when something about it changes."""
    news = GObject.Property(type=int, default=0)

    def __init__(self, service):
        super().__init__()
        self.set(service)

    def set(self, service):
        self.service = service
        self.kind, self.state = wording.state(service["load"], service["active"], service["sub"])
        self.title = wording.short(service["name"])
        self.words = f"{self.title} {service['name']} {service['aliases']} {service['description']}".casefold()


class Window(Adw.ApplicationWindow):
    def __init__(self, app, make_manager=Manager):
        super().__init__(application=app, title="Services", icon_name=APP_ID, width_request=360, height_request=400)
        self.managers = {}
        self.make_manager = make_manager
        self.items = {}
        self.current = ""   # the name of the service on the right
        self.wanted = ""    # a service to open once the list is there
        self.user = False
        self.toasts = Adw.ToastOverlay()

        self.split = Adw.NavigationSplitView(min_sidebar_width=300, max_sidebar_width=420, sidebar_width_fraction=.36,
                                             sidebar=self.make_sidebar(), content=self.make_content())
        self.split.connect("notify::show-content", self.on_back)
        self.split.connect("notify::collapsed", lambda *_: self.show_page(self.pages.get_visible_child_name()))
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720sp"))
        narrow.add_setter(self.split, "collapsed", True)
        narrow.add_setter(self.detail.overview.figures, "max-children-per-line", 2)
        narrow.add_setter(self.detail.heading, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(narrow)
        self.show_page("welcome")
        self.toasts.set_child(self.split)
        self.set_content(self.toasts)
        self.make_actions()
        self.restore()
        self.connect("close-request", self.on_close)
        self.timers = [GLib.timeout_add_seconds(2, self.on_tick), GLib.timeout_add_seconds(15, self.on_slow_tick)]

    # What is in the window

    def make_sidebar(self):
        self.scope = Adw.ToggleGroup(valign=Gtk.Align.CENTER)
        self.scope.add(Adw.Toggle(name="system", label="System", tooltip="Services of the computer itself"))
        self.scope.add(Adw.Toggle(name="user", label="User", tooltip="Services that run for your account"))
        self.scope.connect("notify::active-name", lambda group, _: self.load(group.get_active_name() == "user"))
        menu = Gio.Menu()
        menu.append("Look Again Now", "win.refresh")
        menu.append("Keyboard Shortcuts", "win.shortcuts")
        menu.append("About Services", "win.about")
        head = Adw.HeaderBar(title_widget=self.scope)
        head.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu", primary=True))

        self.search = Gtk.SearchEntry(placeholder_text="Search services", hexpand=True, search_delay=60)
        self.search.set_key_capture_widget(self)
        self.search.connect("search-changed", self.on_filter)
        self.search.connect("stop-search", lambda entry: entry.set_text(""))
        self.search.connect("activate", self.on_search_enter)
        self.filters = Adw.ToggleGroup(homogeneous=True, css_classes=["flat"])
        self.toggles = {}
        for name, (text, tooltip, _) in FILTERS.items():
            self.toggles[name] = Adw.Toggle(name=name, label=text, tooltip=tooltip)
            self.filters.add(self.toggles[name])
        self.filters.connect("notify::active-name", self.on_filter)
        tools = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_start=10, margin_end=10, margin_bottom=8)
        tools.append(self.search)
        tools.append(self.filters)

        self.store = Gio.ListStore(item_type=Item)
        self.filter = Gtk.CustomFilter.new(self.fits)
        self.sorter = Gtk.CustomSorter.new(self.compare)
        self.visible = Gtk.FilterListModel(model=Gtk.SortListModel(model=self.store, sorter=self.sorter), filter=self.filter)
        self.selection = Gtk.SingleSelection(model=self.visible, autoselect=False, can_unselect=True)
        self.selection.connect("notify::selected-item", self.on_selected)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.on_setup)
        factory.connect("bind", self.on_bind)
        factory.connect("unbind", lambda _, cell: cell.get_item().disconnect(cell.handler))
        self.list = Gtk.ListView(model=self.selection, factory=factory, css_classes=["navigation-sidebar", "services"])
        self.list.update_property([Gtk.AccessibleProperty.LABEL], ["Services"])
        self.nothing = Adw.StatusPage(icon_name="edit-find-symbolic", css_classes=["compact"])
        self.lists = Gtk.Stack(vexpand=True)
        self.lists.add_named(Adw.Spinner(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, width_request=32,
                                         height_request=32), "loading")
        self.lists.add_named(Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER), "list")
        self.lists.add_named(self.nothing, "nothing")
        self.summary = label("", "summary", "dim-label", "numeric", ellipsize=Pango.EllipsizeMode.END)

        view = Adw.ToolbarView(content=self.lists)
        view.add_top_bar(head)
        view.add_top_bar(tools)
        view.add_bottom_bar(self.summary)
        return Adw.NavigationPage(title="Services", child=view)

    def make_content(self):
        self.detail = Detail(self.jump, lambda name: name in self.items, self.toast)
        labels = Adw.InlineViewSwitcherDisplayMode.LABELS
        self.switcher = Adw.InlineViewSwitcher(stack=self.detail.stack, display_mode=labels)
        # On a narrow window the header has no room for it, and it gets a bar of its own.
        self.low_switcher = Adw.InlineViewSwitcher(stack=self.detail.stack, display_mode=labels, homogeneous=True,
                                                   margin_start=24, margin_end=24, margin_bottom=8)
        menu, names, commands = Gio.Menu(), Gio.Menu(), Gio.Menu()
        names.append("Copy Name", "win.copy-name")
        for text, verb in COMMANDS:
            commands.append(text, f"win.copy-command::{verb}")
        menu.append_section(None, names)
        menu.append_section("Copy the Command to", commands)
        self.more = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, tooltip_text="Copy name or command")
        head = Adw.HeaderBar(title_widget=self.switcher)
        head.pack_end(self.more)
        self.welcome = Adw.StatusPage()
        self.welcome_button = Gtk.Button(label="Show Failed Services", halign=Gtk.Align.CENTER,
                                         css_classes=["pill", "suggested-action"])
        self.welcome_button.connect("clicked", self.on_show_failed)
        self.welcome.set_child(self.welcome_button)
        self.pages = Gtk.Stack()
        self.pages.add_named(self.welcome, "welcome")
        self.pages.add_named(self.detail, "detail")
        view = Adw.ToolbarView(content=self.pages)
        view.add_top_bar(head)
        view.add_top_bar(self.low_switcher)
        return Adw.NavigationPage(title="Service", child=view)

    def show_page(self, name):
        self.pages.set_visible_child_name(name)
        narrow = self.split.get_collapsed()
        self.switcher.set_visible(name == "detail" and not narrow)
        self.low_switcher.set_visible(name == "detail" and narrow)
        self.more.set_visible(name == "detail")

    def make_actions(self):
        def add(name, run, *keys, kind=None):
            action = Gio.SimpleAction.new(name, kind and GLib.VariantType.new(kind))
            action.connect("activate", lambda _, value: run(value.unpack()) if value else run())
            self.add_action(action)
            if keys:
                self.get_application().set_accels_for_action(f"win.{name}", keys)
        add("refresh", self.refresh, "<Control>r", "F5")
        add("search", self.search.grab_focus, "<Control>f")
        add("shortcuts", self.show_shortcuts, "<Control>question")
        add("about", self.show_about)
        add("close", self.close, "<Control>w", "<Control>q")
        add("copy-name", self.copy_name, "<Control><Shift>c")
        add("copy-command", self.copy_command, kind="s")
        for name, run in (("tab", self.detail.stack.set_visible_child_name), ("scope", self.scope.set_active_name)):
            add(name, run, kind="s")
        app = self.get_application()
        for index, name in enumerate(("overview", "log", "file")):
            app.set_accels_for_action(f"win.tab::{name}", [f"<Alt>{index + 1}"])
        for index, name in enumerate(("system", "user")):
            app.set_accels_for_action(f"win.scope::{name}", [f"<Control>{index + 1}"])

    # The list

    def on_setup(self, _factory, cell):
        icon = Gtk.Image(valign=Gtk.Align.CENTER)
        name = label("", ellipsize=Pango.EllipsizeMode.MIDDLE)
        about = label("", "dim-label", "caption", ellipsize=Pango.EllipsizeMode.END)
        state = label("", "state", valign=Gtk.Align.CENTER)
        words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, hexpand=True, valign=Gtk.Align.CENTER)
        words.append(name)
        words.append(about)
        row = Gtk.Box(spacing=11)
        for child in (icon, words, state):
            row.append(child)
        cell.parts = icon, name, about, state
        cell.set_child(row)

    def on_bind(self, _factory, cell):
        item = cell.get_item()
        icon, name, about, state = cell.parts

        def show(*_):
            icon.set_from_icon_name(f"services-{item.kind}-symbolic")
            icon.set_css_classes([item.kind])
            icon.set_tooltip_text(item.state)
            name.set_label(item.title)
            about.set_label(item.service["description"])
            about.set_visible(bool(item.service["description"]))
            state.set_label(item.state)
            state.set_visible(item.kind in ("failed", "busy"))
            state.set_css_classes(["state", item.kind])
            cell.set_accessible_label(f"{item.title}, {item.state}")
            cell.set_accessible_description(item.service["description"])
        cell.handler = item.connect("notify::news", show)
        show()

    def fits(self, item):
        kinds = FILTERS[self.filters.get_active_name() or "all"][2]
        return item.kind in kinds and all(word in item.words for word in self.search.get_text().casefold().split())

    @staticmethod
    def compare(one, two, *_):
        """Failed services on top, then by name."""
        first, second = ((item.kind != "failed", item.title.casefold(), item.title) for item in (one, two))
        return (first > second) - (first < second)

    def load(self, user):
        """Switches between the services of the computer and those of the user."""
        self.user = user
        self.current = ""
        self.detail.close()
        self.show_page("welcome")
        self.split.set_show_content(False)
        self.items = {}
        self.store.remove_all()
        self.lists.set_visible_child_name("loading")
        self.welcome.set_title("")
        self.welcome.set_description("")
        self.welcome.set_icon_name(None)
        self.welcome_button.set_visible(False)
        self.summary.set_label("")
        manager = self.managers.get(user)
        if manager:
            return self.refresh()
        manager = self.managers[user] = self.make_manager(user, lambda which: which is self.managers.get(self.user) and self.refresh())

        def failed(message):
            self.managers.pop(user, None)
            if self.user == user:
                self.on_failed(message)
        manager.connect(lambda: self.user == user and self.refresh(), failed)

    def refresh(self):
        manager = self.managers.get(self.user)
        if not manager:
            return self.load(self.user)
        if manager.bus:
            manager.list(lambda services: manager is self.managers.get(self.user) and self.on_services(services),
                         lambda message: manager is self.managers.get(self.user) and self.on_failed(message))
            self.detail.refresh()

    def on_failed(self, message):
        if self.items:
            return self.toast("systemd did not answer: " + message)
        self.nothing.set_title("Can't reach systemd")
        self.nothing.set_description(message)
        self.lists.set_visible_child_name("nothing")

    def on_services(self, services):
        added, moved = [], False
        for name in [name for name in self.items if name not in services]:
            found, position = self.store.find(self.items.pop(name))
            if found:
                self.store.remove(position)
        for name, service in services.items():
            item = self.items.get(name)
            if not item:
                item = self.items[name] = Item(service)
                added.append(item)
            elif item.service != service:
                item.set(service)
                item.news += 1
                moved = True
                if name == self.current:
                    self.detail.update(service)
        if added:
            self.store.splice(self.store.get_n_items(), 0, added)
        if moved:
            self.sorter.changed(Gtk.SorterChange.DIFFERENT)
            self.filter.changed(Gtk.FilterChange.DIFFERENT)
        if self.current and self.current not in services:
            self.toast(f"{wording.short(self.current)} is gone")
            self.current = ""
            self.detail.close()
            self.show_page("welcome")
            self.split.set_show_content(False)
        self.show_summary()
        self.show_lists()
        self.reselect()
        if self.wanted:
            wanted, self.wanted = self.wanted, ""
            self.find(wanted)

    def show_summary(self):
        kinds = [item.kind for item in self.items.values()]
        total, failed = len(kinds), kinds.count("failed")
        active = sum(kind in FILTERS["active"][2] for kind in kinds)
        self.summary.set_label(f"{total} services, {active} active, {failed or 'none'} failed")
        self.toggles["failed"].set_label(f"Failed {failed}" if failed else "Failed")
        if failed:
            self.welcome.set_icon_name("services-failed-symbolic")
            self.welcome.set_title("1 service failed" if failed == 1 else f"{failed} services failed")
            self.welcome.set_description("Open it to see what went wrong." if failed == 1 else "Open one to see what went wrong.")
        else:
            self.welcome.set_icon_name("services-finished-symbolic")
            self.welcome.set_title("No service has failed")
            self.welcome.set_description("Pick a service to see what it does.")
        self.welcome_button.set_visible(bool(failed))

    def show_lists(self):
        if not self.items:
            self.nothing.set_title("No services")
            self.nothing.set_description("")
        elif not self.visible.get_n_items():
            if self.filters.get_active_name() == "failed" and not self.search.get_text().strip():
                self.nothing.set_title("Nothing failed")
                self.nothing.set_description("")
            else:
                self.nothing.set_title("No service found")
                everywhere = self.filters.get_active_name() == "all"
                self.nothing.set_description("Try another word." if everywhere else "Try another word, or look in All.")
        self.lists.set_visible_child_name("list" if self.visible.get_n_items() else "nothing")

    def on_filter(self, *_):
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        if self.items:
            self.show_lists()
            self.reselect()

    def reselect(self, scroll=False):
        """Keeps the row of the open service marked when the list around it changes."""
        for position in range(self.visible.get_n_items() if self.current else 0):
            if self.visible.get_item(position).service["name"] == self.current:
                if self.selection.get_selected() != position:
                    self.selection.set_selected(position)
                if scroll and self.list.get_height():
                    self.list.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
                elif scroll:  # the list has just appeared: scrolling before it has a size leaves it nearly empty
                    GLib.timeout_add(50, lambda: self.reselect(scroll=True))
                return

    def on_selected(self, selection, _property):
        item = selection.get_selected_item()
        if item and item.service["name"] != self.current:
            self.open(item)

    def on_search_enter(self, _entry):
        if self.visible.get_n_items():
            self.open(self.visible.get_item(0))
            self.reselect(scroll=True)

    # The open service

    def open(self, item):
        self.current = item.service["name"]
        self.detail.open(self.managers[self.user], item.service)
        self.show_page("detail")
        self.split.get_content().set_title(item.title)
        self.split.set_show_content(True)

    def jump(self, name):
        """Opens a service by name, also when the search or the filter hides it."""
        item = self.items[name]
        if not self.fits(item):
            self.search.set_text("")
            self.filters.set_active_name("all")
            self.on_filter()
        self.open(item)
        self.reselect(scroll=True)

    def find(self, text):
        """Opens the service somebody typed after krisppy-services; if there is none, searches for it."""
        name = text if text.endswith(".service") else text + ".service"
        for item in self.items.values():
            if name == item.service["name"] or name in item.service["aliases"].split():
                return self.jump(item.service["name"])
        self.filters.set_active_name("all")
        self.search.set_text(wording.short(text))

    def ask(self, name, user):
        """From the command line."""
        self.wanted = name
        if user != self.user:
            self.scope.set_active_name("user" if user else "system")
        elif self.items:
            self.refresh()

    def on_back(self, split, _property):
        """On a narrow window, back at the list: no row stays marked, so every row can be opened again."""
        if split.get_collapsed() and not split.get_show_content() and self.current:
            self.current = ""
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
            self.detail.close()

    def on_show_failed(self, _button):
        self.search.set_text("")
        self.filters.set_active_name("failed")
        self.on_filter()
        self.on_search_enter(None)

    def on_tick(self):
        if self.current and not self.is_suspended():
            self.detail.refresh()
        return GLib.SOURCE_CONTINUE

    def on_slow_tick(self):
        """systemd tells about changes by itself. This is for the few it does not tell about."""
        if self.items and not self.is_suspended():
            self.refresh()
        return GLib.SOURCE_CONTINUE

    # Everything else

    def toast(self, text, button=None, run=None):
        toast = Adw.Toast(title=text, use_markup=False, timeout=10 if button else 3)
        if button:
            toast.set_button_label(button)
            toast.connect("button-clicked", lambda _: run())
        self.toasts.add_toast(toast)

    def copy(self, text):
        self.get_clipboard().set(text)
        self.toast(f"Copied: {text}")

    def copy_name(self):
        if self.current:
            self.copy(self.current)

    def copy_command(self, verb):
        if self.current:
            self.copy(wording.systemctl(verb, self.current, self.user))

    def show_shortcuts(self):
        dialog = Adw.ShortcutsDialog()
        for title, rows in SHORTCUTS:
            section = Adw.ShortcutsSection(title=title)
            for text, keys in rows:
                section.add(Adw.ShortcutsItem(title=text, accelerator=keys))
            dialog.add(section)
        dialog.present(self)

    def show_about(self):
        Adw.AboutDialog(application_name="Services", application_icon=APP_ID, version=version(), developer_name="Itzkrisppy",
                        comments="Shows what systemd runs on this computer, and why something does not run. "
                                 "Starts and stops services, and edits their files.",
                        copyright="© 2026 Itzkrisppy", license_type=Gtk.License.CUSTOM, license=GLib.markup_escape_text(included("LICENSE")),
                        website="https://github.com/Itzkrisppy/Ubuntu-services",
                        issue_url="https://github.com/Itzkrisppy/Ubuntu-services/issues").present(self)

    def restore(self):
        try:
            with open(STATE) as file:
                saved = json.load(file)
            width, height, largest = int(saved["width"]), int(saved["height"]), bool(saved["maximized"])
        except (OSError, ValueError, KeyError, TypeError):
            width, height, largest = 1120, 760, False
        self.set_default_size(width, height)
        if largest:
            self.maximize()

    def on_close(self, *_):
        for timer in self.timers:
            GLib.source_remove(timer)
        self.timers = []
        self.detail.close()
        width, height = self.get_default_size()
        try:
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            with open(STATE, "w") as file:
                json.dump({"width": width, "height": height, "maximized": self.is_maximized()}, file)
        except OSError:
            pass
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.set_option_context_parameter_string("[SERVICE]")
        self.set_option_context_summary("Shows what systemd runs on this computer, and why something does not run.")
        self.add_main_option("user", ord("u"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Your own services, not the computer's", None)
        self.add_main_option("version", ord("v"), GLib.OptionFlags.NONE, GLib.OptionArg.NONE, "Show the version", None)

    def do_handle_local_options(self, options):
        if options.contains("version"):
            print(version())
            return 0
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        for folder in ("icons", "../data"):  # data has the app's own icon when it runs without being installed
            Gtk.IconTheme.get_for_display(display).add_search_path(os.path.join(HERE, folder))
        style = Gtk.CssProvider()
        style.load_from_path(os.path.join(HERE, "style.css"))
        Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_command_line(self, line):
        window = self.get_active_window()
        names = line.get_arguments()[1:]
        user = line.get_options_dict().contains("user")
        if not window:
            window = Window(self)
            window.wanted = names[0] if names else ""
            if user:
                window.scope.set_active_name("user")
            else:
                window.load(False)
        elif names or user:
            window.ask(names[0] if names else "", user)
        window.present()
        return 0


if __name__ == "__main__":
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Services")
    try:
        sys.exit(App().run(sys.argv))
    except KeyboardInterrupt:  # Ctrl+C in the terminal
        sys.exit(130)
