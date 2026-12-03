"""Dialog controls that mirror a row of the main window while the dialog is open.

The row keeps the value; the dialog's control edits it in both directions, and
every subscription belongs to the dialog's SignalConnections.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk


def copy_choices(combo):
    """The choices of a combo row, as a model the dialog's dropdown can own."""
    model = combo.get_model()
    return Gtk.StringList.new(
        [model.get_string(index) for index in range(model.get_n_items())]
    )


def mirror_selected(source, dropdown, connections):
    def to_source(widget, _pspec):
        selected = widget.get_selected()
        if source.get_selected() != selected:
            source.set_selected(selected)

    def from_source(widget, _pspec):
        selected = widget.get_selected()
        if dropdown.get_selected() != selected:
            dropdown.set_selected(selected)

    connections.connect(dropdown, "notify::selected", to_source)
    connections.connect(source, "notify::selected", from_source)


def mirror_active(source, toggle, connections):
    def to_source(widget, _pspec):
        active = widget.get_active()
        if source.get_active() != active:
            source.set_active(active)

    def from_source(widget, _pspec):
        active = widget.get_active()
        if toggle.get_active() != active:
            toggle.set_active(active)

    connections.connect(toggle, "notify::active", to_source)
    connections.connect(source, "notify::active", from_source)


def mirror_text(source, entry, connections):
    def to_source(widget):
        text = widget.get_text()
        if source.get_text() != text:
            source.set_text(text)

    def from_source(widget):
        text = widget.get_text()
        if entry.get_text() != text:
            entry.set_text(text)

    connections.connect(entry, "changed", to_source)
    connections.connect(source, "changed", from_source)
