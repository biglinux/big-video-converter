"""The job a player hands over with --job: docs/player-job.md, version 1.

The file comes from another program of the same user, so its content is
checked as untrusted: every key known, every value in range, no path but the
source's and no filter text, only effect names this module maps to filters.
"""

import gettext
import math
import os
import shutil
import stat
import subprocess
from collections.abc import Collection

from engine.job_options import MAX_SEGMENTS, parts_left
from engine.media_validation import probe_media
from engine.pauses import DENOISER, DENOISER_PACKAGE, PAUSE_LENGTHS
from engine.settings_store import strict_json
from engine.video_settings import PLAYER_EFFECT_LEVELS

_ = gettext.gettext

MAX_JOB_BYTES = 1024 * 1024
# Ten days: a longer recording is not something a player edits.
MAX_DURATION = 864_000.0
MAX_EFFECTS = 64
SOURCE_COLORS = ("pq", "hlg", "sdr")
PICTURE_KEYS = ("brightness", "contrast", "saturation", "gamma", "hue")


class JobError(ValueError):
    """Why a job is refused, in words for the person who saved it."""


def _clipped(text: str) -> str:
    """``text`` cut short: names from the job file reach the dialog and stderr."""
    return text if len(text) <= 200 else text[:199] + "…"


def _invalid(detail: str) -> JobError:
    return JobError(
        _("The edits sent by the player could not be read: {detail}").format(
            detail=detail
        )
    )


def _object(
    value, name: str, required: set[str], optional: Collection[str] = ()
) -> dict:
    if not isinstance(value, dict):
        raise _invalid(f"{name} is not an object")
    unknown = set(value) - required - set(optional)
    if unknown:
        raise _invalid(
            f"{name} has unknown keys: {_clipped(', '.join(sorted(unknown)))}"
        )
    missing = required - set(value)
    if missing:
        raise _invalid(f"{name} lacks {', '.join(sorted(missing))}")
    return value


def _number(value, name: str, low: float, high: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not low <= value <= high
        or not math.isfinite(value)
    ):
        raise _invalid(f"{name} is not a number from {low:g} to {high:g}")
    return float(value)


def _integer(value, name: str, low: int, high: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not low <= value <= high
    ):
        raise _invalid(f"{name} is not a whole number from {low} to {high}")
    return value


def _boolean(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise _invalid(f"{name} is not true or false")
    return value


def read_job(path: str) -> dict:
    """The parsed job file at ``path``: a regular file, never followed through
    a symbolic link, at most MAX_JOB_BYTES of UTF-8 JSON."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError as error:
        raise JobError(
            _("The job file from the player could not be opened: {reason}").format(
                reason=error.strerror
            )
        ) from error
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _invalid("the job is not a regular file")
        data = os.read(fd, MAX_JOB_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_JOB_BYTES:
        raise _invalid("the job file is too large")
    try:
        return strict_json(data.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as error:
        raise _invalid(_clipped(str(error))) from error


def _ranges(value, duration: float) -> list[dict]:
    if not isinstance(value, list):
        raise _invalid("ranges is not a list")
    if len(value) > MAX_SEGMENTS:
        raise _invalid(f"more than {MAX_SEGMENTS} ranges")
    ranges = []
    for index, item in enumerate(value):
        name = f"ranges[{index}]"
        bounds = _object(item, name, {"start", "end"})
        start = _number(bounds["start"], f"{name}.start", 0.0, duration)
        end = _number(bounds["end"], f"{name}.end", 0.0, duration)
        if start >= end:
            raise _invalid(f"{name} does not start before it ends")
        if ranges and start < ranges[-1]["end"]:
            raise _invalid(f"{name} starts before the range before it ends")
        ranges.append({"start": start, "end": end})
    return ranges


def _effects(value, list_name: str) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_EFFECTS:
        raise _invalid(f"{list_name} is not a list of at most {MAX_EFFECTS}")
    effects = []
    for index, item in enumerate(value):
        name = f"{list_name}[{index}]"
        if not isinstance(item, dict):
            raise _invalid(f"{name} is not an object")
        effect_id = item.get("id")
        if not isinstance(effect_id, str) or effect_id not in PLAYER_EFFECT_LEVELS:
            raise _invalid(f"{name} names no effect this converter knows")
        levels = PLAYER_EFFECT_LEVELS[effect_id]
        if levels is None:
            _object(item, name, {"id"})
            effects.append({"id": effect_id, "level": None})
        else:
            _object(item, name, {"id", "level"})
            level = _number(item["level"], f"{name}.level", *levels)
            effects.append({"id": effect_id, "level": level})
    return effects


def _source_colors(value, name: str) -> str:
    if value not in SOURCE_COLORS:
        raise _invalid(f"{name} is not pq, hlg or sdr")
    return value


def _picture(value, name: str) -> dict:
    picture = _object(value, name, set(), PICTURE_KEYS)
    return {
        key: _integer(picture[key], f"{name}.{key}", -100, 100)
        for key in PICTURE_KEYS
        if key in picture
    }


def _crop(value, name: str) -> dict:
    crop = _object(value, name, {"x", "y", "width", "height"})
    return {
        "x": _integer(crop["x"], f"{name}.x", 0, 65535),
        "y": _integer(crop["y"], f"{name}.y", 0, 65535),
        "width": _integer(crop["width"], f"{name}.width", 1, 65536),
        "height": _integer(crop["height"], f"{name}.height", 1, 65536),
    }


def _rotation(value, name: str) -> int:
    rotation = _integer(value, name, 0, 270)
    if rotation % 90:
        raise _invalid(f"{name} is not 0, 90, 180 or 270")
    return rotation


def _equalizer(value, name: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 10:
        raise _invalid(f"{name} is not ten gains")
    return [_number(gain, f"{name}[{i}]", -12, 12) for i, gain in enumerate(value)]


def _remove_pauses(value, name: str) -> dict:
    pauses = _object(value, name, {"min_pause", "sensitivity"})
    min_pause = _number(pauses["min_pause"], f"{name}.min_pause", 0, 60)
    if min_pause not in PAUSE_LENGTHS:
        raise _invalid(f"{name}.min_pause is not 0.5, 1 or 2")
    return {
        "min_pause": min_pause,
        "sensitivity": _integer(pauses["sensitivity"], f"{name}.sensitivity", 1, 5),
    }


# Each key of "adjust" and the check that returns its value.
ADJUST = {
    "source_colors": _source_colors,
    "picture": _picture,
    "temperature": lambda value, name: _number(value, name, 1000, 40000),
    "crop": _crop,
    "rotation": _rotation,
    "flip_h": _boolean,
    "flip_v": _boolean,
    "effects": _effects,
    "equalizer": _equalizer,
    "audio_delay": lambda value, name: _number(value, name, -10, 10),
    "stabilize": _boolean,
    "remove_pauses": _remove_pauses,
}


def _adjust(value) -> dict:
    adjust = _object(value, "adjust", set(), ADJUST)
    return {key: ADJUST[key](item, f"adjust.{key}") for key, item in adjust.items()}


def parse_job(document) -> dict:
    """The job in ``document`` with every value checked; JobError otherwise."""
    job = _object(
        document, "the job", {"version", "source", "ranges", "ranges_mode", "adjust"}
    )
    version = job["version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise _invalid("version is not a number")
    if version != 1:
        raise JobError(
            _(
                "The player saved these edits in a newer format. Update Big Video "
                "Converter, then save the video in the player again."
            )
        )
    source = _object(job["source"], "source", {"path", "size", "duration"})
    path = source["path"]
    if (
        not isinstance(path, str)
        or not os.path.isabs(path)
        or "\0" in path
        or len(path.encode("utf-8", "surrogatepass")) > 4096
    ):
        raise _invalid("source.path is not an absolute path")
    duration = _number(source["duration"], "source.duration", 0.0, MAX_DURATION)
    if duration <= 0:
        raise _invalid("source.duration is not above zero")
    ranges = _ranges(job["ranges"], duration)
    mode = job["ranges_mode"]
    if mode not in ("keep", "remove"):
        raise _invalid("ranges_mode is not keep or remove")
    if mode == "remove" and ranges and not parts_left(ranges, duration):
        raise JobError(
            _("The parts to remove cover the whole video: nothing would be left.")
        )
    return {
        "source": {
            "path": os.path.normpath(path),
            "size": _integer(source["size"], "source.size", 0, 2**63 - 1),
            "duration": duration,
        },
        "ranges": ranges,
        "ranges_mode": mode,
        "adjust": _adjust(job["adjust"]),
    }


def check_source(job: dict) -> None:
    """Refuse a source that is gone, is not a regular file, or changed size."""
    path = job["source"]["path"]
    try:
        info = os.stat(path)
    except OSError as error:
        raise JobError(
            _("The video “{path}” could not be opened: {reason}").format(
                path=path, reason=error.strerror
            )
        ) from error
    if not stat.S_ISREG(info.st_mode):
        raise JobError(_("“{path}” is not a video file.").format(path=path))
    if info.st_size != job["source"]["size"]:
        raise JobError(
            _(
                "The video “{path}” changed after the player saved the edits. Open "
                "it in the player and save it again."
            ).format(path=path)
        )


def _frame(path: str) -> tuple[int, int, int, bool]:
    """Coded width, height, clockwise display rotation and whether there is
    sound, as ffprobe reads the file."""
    try:
        streams = probe_media(path)["streams"]
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise JobError(
            _("The video “{path}” could not be read.").format(path=path)
        ) from error
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise JobError(_("“{path}” has no picture.").format(path=path))
    try:
        width, height = int(video["width"]), int(video["height"])
        # ffprobe reports the display matrix counterclockwise.
        rotation = next(
            (
                round(-float(side["rotation"]) / 90) * 90 % 360
                for side in video.get("side_data_list", [])
                if "rotation" in side
            ),
            0,
        )
    except (KeyError, TypeError, ValueError) as error:
        raise JobError(
            _("The picture size of “{path}” could not be read.").format(path=path)
        ) from error
    sound = any(s.get("codec_type") == "audio" for s in streams)
    return width, height, rotation, sound


def _turned_rect(rect, width, height, degrees):
    """``rect`` (x, y, w, h) of a width x height frame, as it lies in the frame
    turned ``degrees`` clockwise."""
    x, y, w, h = rect
    if degrees == 90:
        return height - y - h, x, h, w
    if degrees == 180:
        return width - x - w, height - y - h, w, h
    if degrees == 270:
        return y, width - x - w, h, w
    return rect


def _geometry(job: dict, frame) -> tuple[tuple[int, int, int, int], bool, bool]:
    """The crop margins and flips of ``job`` in the converter's order.

    ``frame`` is the source's (width, height, clockwise rotation). The player
    crops and flips the frame as it is coded and turns it afterwards, while
    FFmpeg turns it first, so both move into the turned frame: the crop as
    margins, the flips after the turn.
    """
    adjust = job["adjust"]
    flip_h, flip_v = adjust.get("flip_h", False), adjust.get("flip_v", False)
    width, height, coded_turn = frame
    crop = adjust.get("crop", {"x": 0, "y": 0, "width": width, "height": height})
    x, y, w, h = crop["x"], crop["y"], crop["width"], crop["height"]
    if x + w > width or y + h > height:
        raise JobError(
            _(
                "The crop does not fit inside the picture of “{path}”. Open it in "
                "the player and save it again."
            ).format(path=job["source"]["path"])
        )
    # The crop is made on the flipped picture: where it lies unflipped.
    if flip_h:
        x = width - x - w
    if flip_v:
        y = height - y - h
    x, y, w, h = _turned_rect((x, y, w, h), width, height, coded_turn)
    if coded_turn % 180:
        width, height = height, width
    # A flip before a quarter turn is the other flip after it.
    if (coded_turn + adjust.get("rotation", 0)) % 180:
        flip_h, flip_v = flip_v, flip_h
    return (x, width - x - w, y, height - y - h), flip_h, flip_v


def job_metadata(job: dict, frame=None) -> dict:
    """The queue's per-file metadata for ``job``: every edit it makes, and
    every other edit back to none.

    A crop or a flip needs ``frame``, the source's (width, height, clockwise
    rotation): see ``_geometry``.
    """
    adjust = job["adjust"]
    picture = adjust.get("picture", {})
    margins, flip_h, flip_v = (0, 0, 0, 0), False, False
    if "crop" in adjust or adjust.get("flip_h") or adjust.get("flip_v"):
        if frame is None:
            raise ValueError("a crop or a flip needs the frame's size and rotation")
        margins, flip_h, flip_v = _geometry(job, frame)
    pauses = adjust.get("remove_pauses")
    return {
        "trim_segments": [dict(r) for r in job["ranges"]],
        "output_mode": "remove" if job["ranges_mode"] == "remove" else "join",
        "duration": job["source"]["duration"],
        "crop_left": margins[0],
        "crop_right": margins[1],
        "crop_top": margins[2],
        "crop_bottom": margins[3],
        # mpv's equalizer steps, as the converter's editor stores them.
        "brightness": picture.get("brightness", 0) / 100,
        "contrast": picture.get("contrast", 0) / 100,
        "saturation": 1 + picture.get("saturation", 0) / 100,
        "hue": picture.get("hue", 0) / 100,
        "gamma": picture.get("gamma", 0) / 100,
        "rotation": adjust.get("rotation", 0),
        "flip_h": flip_h,
        "flip_v": flip_v,
        "temperature": adjust.get("temperature"),
        "effects": [dict(e) for e in adjust.get("effects", [])],
        "equalizer": adjust.get("equalizer"),
        "audio_delay": adjust.get("audio_delay", 0.0),
        "stabilize": adjust.get("stabilize", False),
        "source_hdr": adjust.get("source_colors", "auto"),
        "remove_pauses": dict(pauses) if pauses else None,
        "denoise": "off",
        "sharpen": "off",
        "effect_file": "",
    }


def load_job(path: str) -> tuple[str, dict]:
    """The source path and queue metadata of the job file at ``path``.

    Runs ffprobe when the job crops, flips or removes pauses, so it belongs on
    a worker thread. Raises JobError with the reason to show.
    """
    job = parse_job(read_job(path))
    check_source(job)
    source = job["source"]["path"]
    adjust = job["adjust"]
    frame = None
    if (
        {"crop", "remove_pauses"} & set(adjust)
        or adjust.get("flip_h")
        or adjust.get("flip_v")
    ):
        width, height, rotation, sound = _frame(source)
        frame = (width, height, rotation)
        if "remove_pauses" in adjust:
            if not sound:
                raise JobError(
                    _("“{path}” has no sound, so its pauses cannot be found.").format(
                        path=source
                    )
                )
            if shutil.which(DENOISER) is None:
                raise JobError(
                    _(
                        "Removing pauses needs the {package} package. Install it, "
                        "then save the video in the player again."
                    ).format(package=DENOISER_PACKAGE)
                )
    return source, job_metadata(job, frame)
