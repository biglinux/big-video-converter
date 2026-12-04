"""Cards that explain one setting: an illustration, a title, a description and
the control that changes it."""

import os

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

_ILLUSTRATIONS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "icons",
    "illustrations",
)


def card_box() -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    box.add_css_class("card")
    box.set_margin_bottom(12)
    return box


def illustrated_row(
    svg: str,
    title: str,
    description: str,
    control: Gtk.Widget | None,
    margin_bottom: int = 16,
) -> Gtk.Box:
    """The card's top row; ``margin_bottom`` shrinks when more follows below.

    Without ``control`` the caller places the control below the row and names
    it with ``title`` itself.
    """
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
    row.set_margin_top(16)
    row.set_margin_bottom(margin_bottom)
    row.set_margin_start(16)
    row.set_margin_end(16)

    # Decorative: the title and description say what it shows. Given at
    # construction, since set_accessible_role() would change every Gtk.Picture.
    picture = Gtk.Picture(accessible_role=Gtk.AccessibleRole.PRESENTATION)
    picture.set_filename(os.path.join(_ILLUSTRATIONS_DIR, svg))
    picture.set_size_request(92, 92 * 80 // 120)
    picture.set_can_shrink(True)
    picture.set_content_fit(Gtk.ContentFit.CONTAIN)
    picture.set_valign(Gtk.Align.CENTER)
    row.append(picture)

    text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    text_box.set_hexpand(True)
    text_box.set_valign(Gtk.Align.CENTER)

    title_label = Gtk.Label(label=title)
    title_label.add_css_class("heading")
    title_label.set_halign(Gtk.Align.START)
    title_label.set_wrap(True)
    text_box.append(title_label)

    description_label = Gtk.Label(label=description)
    description_label.set_wrap(True)
    description_label.set_xalign(0)
    description_label.add_css_class("dim-label")
    text_box.append(description_label)

    row.append(text_box)

    if control is not None:
        # A relation, not a label: a dropdown already names itself by its
        # selected item through one, which outranks any label.
        control.set_valign(Gtk.Align.CENTER)
        control.update_relation(
            [Gtk.AccessibleRelation.LABELLED_BY],
            [Gtk.AccessibleList.new_from_list([title_label])],
        )
        if isinstance(control, Gtk.DropDown):
            # The title's relation hides the dropdown's own, which reads out
            # the selected item, so the item is its description.
            control.connect("notify::selected", _describe_choice)
            _describe_choice(control)
        row.append(control)
    return row


def _describe_choice(dropdown: Gtk.DropDown, _pspec=None) -> None:
    item = dropdown.get_selected_item()
    text = item.get_string() if isinstance(item, Gtk.StringObject) else ""
    dropdown.update_property([Gtk.AccessibleProperty.DESCRIPTION], [text])


def illustrated_card(
    svg: str, title: str, description: str, control: Gtk.Widget
) -> Gtk.Box:
    card = card_box()
    card.append(illustrated_row(svg, title, description, control))
    return card
