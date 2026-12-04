"""FFmpeg video filters built from one file's crop, color and transform edits."""

import logging
import os
import subprocess
from functools import lru_cache

from engine.ffmpeg_path import get_ffmpeg_executable

logger = logging.getLogger(__name__)

# mpv's video equalizer over 100, as the editor's preview sets it: brightness,
# contrast, gamma and hue from -1 to 1, saturation from 0 to 2.
VIDEO_ADJUSTMENT_DEFAULTS = {
    "brightness": 0.0,
    "contrast": 0.0,
    "saturation": 1.0,
    "hue": 0.0,
    "gamma": 0.0,
    "crop_left": 0,
    "crop_right": 0,
    "crop_top": 0,
    "crop_bottom": 0,
}

# Settings key mapping
SETTING_KEYS = {
    "brightness": "preview-brightness",
    "contrast": "preview-contrast",
    "saturation": "preview-saturation",
    "hue": "preview-hue",
    "gamma": "preview-gamma",
    "crop_left": "preview-crop-left",
    "crop_right": "preview-crop-right",
    "crop_top": "preview-crop-top",
    "crop_bottom": "preview-crop-bottom",
}

# Effect levels, chosen by eye and measured on 1080p (GTX 1660 Ti, Ryzen
# 5600H): each runs at 90 frames per second or more. hqdn3d removes grain and
# low-light noise (and 5-10% of the file on a clean film); CAS is AMD's
# contrast adaptive sharpening, which sharpens without the halos of unsharp.
DENOISE_FILTERS = {
    "light": "hqdn3d=2:1.5:3:2.25",
    "medium": "hqdn3d=4:3:6:4.5",
    "strong": "hqdn3d=8:6:12:9",
}
SHARPEN_FILTERS = {
    "light": "cas=strength=0.3:planes=1",
    "medium": "cas=strength=0.6:planes=1",
    "strong": "cas=strength=0.9:planes=1",
}
# The effects a player's job names (docs/player-job.md), each with the range
# of its level, or None for an effect without one.
PLAYER_EFFECT_LEVELS = {
    "monochrome": None,
    "vignette": None,
    "vintage": None,
    "cross_process": None,
    "color_negative": None,
    "mosaic": (4, 64),
    "blur": (1, 20),
    "motion_trail": (0.80, 0.99),
    "reduce_grain": (1, 8),
    "sharpness": (10, 100),
    "smooth_gradients": None,
}
LUT_SUFFIXES = (".cube", ".3dl")
SHADER_SUFFIXES = (".hook", ".glsl")


def player_effect_filter(effect_id: str, level: float | None) -> str:
    """The filter of a named effect at ``level``, as the player runs it."""
    match effect_id:
        case "monochrome" | "vignette":
            return effect_id
        case "vintage" | "cross_process" | "color_negative":
            return f"curves=preset={effect_id}"
        case "smooth_gradients":
            return "deband"
    if level is None:
        raise ValueError(f"effect {effect_id!r} needs a level")
    match effect_id:
        case "mosaic":
            # The player truncates the block size to whole pixels.
            return f"pixelize=width={int(level)}:height={int(level)}"
        case "blur":
            return f"gblur=sigma={level:g}"
        case "motion_trail":
            return f"lagfun=decay={level:g}"
        case "reduce_grain":
            return (
                f"hqdn3d=luma_spatial={level:g}:chroma_spatial={level * 0.75:g}"
                f":luma_tmp={level * 0.5:g}"
            )
        case "sharpness":
            return f"cas=strength={level / 100:g}"
    raise ValueError(f"unknown effect {effect_id!r}")


@lru_cache(maxsize=1)
def available_filters() -> frozenset[str]:
    """Filter names this FFmpeg build has: hqdn3d needs a GPL build, the
    stabilizer libvidstab, shaders libplacebo."""
    try:
        result = subprocess.run(
            [get_ffmpeg_executable(), "-hide_banner", "-filters"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (subprocess.SubprocessError, OSError) as error:
        logger.warning("Failed to query ffmpeg filters: %s", error)
        return frozenset()
    # " TS  hqdn3d  V->V  Apply a High Quality 3D Denoiser."
    return frozenset(
        parts[1]
        for parts in map(str.split, result.stdout.splitlines())
        if len(parts) >= 3 and "->" in parts[2]
    )


def filter_path(path: str) -> str:
    """A path escaped for an option value inside a filter graph.

    FFmpeg parses it twice, as the option value and then as part of the graph;
    escaped for both, a folder named "a,b" or "x:y" stays one path instead of
    ending the option or starting another filter (the script's filter_path).
    """
    for special in ("\\", "'", ":"):
        path = path.replace(special, "\\" + special)
    for special in ("\\", "'", "[", "]", ",", ";"):
        path = path.replace(special, "\\" + special)
    return path


def effect_file_filter(path: str) -> str:
    """lut3d for a color LUT, libplacebo for an mpv shader, "" otherwise."""
    suffix = os.path.splitext(path)[1].lower()
    if suffix in LUT_SUFFIXES:
        return f"lut3d=file={filter_path(path)}"
    if suffix in SHADER_SUFFIXES:
        return f"libplacebo=custom_shader_path={filter_path(path)}"
    return ""


def effects_graph(denoise: str, sharpen: str, effect_file: str) -> str:
    """The effects that run before the color adjustments, as one graph.

    The order is the preview's: mpv runs its filter graph first and applies
    brightness, contrast, saturation and hue afterwards, when it converts the
    picture for display. A shader runs after those, so it is not part of this.
    """
    parts = [DENOISE_FILTERS.get(denoise), SHARPEN_FILTERS.get(sharpen)]
    if os.path.splitext(effect_file)[1].lower() in LUT_SUFFIXES:
        parts.append(effect_file_filter(effect_file))
    return ",".join(part for part in parts if part)


# Half of mpv's equalizer step of 0.01: a smaller value changes nothing.
FLOAT_THRESHOLD = 0.005


class CropError(ValueError):
    """The file's crop cannot be applied: its frame size is unknown or the
    margins leave no picture. Converting without it would silently produce
    an uncropped video."""


class SettingsOverride:
    """Read-only settings view with per-file overrides.

    A conversion must not write its per-file crop/color values into the global
    settings: with parallel conversions the second file overwrites the first
    one's values before its FFmpeg command is built, so both end up with the
    wrong filters. Wrapping the manager keeps the per-file values local to the
    conversion that owns them.

    Reads fall through to the real manager; writes are refused.
    """

    def __init__(self, settings, overrides: dict):
        self._settings = settings
        self._overrides = overrides or {}

    def get_value(self, key: str, default=None):
        if key in self._overrides:
            return self._overrides[key]
        return self._settings.get_value(key, default)

    def load_setting(self, key: str, default=None):
        return self.get_value(key, default)

    def get_string(self, key: str, default=None):
        value = self.get_value(key, default)
        return value if value is None else str(value)

    def get_boolean(self, key: str, default=None):
        if key in self._overrides:
            return bool(self._overrides[key])
        return self._settings.get_boolean(key, default)

    def __getattr__(self, name):
        if name.startswith(("set_", "save_")):
            raise AttributeError(f"{name}: per-file settings are read-only")
        return getattr(self._settings, name)


def get_adjustment_value(settings, name: str):
    return settings.get_value(SETTING_KEYS[name], VIDEO_ADJUSTMENT_DEFAULTS[name])


def picture_filters(settings) -> list[str]:
    """mpv's video equalizer as FFmpeg filters.

    mpv computes RGB = contrast * matrix(Y, saturation * turned UV) +
    brightness, then raises each channel to 1 / 8^gamma. The linear part is
    the same on the luma and chroma planes, with no conversion to lose
    precision; gamma, which is not linear, needs RGB.
    """
    filters = []
    brightness = get_adjustment_value(settings, "brightness")
    gain = max(0.0, 1.0 + get_adjustment_value(settings, "contrast"))
    if abs(brightness) > FLOAT_THRESHOLD or abs(gain - 1.0) > FLOAT_THRESHOLD:
        # Contrast scales from black; brightness lifts RGB, which is luma alone.
        filters.append(
            f"lutyuv=y=minval+{gain:.4f}*(val-minval){brightness:+.4f}*(maxval-minval)"
        )
    chroma = gain * get_adjustment_value(settings, "saturation")
    hue = get_adjustment_value(settings, "hue")
    if abs(hue) > FLOAT_THRESHOLD or abs(chroma - 1.0) > FLOAT_THRESHOLD:
        # mpv turns the chroma the other way round from FFmpeg's hue filter.
        filters.append(f"hue=h={-hue * 180 or 0.0:.3f}:s={chroma:.4f}")
    gamma = get_adjustment_value(settings, "gamma")
    if abs(gamma) > FLOAT_THRESHOLD:
        # exp(log()) instead of pow(), whose comma would end the filter.
        curve = f"maxval*exp(log(val/maxval)*{8**-gamma:.6f})"
        filters.append(f"format=gbrp16le,lutrgb=r={curve}:g={curve}:b={curve}")
    return filters


#
# FFmpeg Filter Generation
#
def get_ffmpeg_filter_string(
    settings, video_width: int | None = None, video_height: int | None = None
):
    """The comma-separated FFmpeg filter chain, or "" when nothing changes.

    Raises CropError when crop margins are set but cannot be applied.
    """
    # A player's effects and temperature run on the picture as it comes,
    # before the crop: its filter chain comes before mpv's crop.
    filters = [
        player_effect_filter(effect["id"], effect["level"])
        for effect in settings.get_value("preview-effects", None) or ()
    ]
    temperature = settings.get_value("preview-temperature", None)
    if temperature is not None:
        filters.append(f"colortemperature=temperature={temperature:.0f}")

    # Crop, color, hue, rotation, then flip: the order mpv shows them in.
    crop_left = get_adjustment_value(settings, "crop_left")
    crop_right = get_adjustment_value(settings, "crop_right")
    crop_top = get_adjustment_value(settings, "crop_top")
    crop_bottom = get_adjustment_value(settings, "crop_bottom")

    logger.debug(
        "Video filters: crop_left=%s, crop_right=%s, crop_top=%s, crop_bottom=%s",
        crop_left,
        crop_right,
        crop_top,
        crop_bottom,
    )
    logger.debug(
        "Video filters: video_width=%s, video_height=%s", video_width, video_height
    )

    if crop_left > 0 or crop_right > 0 or crop_top > 0 or crop_bottom > 0:
        if not video_width or not video_height:
            raise CropError("the video frame size is unknown")
        crop_width = video_width - crop_left - crop_right
        crop_height = video_height - crop_top - crop_bottom
        if (
            crop_width <= 0
            or crop_height <= 0
            or min(crop_left, crop_right, crop_top, crop_bottom) < 0
        ):
            raise CropError(
                f"crop margins {crop_left}/{crop_right}/{crop_top}/{crop_bottom} "
                f"leave no picture of a {video_width}x{video_height} frame"
            )
        filters.append(f"crop={crop_width}:{crop_height}:{crop_left}:{crop_top}")

    # Effects before the color adjustments, as the preview shows them.
    effect_file = settings.get_value("preview-effect-file", "") or ""
    effects = effects_graph(
        settings.get_value("preview-denoise", "off"),
        settings.get_value("preview-sharpen", "off"),
        effect_file,
    )
    if effects:
        filters.append(effects)

    filters.extend(picture_filters(settings))

    rotation = int(settings.load_setting("preview-rotation", 0))
    rotation = rotation % 360
    if rotation == 90:
        filters.append("transpose=1")
    elif rotation == 180:
        filters.append("hflip")
        filters.append("vflip")
    elif rotation == 270:
        filters.append("transpose=2")

    flip_h = settings.get_boolean("preview-flip-h", False)
    flip_v = settings.get_boolean("preview-flip-v", False)
    if flip_h:
        filters.append("hflip")
    if flip_v:
        filters.append("vflip")

    # mpv runs a shader on the displayed picture, after the color changes.
    if os.path.splitext(effect_file)[1].lower() in SHADER_SUFFIXES:
        filters.append(effect_file_filter(effect_file))

    return ",".join(filters)
