"""Text in the window: labels, and sheets of text with colors."""
from gi.repository import Adw, Gtk, Pango

COLORS = {  # light, dark
    "error": ("#b3141c", "#ff8a80"), "warning": ("#8a5200", "#f8c555"), "dim": ("#6b6b70", "#9a9aa0"),
    "section": ("#7a2f9e", "#d9a2f5"), "key": ("#0b5a9d", "#85bdf0"),
}


def label(text="", *classes, **options):
    return Gtk.Label(label=text, xalign=0, css_classes=list(classes), **options)


class Paper(Gtk.TextView):
    """Text to read and copy, with colors that follow light and dark style."""

    def __init__(self, editable=False):
        super().__init__(editable=editable, cursor_visible=editable, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR,
                         top_margin=12, bottom_margin=16, left_margin=24, right_margin=24)
        self.add_css_class("sheet")
        self.text = self.get_buffer()
        self.tags = {name: self.text.create_tag(name) for name in COLORS}
        self.tags["bold"] = self.text.create_tag("bold", weight=Pango.Weight.BOLD)
        style = Adw.StyleManager.get_default()
        handler = style.connect("notify::dark", lambda *_: self.paint(style.get_dark()))
        self.connect("destroy", lambda *_: style.disconnect(handler))
        self.paint(style.get_dark())

    def paint(self, dark):
        for name, colors in COLORS.items():
            self.tags[name].set_property("foreground", colors[dark])

    def add(self, text, *tags):
        self.text.insert_with_tags(self.text.get_end_iter(), text, *[self.tags[tag] for tag in tags])

    def paint_spans(self, spans):
        """Colors text that is already there, from [(start, end, color)]."""
        text = self.text
        text.remove_all_tags(*text.get_bounds())
        for start, end, tag in spans:
            text.apply_tag(self.tags[tag], text.get_iter_at_offset(start), text.get_iter_at_offset(end))
