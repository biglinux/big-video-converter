# SPDX-FileCopyrightText: 2026 BigLinux contributors
# SPDX-License-Identifier: MIT
"""Windows whose surface is released after a popover or tooltip showed on them;
see big-gtk-kit's ``src/surface.rs``.

GDK's Wayland popup takes its parent surface with ``g_value_dup_object`` and
nothing ever drops that reference, so a window that showed one popover, menu or
tooltip kept its ``GdkWaylandToplevel`` after it closed (GTK 4.0 through
4.25.0, still so on ``main``). Limited to those releases, so a GTK that drops
the reference itself is not unreferenced twice.
"""

import ctypes

import gi

from big_gtk_kit import init_class

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, GObject, Gtk

_WATCHED = "_big_gtk_kit_surface_watched"
_GUARDED = "_big_gtk_kit_surface_guarded"
_gobject = ctypes.CDLL("libgobject-2.0.so.0")
_gobject.g_object_unref.argtypes = [ctypes.c_void_p]
_capsule = ctypes.pythonapi.PyCapsule_GetPointer
_capsule.argtypes = [ctypes.py_object, ctypes.c_char_p]
_capsule.restype = ctypes.c_void_p
_installed = False
# Each GTK 4 minor series and its last micro release that keeps the parent,
# as big-gtk-kit's ``FAULTY_GTK`` lists them. The kit requires GTK 4.22; every
# earlier series takes the same reference and keeps it.
_FAULTY_GTK = ((22, 5), (23, 4), (24, 2), (25, 0))
_FIRST_KIT_SERIES = 22


def _faulty_gtk():
    minor, micro = Gtk.get_minor_version(), Gtk.get_micro_version()
    if Gtk.get_major_version() != 4:
        return False
    return minor < _FIRST_KIT_SERIES or any(
        minor == series and micro <= last for series, last in _FAULTY_GTK
    )


def install():
    """Release the parent surface every Wayland popup keeps."""
    global _installed
    if _installed or not _faulty_gtk():
        return
    _installed = True
    init_class(Gtk.Widget.__gtype__)
    GObject.add_emission_hook(Gtk.Widget, "realize", _on_realize)


def _on_realize(widget):
    if isinstance(widget, Gtk.Native) and not getattr(widget, _WATCHED, False):
        setattr(widget, _WATCHED, True)
        # Each realize makes a new popup surface; the map after it has it.
        widget.connect("map", _watch)
    return True


def _watch(native):
    surface = native.get_surface()
    if surface is None or surface.__gtype__.name != "GdkWaylandPopup":
        return
    if getattr(surface, _GUARDED, False) or not isinstance(surface, Gdk.Popup):
        return
    parent = surface.get_parent()
    if parent is None:
        return
    setattr(surface, _GUARDED, True)

    def release():
        # The popup has finalized and unlinked itself; `parent` here keeps the
        # surface alive while the reference the popup lost is dropped.
        _gobject.g_object_unref(_capsule(parent.__gpointer__, None))
        return GLib.SOURCE_REMOVE

    def disposed(*_args):
        # Weak notifications come at dispose, before GDK unlinks the popup from
        # the parent, so the release waits for the main loop. PyGObject refuses
        # a weak notify that returns a value, and the source id is one.
        GLib.idle_add(release)

    surface.weak_ref(disposed)
