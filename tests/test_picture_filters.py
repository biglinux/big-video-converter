"""The picture a conversion makes from one file's edits matches what mpv shows.

mpv applies its video equalizer while converting to RGB (libplacebo's and
vo_gpu's decoding matrix): RGB = contrast * M(Y, saturation * turned UV) +
brightness, clamped, then each channel raised to 1 / 8^gamma. ``mpv_rgb``
writes that formula down as the oracle; frames rendered by mpv 0.42 agree
with it to about 76 dB for the linear steps.
"""

import shutil
import subprocess

import numpy as np
import pytest
from engine.video_settings import (
    PLAYER_EFFECT_LEVELS,
    SettingsOverride,
    get_ffmpeg_filter_string,
    player_effect_filter,
)

pytestmark = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="FFmpeg is required for the picture checks"
)

W, H = 96, 64


class Defaults:
    def get_value(self, key, default=None):
        return default

    def get_boolean(self, key, default=False):
        return default

    load_setting = get_value


def chain(**overrides):
    return get_ffmpeg_filter_string(SettingsOverride(Defaults(), overrides), W, H)


def source_planes():
    """A 4:4:4 frame of limited-range BT.709 values: a luma ramp across and
    chroma waves down, kept where the adjustments below leave the planes'
    range. Pushed past it, 8-bit planes clip each plane where mpv clamps RGB."""
    x = np.linspace(0, 1, W)[None, :]
    y = np.linspace(0, 1, H)[:, None]
    luma = np.broadcast_to(16 + 219 * (0.3 + 0.35 * x), (H, W))
    cb = np.broadcast_to(128 + 35 * np.cos(6 * y + 2 * x), (H, W))
    cr = np.broadcast_to(128 + 35 * np.sin(5 * y - 3 * x), (H, W))
    return np.round(np.stack([luma, cb, cr])).astype(np.uint8)


def mpv_rgb(planes, brightness=0, contrast=0, saturation=0, hue=0, gamma=0):
    """mpv's equalizer on ``planes``, with its -100..100 steps."""
    luma = (planes[0] - 16.0) / 219
    cb, cr = (planes[1] - 128.0) / 224, (planes[2] - 128.0) / 224
    turn, scale = hue / 100 * np.pi, 1 + saturation / 100
    u = scale * (np.cos(turn) * cb + np.sin(turn) * cr)
    v = scale * (-np.sin(turn) * cb + np.cos(turn) * cr)
    # BT.709 decoding.
    rgb = np.stack(
        [luma + 1.5748 * v, luma - 0.187324 * u - 0.468124 * v, luma + 1.8556 * u],
        axis=-1,
    )
    rgb = np.clip(rgb * (1 + contrast / 100) + brightness / 100, 0, 1)
    return rgb ** (1 / 8 ** (gamma / 100)) * 255


def ffmpeg_rgb(planes, filters):
    vf = ",".join(
        part
        for part in (
            filters,
            "scale=in_color_matrix=bt709:in_range=tv:flags=accurate_rnd",
            "format=rgb48le",
        )
        if part
    )
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv444p",
            "-s",
            f"{W}x{H}",
            "-colorspace",
            "bt709",
            "-color_range",
            "tv",
            "-i",
            "-",
            "-vf",
            vf,
            "-f",
            "rawvideo",
            "-",
        ],
        input=planes.tobytes(),
        capture_output=True,
        check=True,
        timeout=30,
    )
    return np.frombuffer(result.stdout, "<u2").reshape(H, W, 3) / 257


def psnr(a, b):
    return 10 * np.log10(255**2 / np.mean((a - b) ** 2))


# mpv's steps and the metadata the editor stores for them: steps over 100,
# saturation from 0 to 2.
PICTURE = [
    {"brightness": 20},
    {"brightness": -20},
    {"contrast": 30},
    {"contrast": -60},
    {"saturation": 60},
    {"saturation": -100},
    {"hue": 30},
    {"hue": -75},
    {"gamma": 40},
    {"gamma": -40},
    {"brightness": 10, "contrast": -5, "saturation": 35, "gamma": 20, "hue": 10},
]


@pytest.mark.parametrize("steps", PICTURE, ids=lambda s: ",".join(map(str, s.items())))
def test_picture_matches_mpv_equalizer(steps):
    planes = source_planes()
    filters = chain(
        **{
            "preview-brightness": steps.get("brightness", 0) / 100,
            "preview-contrast": steps.get("contrast", 0) / 100,
            "preview-saturation": 1 + steps.get("saturation", 0) / 100,
            "preview-hue": steps.get("hue", 0) / 100,
            "preview-gamma": steps.get("gamma", 0) / 100,
        }
    )
    assert filters
    unchanged = psnr(mpv_rgb(planes), mpv_rgb(planes, **steps))
    matched = psnr(ffmpeg_rgb(planes, filters), mpv_rgb(planes, **steps))
    # 8-bit planes keep about 45 dB; an adjustment left out or turned the
    # wrong way stays near the unchanged picture's distance.
    assert matched > 40, (filters, matched, unchanged)
    assert matched > unchanged + 10


def test_gamma_returns_to_the_source_matrix():
    """Gamma's RGB stage converts back to YUV with the BT.709 matrix it was
    decoded with; FFmpeg's BT.601 default would be off by about nine steps."""
    planes = source_planes()
    result = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv444p"]
        + ["-s", f"{W}x{H}", "-colorspace", "bt709", "-color_range", "tv"]
        + ["-i", "-", "-vf", chain(**{"preview-gamma": 0.2})]
        + ["-f", "rawvideo", "-pix_fmt", "yuv444p", "-"],
        input=planes.tobytes(),
        capture_output=True,
        check=True,
        timeout=30,
    )
    returned = np.frombuffer(result.stdout, np.uint8).reshape(3, H, W)
    # BT.709 limited-range encoding of mpv's picture.
    r, g, b = np.moveaxis(mpv_rgb(planes, gamma=20) / 255, -1, 0)
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    expected = np.stack(
        [
            16 + 219 * luma,
            128 + 224 * (b - luma) / 1.8556,
            128 + 224 * (r - luma) / 1.5748,
        ]
    )
    assert np.abs(returned - expected).max() < 2


def test_one_step_changes_the_picture():
    assert chain(**{"preview-brightness": 0.01}) == (
        "lutyuv=y=minval+1.0000*(val-minval)+0.0100*(maxval-minval)"
    )
    assert chain(**{"preview-gamma": 0.0}) == ""


# docs/player-job.md, the effects table.
EFFECTS = {
    ("monochrome", None): "monochrome",
    ("vignette", None): "vignette",
    ("vintage", None): "curves=preset=vintage",
    ("cross_process", None): "curves=preset=cross_process",
    ("color_negative", None): "curves=preset=color_negative",
    ("mosaic", 16.0): "pixelize=width=16:height=16",
    ("blur", 5.5): "gblur=sigma=5.5",
    ("motion_trail", 0.95): "lagfun=decay=0.95",
    ("reduce_grain", 4.0): "hqdn3d=luma_spatial=4:chroma_spatial=3:luma_tmp=2",
    ("sharpness", 50.0): "cas=strength=0.5",
    ("smooth_gradients", None): "deband",
}


def test_every_effect_has_its_filter():
    assert {effect_id for effect_id, _level in EFFECTS} == set(PLAYER_EFFECT_LEVELS)
    for (effect_id, level), expected in EFFECTS.items():
        assert player_effect_filter(effect_id, level) == expected


def test_chain_order_runs_in_ffmpeg():
    """Effects, then temperature, as the player's filter chain; then the crop,
    the picture, the turn and the flip."""
    effects = [{"id": effect_id, "level": level} for effect_id, level in EFFECTS]
    filters = chain(
        **{
            "preview-effects": effects,
            "preview-temperature": 5800.0,
            "preview-crop-left": 8,
            "preview-crop-top": 4,
            "preview-brightness": 0.1,
            "preview-gamma": 0.2,
            "preview-rotation": 90,
            "preview-flip-v": True,
        }
    )
    parts = [p for p in filters.split(",") if not p.startswith("lutrgb")]
    expected_effects = list(EFFECTS.values())
    assert parts[: len(expected_effects)] == expected_effects
    assert parts[len(expected_effects) :] == [
        "colortemperature=temperature=5800",
        "crop=88:60:8:4",
        "lutyuv=y=minval+1.0000*(val-minval)+0.1000*(maxval-minval)",
        "format=gbrp16le",
        "transpose=1",
        "vflip",
    ]
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size={W}x{H}:rate=10:duration=0.5",
            "-vf",
            filters,
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
