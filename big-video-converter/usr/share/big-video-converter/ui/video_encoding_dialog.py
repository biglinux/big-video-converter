"""
Educational dialog for video encoding settings.
Shows codec, quality, GPU, speed, resolution and output format
with SVG illustrations and explanations.
"""

import gettext
import os
import sys

import gi

from ui.illustrated_card import illustrated_card
from ui.mirrored_controls import copy_choices, mirror_active, mirror_selected
from ui.signal_connections import SignalConnections

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent not in sys.path:
    sys.path.insert(0, _parent)

import constants

_ = gettext.gettext


def show_video_encoding_dialog(parent_window, app) -> None:
    dialog = Adw.Dialog()
    connections = SignalConnections(dialog)
    dialog.set_title(_("Video Encoding"))
    dialog.set_content_width(800)
    dialog.set_content_height(750)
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
            "Configure how your video will be encoded. "
            "The defaults work well for most cases."
        )
    )
    intro.set_wrap(True)
    intro.set_xalign(0)
    intro.set_margin_bottom(20)
    intro.add_css_class("dim-label")
    content.append(intro)

    # Output Format
    fmt_dd = Gtk.DropDown(model=copy_choices(app.output_format_combo))
    fmt_dd.set_selected(app.output_format_combo.get_selected())
    mirror_selected(app.output_format_combo, fmt_dd, connections)
    content.append(
        illustrated_card(
            "output_format.svg",
            _("Output Format"),
            _(
                "The container that holds audio and video. "
                "MP4 is the most compatible. MKV supports all codecs."
            ),
            fmt_dd,
        )
    )

    # Video Codec
    codec_dd = Gtk.DropDown(model=copy_choices(app.video_codec_combo))
    codec_dd.set_selected(app.video_codec_combo.get_selected())
    mirror_selected(app.video_codec_combo, codec_dd, connections)
    content.append(
        illustrated_card(
            "codec_h264.svg",
            _("Video Codec"),
            _(
                "Choose the compression format. H.264 is the most compatible. "
                "H.265 and AV1 produce smaller files but need more processing power."
            ),
            codec_dd,
        )
    )

    # H.265 for 4K
    uhd_toggle = Gtk.Switch()
    uhd_toggle.set_active(app.settings_page.uhd_h265_check.get_active())
    mirror_active(app.settings_page.uhd_h265_check, uhd_toggle, connections)
    content.append(
        illustrated_card(
            "codec_h264.svg",
            _("Switch 4K H.264 Output to H.265 Automatically"),
            _(
                "Televisions do not play 4K video in H.264. When enabled, H.264 "
                "videos wider than 1920 px are converted to H.265 instead."
            ),
            uhd_toggle,
        )
    )

    # Image Quality
    quality_dd = Gtk.DropDown(model=copy_choices(app.video_quality_combo))
    quality_dd.set_selected(app.video_quality_combo.get_selected())
    mirror_selected(app.video_quality_combo, quality_dd, connections)
    content.append(
        illustrated_card(
            "image_quality.svg",
            _("Image Quality"),
            _(
                "Higher quality keeps more detail but creates larger files. "
                "'Good' is a balanced choice for most videos."
            ),
            quality_dd,
        )
    )

    # Output Resolution
    res_dd = Gtk.DropDown(model=copy_choices(app.settings_page.video_resolution_combo))
    res_dd.set_selected(app.settings_page.video_resolution_combo.get_selected())
    mirror_selected(app.settings_page.video_resolution_combo, res_dd, connections)
    content.append(
        illustrated_card(
            "resolution.svg",
            _("Output Resolution"),
            _(
                "Increasing beyond the original resolution does not improve quality. "
                "Reducing the resolution creates smaller files."
            ),
            res_dd,
        )
    )

    # Custom resolution entry
    custom_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    custom_box.set_margin_start(16)
    custom_box.set_margin_end(16)
    custom_box.set_margin_bottom(12)

    custom_lbl = Gtk.Label(label=_("Custom resolution"))
    custom_lbl.set_xalign(0)
    custom_lbl.set_size_request(120, -1)
    custom_box.append(custom_lbl)

    custom_entry = Gtk.Entry()
    custom_entry.set_placeholder_text("1280x720")
    custom_entry.set_hexpand(True)
    custom_entry.set_text(app.settings_page.custom_resolution_row.get_text())
    custom_box.append(custom_entry)

    is_custom_res = res_dd.get_selected() == len(constants.VIDEO_RESOLUTION_OPTIONS) - 1
    custom_box.set_visible(is_custom_res)
    content.append(custom_box)

    def _on_custom_entry(entry):
        text = entry.get_text()
        if app.settings_page.custom_resolution_row.get_text() != text:
            app.settings_page.custom_resolution_row.set_text(text)

    custom_entry.connect("changed", lambda e: _on_custom_entry(e))

    def _on_res_changed(dd, _p):
        custom_box.set_visible(
            dd.get_selected() == len(constants.VIDEO_RESOLUTION_OPTIONS) - 1
        )

    res_dd.connect("notify::selected", _on_res_changed)

    # Frame Rate
    fps_dd = Gtk.DropDown(model=copy_choices(app.settings_page.video_fps_combo))
    fps_dd.set_selected(app.settings_page.video_fps_combo.get_selected())
    mirror_selected(app.settings_page.video_fps_combo, fps_dd, connections)
    content.append(
        illustrated_card(
            "frame_rate.svg",
            _("Frame Rate"),
            _(
                "Fewer frames per second make a smaller file. More frames are "
                "blended from their neighbors: smoother, with a faint trail "
                "on fast movement."
            ),
            fps_dd,
        )
    )

    # Conversion Speed (Preset)
    preset_dd = Gtk.DropDown(model=copy_choices(app.settings_page.preset_combo))
    preset_dd.set_selected(app.settings_page.preset_combo.get_selected())
    mirror_selected(app.settings_page.preset_combo, preset_dd, connections)
    content.append(
        illustrated_card(
            "preset_speed.svg",
            _("Conversion Speed"),
            _(
                "Slower conversion produces smaller files. "
                "Faster presets create larger files but finish sooner."
            ),
            preset_dd,
        )
    )

    # GPU Acceleration
    gpu_dd = Gtk.DropDown(model=copy_choices(app.gpu_combo))
    gpu_dd.set_selected(app.gpu_combo.get_selected())
    mirror_selected(app.gpu_combo, gpu_dd, connections)
    content.append(
        illustrated_card(
            "gpu_accel.svg",
            _("GPU Acceleration"),
            _(
                "Use your graphics card to speed up encoding. "
                "'Auto' detects the best option. Disable if you experience issues."
            ),
            gpu_dd,
        )
    )

    # GPU Device (only when multiple GPUs)
    if len(app.detected_gpus) > 1:
        gpu_dev_dd = Gtk.DropDown(model=copy_choices(app.gpu_device_combo))
        gpu_dev_dd.set_selected(app.gpu_device_combo.get_selected())
        mirror_selected(app.gpu_device_combo, gpu_dev_dd, connections)
        content.append(
            illustrated_card(
                "gpu_accel.svg",
                _("GPU Device"),
                _(
                    "Select which graphics card to use for encoding "
                    "when multiple GPUs are available."
                ),
                gpu_dev_dd,
            )
        )

    # Software Decode
    sw_decode_toggle = Gtk.Switch()
    sw_decode_toggle.set_active(app.settings_page.gpu_partial_check.get_active())
    mirror_active(app.settings_page.gpu_partial_check, sw_decode_toggle, connections)
    content.append(
        illustrated_card(
            "sw_decode.svg",
            _("Decode Using Software"),
            _(
                "Decode on CPU and only encode on GPU. "
                "Enable this if GPU decoding causes errors or artifacts."
            ),
            sw_decode_toggle,
        )
    )

    scroll.set_child(content)
    toolbar.set_content(scroll)
    dialog.set_child(toolbar)
    dialog.present(parent_window)
