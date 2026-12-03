"""
Dialog for extra / advanced settings.
FFmpeg custom flags, preview rendering, profile export/import and reset.
"""

import gettext
import logging

import gi

from ui.illustrated_card import card_box, illustrated_card, illustrated_row
from ui.mirrored_controls import copy_choices, mirror_selected, mirror_text
from ui.signal_connections import SignalConnections

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

logger = logging.getLogger(__name__)

_ = gettext.gettext


def show_extra_dialog(parent_window, app) -> None:
    dialog = Adw.Dialog()
    connections = SignalConnections(dialog)
    dialog.set_title(_("Extra"))
    dialog.set_content_width(700)
    dialog.set_content_height(500)
    dialog.set_presentation_mode(Adw.DialogPresentationMode.FLOATING)

    toolbar = Adw.ToolbarView()
    toolbar.add_top_bar(Adw.HeaderBar())

    scroll = Gtk.ScrolledWindow()
    scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

    content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    content.set_margin_start(24)
    content.set_margin_end(24)
    content.set_margin_top(12)
    content.set_margin_bottom(24)

    intro = Gtk.Label()
    intro.set_text(
        _(
            "Additional options for advanced users. "
            "The defaults work well for most cases."
        )
    )
    intro.set_wrap(True)
    intro.set_xalign(0)
    intro.set_margin_bottom(20)
    intro.add_css_class("dim-label")
    content.append(intro)

    # FFmpeg Custom Flags
    ffmpeg_entry = Gtk.Entry()
    ffmpeg_entry.set_hexpand(True)
    ffmpeg_entry.set_text(app.settings_page.options_entry.get_text())
    ffmpeg_entry.set_placeholder_text(_("e.g.: -ss 60 -t 30"))

    mirror_text(app.settings_page.options_entry, ffmpeg_entry, connections)

    ffmpeg_title = _("Additional FFmpeg Options")
    ffmpeg_entry.update_property([Gtk.AccessibleProperty.LABEL], [ffmpeg_title])
    ffmpeg_card = card_box()
    ffmpeg_card.append(
        illustrated_row(
            "ffmpeg_flags.svg",
            ffmpeg_title,
            _(
                "Custom flags passed directly to FFmpeg. "
                "Example: '-ss 60 -t 30' to convert only 30 seconds starting at 1 minute."
            ),
            None,
            margin_bottom=8,
        )
    )

    ffmpeg_entry.set_margin_start(16)
    ffmpeg_entry.set_margin_end(16)
    ffmpeg_entry.set_margin_bottom(16)
    ffmpeg_card.append(ffmpeg_entry)

    content.append(ffmpeg_card)

    # Video Preview Rendering
    render_dd = Gtk.DropDown(model=copy_choices(app.settings_page.render_mode_combo))
    render_dd.set_selected(app.settings_page.render_mode_combo.get_selected())
    mirror_selected(app.settings_page.render_mode_combo, render_dd, connections)
    content.append(
        illustrated_card(
            "render_mode.svg",
            _("Video Preview Rendering"),
            _(
                "How the video editor preview is rendered. "
                "'Automatic' works best for most systems. "
                "Try 'Software' if you see display issues. Requires restart."
            ),
            render_dd,
        )
    )

    # Export / Import Profile
    profile_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

    export_btn = Gtk.Button(label=_("Export Profile"))
    export_btn.add_css_class("suggested-action")
    export_btn.add_css_class("pill")
    export_btn.set_valign(Gtk.Align.CENTER)

    import_btn = Gtk.Button(label=_("Import Profile"))
    import_btn.add_css_class("pill")
    import_btn.set_valign(Gtk.Align.CENTER)

    profile_box.append(export_btn)
    profile_box.append(import_btn)

    def _on_export(_btn):
        _export_profile(dialog, parent_window, app)

    def _on_import(_btn):
        _import_profile(dialog, parent_window, app)

    connections.connect(export_btn, "clicked", _on_export)
    connections.connect(import_btn, "clicked", _on_import)

    content.append(
        illustrated_card(
            "preset_speed.svg",
            _("Export / Import Profile"),
            _(
                "Save your current conversion settings to a file "
                "or load settings from a previously exported profile."
            ),
            profile_box,
        )
    )

    reset_btn = Gtk.Button(label=_("Reset All Settings"))
    reset_btn.add_css_class("destructive-action")
    reset_btn.add_css_class("pill")
    reset_btn.set_valign(Gtk.Align.CENTER)

    def _on_reset(_btn):
        app.settings_page._on_reset_button_clicked(_btn)

    reset_btn.connect("clicked", _on_reset)

    content.append(
        illustrated_card(
            "reset_settings.svg",
            _("Reset All Settings"),
            _("Restore all options to their default values. This cannot be undone."),
            reset_btn,
        )
    )

    scroll.set_child(content)
    toolbar.set_content(scroll)
    dialog.set_child(toolbar)
    dialog.present(parent_window)


def _export_profile(dialog, parent_window, app) -> None:
    file_dialog = Gtk.FileDialog()
    file_dialog.set_title(_("Export Profile"))

    json_filter = Gtk.FileFilter()
    json_filter.set_name(_("Profile files (*.json)"))
    json_filter.add_pattern("*.json")
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(json_filter)
    file_dialog.set_filters(filters)
    file_dialog.set_initial_name("big-video-converter-profile.json")

    def _on_save_response(dlg, result):
        try:
            gfile = dlg.save_finish(result)
        except GLib.Error:
            return
        if not gfile:
            return
        # The name the dialog confirmed, as typed: adding ".json" here would
        # replace a different file without asking.
        filepath = gfile.get_path()
        if not filepath:
            return
        ok = app.settings_store.export_profile(filepath)
        msg = Gtk.AlertDialog()
        if ok:
            msg.set_message(_("Profile Exported"))
            msg.set_detail(_("Settings saved to:\n{}").format(filepath))
        else:
            msg.set_message(_("Export Failed"))
            msg.set_detail(_("Could not save the profile file."))
        msg.show(parent_window)

    file_dialog.save(parent_window, None, _on_save_response)


def _import_profile(dialog, parent_window, app) -> None:
    file_dialog = Gtk.FileDialog()
    file_dialog.set_title(_("Import Profile"))

    json_filter = Gtk.FileFilter()
    json_filter.set_name(_("Profile files (*.json)"))
    json_filter.add_pattern("*.json")
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(json_filter)
    file_dialog.set_filters(filters)

    def _on_open_response(dlg, result):
        try:
            gfile = dlg.open_finish(result)
        except GLib.Error:
            return
        if not gfile:
            return
        filepath = gfile.get_path()
        if not filepath:
            return
        updates = app.settings_store.read_profile(filepath)
        if updates is None:
            _finish(filepath, False)
            return
        from engine.ffmpeg_options import file_access_settings

        from ui.presets_dialog import confirm_file_access

        # Someone else's profile may carry options that reach the user's files.
        settings = file_access_settings(updates.get("additional-options", ""))
        if settings:
            confirm_file_access(
                parent_window,
                _("This profile can read or write files"),
                settings,
                lambda: _finish(filepath, app.settings_store.apply_profile(updates)),
            )
        else:
            _finish(filepath, app.settings_store.apply_profile(updates))

    def _finish(filepath, ok):
        msg = Gtk.AlertDialog()
        if ok:
            msg.set_message(_("Profile Imported"))
            msg.set_detail(_("Settings loaded from:\n{}").format(filepath))
            # Reload UI to reflect imported settings
            if hasattr(app, "settings_page"):
                app.settings_page._load_settings()
            if hasattr(app, "_load_left_pane_settings"):
                app._load_left_pane_settings()
            force_copy = app.settings_store.load_setting("force-copy-video", False)
            if hasattr(app, "settings_page"):
                app.settings_page.update_for_force_copy_state(force_copy)
            if hasattr(app, "_update_encoding_options_state"):
                app._update_encoding_options_state(force_copy)
        else:
            msg.set_message(_("Import Failed"))
            msg.set_detail(
                _(
                    "Could not load the profile. Make sure it is a valid "
                    "Big Video Converter profile file."
                )
            )
        msg.show(parent_window)

    file_dialog.open(parent_window, None, _on_open_response)
