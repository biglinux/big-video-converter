"""Pure helpers for per-file queue configuration.

The GTK layer stores JSON-compatible metadata.  Before a job starts, the app
freezes an effective snapshot so later UI changes cannot mutate active work.
"""

from __future__ import annotations

import gettext
import math
from copy import deepcopy
from typing import Any

_ = gettext.gettext

RESOLUTION_MODES = (
    "global",
    "preset",
    "original",
    "3840x2160",
    "2560x1440",
    "1920x1080",
    "1280x720",
    "854x480",
    "2160x3840",
    "1440x2560",
    "1080x1920",
    "720x1280",
    "480x854",
    "custom",
)

DEFAULT_METADATA = {
    "trim_segments": [],
    "crop_left": 0,
    "crop_right": 0,
    "crop_top": 0,
    "crop_bottom": 0,
    "brightness": 0.0,
    "contrast": 0.0,
    "saturation": 1.0,
    "hue": 0.0,
    "rotation": 0,
    "flip_h": False,
    "flip_v": False,
    # Effects: noise reduction and sharpening levels (engine/video_settings),
    # two-pass stabilization, and a color LUT (.cube/.3dl) or mpv shader
    # (.hook/.glsl) the user chose.
    "denoise": "off",
    "sharpen": "off",
    "stabilize": False,
    "effect_file": "",
    # How to read the source's colors when its file does not say (see the
    # script's source_hdr): "auto" trusts the file.
    "source_hdr": "auto",
    # Edits only a player's job makes (engine/player_job.py): mpv's gamma step
    # over 100, a color temperature in Kelvin, named effects with their
    # levels, ten equalizer gains in dB, the sound's delay in seconds and the
    # pauses to find and remove.
    "gamma": 0.0,
    "temperature": None,
    "effects": [],
    "equalizer": None,
    "audio_delay": 0.0,
    "remove_pauses": None,
    # What the marked segments are: "join" and "split" keep them, "remove"
    # keeps the rest of the video, which needs its probed length.
    "output_mode": "join",
    "duration": None,
    "preset_id": None,
    "preset_snapshot": None,
    "resolution_mode": "global",
    "custom_width": None,
    "custom_height": None,
    # "global" follows the sidebar; "none", a target id or "custom" (size_mb).
    "size_mode": "global",
    "size_mb": None,
}

OUTPUT_MODES = ("join", "split", "remove")
EFFECT_LEVELS = ("off", "light", "medium", "strong")
SOURCE_HDR_MODES = ("auto", "pq", "hlg", "sdr")

SIZE_MODES = (
    "global",
    "none",
    "custom",
    "whatsapp",
    "discord",
    "email",
    "100mb",
    "telegram",
    "telegram-premium",
    "fat32",
)


def _is_length(value) -> bool:
    """A probed length in seconds: a finite number above zero."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def normalize_metadata(value: dict[str, Any] | None) -> dict[str, Any]:
    result = deepcopy(DEFAULT_METADATA)
    if isinstance(value, dict):
        result.update(deepcopy(value))
    if result.get("resolution_mode") not in RESOLUTION_MODES:
        result["resolution_mode"] = "global"
    if result.get("size_mode") not in SIZE_MODES:
        result["size_mode"] = "global"
    if result.get("output_mode") not in OUTPUT_MODES:
        result["output_mode"] = "join"
    if not _is_length(result.get("duration")):
        result["duration"] = None
    for key in ("denoise", "sharpen"):
        if result.get(key) not in EFFECT_LEVELS:
            result[key] = "off"
    result["stabilize"] = result.get("stabilize") is True
    if result.get("source_hdr") not in SOURCE_HDR_MODES:
        result["source_hdr"] = "auto"
    effect_file = result.get("effect_file")
    if (
        not isinstance(effect_file, str)
        or len(effect_file) > 4096
        or "\0" in effect_file
    ):
        result["effect_file"] = ""
    size_mb = result.get("size_mb")
    if (
        isinstance(size_mb, bool)
        or not isinstance(size_mb, (int, float))
        or not math.isfinite(size_mb)
        or not 1 <= size_mb <= 1_000_000
    ):
        result["size_mb"] = None
        if result["size_mode"] == "custom":
            result["size_mode"] = "global"
    for key in ("custom_width", "custom_height"):
        raw = result.get(key)
        if raw in (None, "") or isinstance(raw, bool):
            result[key] = None
            continue
        try:
            number = int(raw)
        except (TypeError, ValueError):
            result[key] = None
            continue
        if not 16 <= number <= 16384:
            result[key] = None
            continue
        result[key] = number if number % 2 == 0 else number - 1
    return result


MAX_SEGMENTS = 10_000


def parse_segments_arg(text: str) -> list[dict[str, float]]:
    """Parse ``START-END[,START-END...]`` (seconds) given on the command line.

    Used by players that hand a file over with its cuts already marked.
    Raises ``ValueError`` on anything that is not a list of finite, ordered,
    non-negative ranges, so a bad hand-off never silently converts the whole
    file.
    """
    segments = []
    for part in text.split(","):
        start_text, sep, end_text = part.strip().partition("-")
        if not sep:
            raise ValueError(f"segment {part.strip()!r} is not START-END")
        start, end = float(start_text), float(end_text)
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError(f"segment {part.strip()!r} needs 0 <= start < end")
        if segments and start < segments[-1]["end"]:
            raise ValueError(
                _(
                    "The segment {0} starts before the previous one ends; "
                    "list the segments in order without overlaps."
                ).format(part.strip())
            )
        segments.append({"start": start, "end": end})
    if len(segments) > MAX_SEGMENTS:
        raise ValueError(f"more than {MAX_SEGMENTS} segments")
    return segments


def joined_cuts(segments) -> list[dict[str, float]]:
    """The cuts a join shows: in timeline order, overlapping or touching ones
    merged, so no part of the source plays twice."""
    joined: list[dict[str, float]] = []
    for segment in sorted(segments, key=lambda s: s["start"]):
        if joined and segment["start"] <= joined[-1]["end"]:
            joined[-1]["end"] = max(joined[-1]["end"], segment["end"])
        else:
            joined.append({"start": segment["start"], "end": segment["end"]})
    return joined


# A part left between two removed segments shorter than this is a slip of
# the mark, not something to keep: about one frame at 25 fps.
MIN_KEPT_PART = 0.04


def parts_left(removed, duration: float) -> list[dict[str, float]]:
    """What stays of a video of ``duration`` seconds without ``removed``."""
    kept: list[dict[str, float]] = []
    cursor = 0.0
    for segment in joined_cuts(removed):
        start = min(max(segment["start"], 0.0), duration)
        if start - cursor >= MIN_KEPT_PART:
            kept.append({"start": cursor, "end": start})
        cursor = max(cursor, min(segment["end"], duration))
    if duration - cursor >= MIN_KEPT_PART:
        kept.append({"start": cursor, "end": duration})
    return kept


def segments_to_convert(metadata: dict[str, Any]) -> tuple[list, str]:
    """The cuts a conversion makes and how it saves them ("join" or "split").

    Removing segments converts what is left, joined. Raises ``ValueError``
    when nothing would be left or the video's length is unknown, rather than
    convert the whole file as if nothing had been removed.
    """
    segments = [dict(s) for s in metadata.get("trim_segments") or []]
    mode = metadata.get("output_mode", "join")
    if mode != "remove":
        return segments, "split" if mode == "split" else "join"
    if not segments:
        return [], "join"
    duration = metadata.get("duration")
    if not _is_length(duration):
        raise ValueError(
            _(
                "The length of the video is unknown, so the segments cannot be "
                "removed. Open the video in the editor and try again."
            )
        )
    kept = parts_left(segments, float(duration))
    if not kept:
        raise ValueError(
            _("The segments to remove cover the whole video: nothing would be left.")
        )
    if len(kept) == 1 and kept[0]["start"] == 0 and kept[0]["end"] == duration:
        return [], "join"
    return kept, "join"


def without_pauses(segments, duration, pauses) -> list[dict[str, float]]:
    """The cuts to convert once ``pauses`` ({start, stop}) are taken out of
    ``segments``, joined; no segments keep the whole ``duration``.

    A piece shorter than MIN_KEPT_PART is a sliver between a cut's edge and a
    pause, not speech. Raises ``ValueError`` when only pauses are left.
    """
    if not pauses:
        return [dict(s) for s in segments]
    if not segments and not _is_length(duration):
        raise ValueError(
            _("The length of the video is unknown, so its pauses cannot be removed.")
        )
    left = []
    for part in segments or [{"start": 0.0, "end": duration}]:
        cursor = part["start"]
        for pause in pauses:
            if pause["stop"] <= cursor or pause["start"] >= part["end"]:
                continue
            if pause["start"] - cursor >= MIN_KEPT_PART:
                left.append({"start": cursor, "end": pause["start"]})
            cursor = max(cursor, pause["stop"])
        if part["end"] - cursor >= MIN_KEPT_PART:
            left.append({"start": cursor, "end": part["end"]})
    if not left:
        raise ValueError(_("The parts to keep are all pauses: nothing would be left."))
    return left


def effective_resolution(metadata: dict[str, Any], global_value: str = "") -> str:
    metadata = normalize_metadata(metadata)
    mode = metadata["resolution_mode"]
    if mode == "global":
        return global_value
    if mode == "preset":
        preset = metadata.get("preset_snapshot") or {}
        return str(preset.get("settings", {}).get("video-resolution", global_value))
    if mode == "original":
        return ""
    if mode == "custom":
        width = metadata.get("custom_width")
        height = metadata.get("custom_height")
        if (
            not width
            or not height
            or not 16 <= width <= 16384
            or not 16 <= height <= 16384
        ):
            raise ValueError("Custom resolution must be between 16 and 16384")
        return f"{width}x{height}"
    return mode


def has_picture_edits(metadata: dict[str, Any]) -> bool:
    """Cropped, adjusted or turned: a video that must be re-encoded."""
    return any(
        (
            metadata.get("crop_left"),
            metadata.get("crop_right"),
            metadata.get("crop_top"),
            metadata.get("crop_bottom"),
            abs(float(metadata.get("brightness", 0.0))) > 0.0001,
            abs(float(metadata.get("contrast", 0.0))) > 0.0001,
            abs(float(metadata.get("saturation", 1.0)) - 1.0) > 0.0001,
            abs(float(metadata.get("hue", 0.0))) > 0.0001,
            abs(float(metadata.get("gamma", 0.0))) > 0.0001,
            metadata.get("temperature") is not None,
            metadata.get("effects"),
            int(metadata.get("rotation", 0)) % 360,
            metadata.get("flip_h"),
            metadata.get("flip_v"),
            metadata.get("denoise", "off") != "off",
            metadata.get("sharpen", "off") != "off",
            metadata.get("stabilize"),
            metadata.get("effect_file"),
            metadata.get("source_hdr", "auto") != "auto",
        )
    )


def freeze(settings: dict[str, Any], metadata: dict[str, Any] | None) -> dict[str, Any]:
    metadata = normalize_metadata(metadata)
    effective = deepcopy(settings)
    preset = metadata.get("preset_snapshot")
    if isinstance(preset, dict):
        effective.update(deepcopy(preset.get("settings", {})))
    effective["video-resolution"] = effective_resolution(
        metadata, str(settings.get("video-resolution") or "")
    )
    if metadata["size_mode"] != "global":
        effective["size-target"] = (
            "" if metadata["size_mode"] == "none" else metadata["size_mode"]
        )
        if metadata["size_mode"] == "custom":
            effective["size-target-mb"] = float(metadata["size_mb"])
    edited = has_picture_edits(metadata) or (
        metadata["resolution_mode"] != "global"
        and bool(effective.get("video-resolution"))
    )
    if edited:
        effective["force-copy-video"] = False
        if effective.get("video-codec") == "copy":
            effective["video-codec"] = "h264"
    return {"settings": effective, "metadata": metadata}


def snapshot_preset(preset) -> dict[str, Any]:
    """Create a validated, self-contained snapshot of a preset object."""

    from engine.presets import (
        _MAX_TEXT,
        parse_preset_text,
        preset_settings,
        validate_preset,
    )

    with open(preset.path, encoding="utf-8") as handle:
        source = handle.read(_MAX_TEXT + 1)
    validated = validate_preset(
        parse_preset_text(source),
        preset_id=preset.id,
        path=preset.path,
        bundled=bool(preset.bundled),
    )
    return {
        "id": validated.id,
        "name": validated.display_name,
        "source": source,
        "settings": deepcopy(preset_settings(validated)),
    }
