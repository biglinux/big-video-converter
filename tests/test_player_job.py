"""The job file a player hands over (docs/player-job.md): what is accepted,
what is refused, and the queue metadata an accepted job becomes."""

import copy
import json
import os

import pytest
from engine import player_job
from engine.player_job import JobError, job_metadata, load_job, parse_job, read_job


def valid_job(path="/videos/festa.mkv"):
    """The example of docs/player-job.md."""
    return {
        "version": 1,
        "source": {"path": path, "size": 104857600, "duration": 312.4},
        "ranges": [{"start": 5.0, "end": 20.5}],
        "ranges_mode": "keep",
        "adjust": {
            "source_colors": "pq",
            "picture": {
                "brightness": 10,
                "contrast": -5,
                "saturation": 35,
                "gamma": 0,
                "hue": 0,
            },
            "temperature": 5800,
            "crop": {"x": 0, "y": 140, "width": 1920, "height": 800},
            "rotation": 90,
            "flip_h": False,
            "flip_v": True,
            "effects": [{"id": "blur", "level": 5.0}, {"id": "monochrome"}],
            "equalizer": [3, 2, 0, 0, 0, 0, 0, 1, 2, 3],
            "audio_delay": 0.25,
            "stabilize": True,
            "remove_pauses": {"min_pause": 1.0, "sensitivity": 3},
        },
    }


def changed(change):
    job = valid_job()
    change(job)
    return job


def test_documented_example_is_accepted():
    job = parse_job(valid_job())
    assert job["source"] == {
        "path": "/videos/festa.mkv",
        "size": 104857600,
        "duration": 312.4,
    }
    assert job["ranges"] == [{"start": 5.0, "end": 20.5}]
    assert job["adjust"]["effects"] == [
        {"id": "blur", "level": 5.0},
        {"id": "monochrome", "level": None},
    ]
    assert job["adjust"]["remove_pauses"] == {"min_pause": 1.0, "sensitivity": 3}


def test_bare_job_keeps_whole_video():
    job = changed(lambda j: j.update(ranges=[], adjust={}))
    metadata = job_metadata(parse_job(job))
    assert metadata["trim_segments"] == []
    assert metadata["output_mode"] == "join"
    assert (metadata["brightness"], metadata["saturation"], metadata["gamma"]) == (
        0,
        1,
        0,
    )
    assert metadata["effects"] == [] and metadata["equalizer"] is None
    assert metadata["source_hdr"] == "auto" and metadata["remove_pauses"] is None


def test_newer_version_asks_for_update():
    with pytest.raises(JobError, match="Update Big Video Converter"):
        parse_job(changed(lambda j: j.update(version=2)))


def _delete(container, key):
    del container[key]


INVALID = {
    "unknown top key": lambda j: j.update(output="x"),
    "missing ranges_mode": lambda j: _delete(j, "ranges_mode"),
    "unknown source key": lambda j: j["source"].update(mtime=1),
    "unknown adjust key": lambda j: j["adjust"].update(lut="/etc/passwd"),
    "unknown picture key": lambda j: j["adjust"]["picture"].update(sharpness=3),
    "unknown crop key": lambda j: j["adjust"]["crop"].update(z=1),
    "unknown range key": lambda j: j["ranges"][0].update(keep=True),
    "unknown effect key": lambda j: j["adjust"]["effects"][1].update(filter="x"),
    "relative path": lambda j: j["source"].update(path="videos/festa.mkv"),
    "path with nul": lambda j: j["source"].update(path="/videos/a\0b.mkv"),
    "path too long": lambda j: j["source"].update(path="/" + "a" * 5000),
    "path not text": lambda j: j["source"].update(path=["/videos/festa.mkv"]),
    "negative size": lambda j: j["source"].update(size=-1),
    "size as text": lambda j: j["source"].update(size="104857600"),
    "size as float": lambda j: j["source"].update(size=104857600.0),
    "zero duration": lambda j: j["source"].update(duration=0),
    "huge duration": lambda j: j["source"].update(duration=1e300),
    "range past duration": lambda j: j.update(ranges=[{"start": 5, "end": 400}]),
    "range reversed": lambda j: j.update(ranges=[{"start": 9, "end": 5}]),
    "empty range": lambda j: j.update(ranges=[{"start": 5, "end": 5}]),
    "negative start": lambda j: j.update(ranges=[{"start": -1, "end": 5}]),
    "ranges unsorted": lambda j: j.update(
        ranges=[{"start": 30, "end": 40}, {"start": 5, "end": 10}]
    ),
    "ranges overlap": lambda j: j.update(
        ranges=[{"start": 5, "end": 10}, {"start": 9, "end": 12}]
    ),
    "too many ranges": lambda j: j.update(
        ranges=[{"start": i * 0.01, "end": i * 0.01 + 0.005} for i in range(10_001)]
    ),
    "ranges not a list": lambda j: j.update(ranges={"start": 1, "end": 2}),
    "unknown mode": lambda j: j.update(ranges_mode="split"),
    "remove everything": lambda j: j.update(
        ranges_mode="remove", ranges=[{"start": 0, "end": 312.4}]
    ),
    "unknown colors": lambda j: j["adjust"].update(source_colors="hdr10"),
    "brightness too high": lambda j: j["adjust"]["picture"].update(brightness=101),
    "hue too low": lambda j: j["adjust"]["picture"].update(hue=-101),
    "gamma fractional": lambda j: j["adjust"]["picture"].update(gamma=10.5),
    "contrast boolean": lambda j: j["adjust"]["picture"].update(contrast=True),
    "temperature too cold": lambda j: j["adjust"].update(temperature=999),
    "temperature too warm": lambda j: j["adjust"].update(temperature=40001),
    "crop negative": lambda j: j["adjust"]["crop"].update(x=-2),
    "crop empty": lambda j: j["adjust"]["crop"].update(width=0),
    "crop huge": lambda j: j["adjust"]["crop"].update(width=10**12),
    "rotation 45": lambda j: j["adjust"].update(rotation=45),
    "rotation 360": lambda j: j["adjust"].update(rotation=360),
    "flip as number": lambda j: j["adjust"].update(flip_h=1),
    "stabilize as text": lambda j: j["adjust"].update(stabilize="yes"),
    "unknown effect": lambda j: j["adjust"].update(effects=[{"id": "posterize"}]),
    "effect id traversal": lambda j: j["adjust"].update(
        effects=[{"id": "../../../etc/passwd"}]
    ),
    "effect filter text": lambda j: j["adjust"].update(
        effects=[{"id": "movie=/dev/video0"}]
    ),
    "effect id not text": lambda j: j["adjust"].update(effects=[{"id": 3}]),
    "effect without level": lambda j: j["adjust"].update(effects=[{"id": "blur"}]),
    "level on effect without one": lambda j: j["adjust"].update(
        effects=[{"id": "vignette", "level": 1}]
    ),
    "level null": lambda j: j["adjust"].update(effects=[{"id": "blur", "level": None}]),
    "blur too strong": lambda j: j["adjust"].update(
        effects=[{"id": "blur", "level": 21}]
    ),
    "mosaic too fine": lambda j: j["adjust"].update(
        effects=[{"id": "mosaic", "level": 3}]
    ),
    "trail too long": lambda j: j["adjust"].update(
        effects=[{"id": "motion_trail", "level": 0.995}]
    ),
    "too many effects": lambda j: j["adjust"].update(
        effects=[{"id": "monochrome"}] * 65
    ),
    "nine bands": lambda j: j["adjust"].update(equalizer=[0] * 9),
    "band too loud": lambda j: j["adjust"].update(equalizer=[0] * 9 + [12.5]),
    "band as text": lambda j: j["adjust"].update(equalizer=["0"] * 10),
    "delay too long": lambda j: j["adjust"].update(audio_delay=-10.5),
    "temperature of 400 digits": lambda j: j["adjust"].update(temperature=10**400),
    "pause length unknown": lambda j: j["adjust"]["remove_pauses"].update(
        min_pause=1.5
    ),
    "sensitivity zero": lambda j: j["adjust"]["remove_pauses"].update(sensitivity=0),
    "sensitivity fractional": lambda j: j["adjust"]["remove_pauses"].update(
        sensitivity=2.5
    ),
    "pauses lack sensitivity": lambda j: _delete(
        j["adjust"]["remove_pauses"], "sensitivity"
    ),
    "version as text": lambda j: j.update(version="1"),
    "version boolean": lambda j: j.update(version=True),
    "adjust not an object": lambda j: j.update(adjust=[]),
}


@pytest.mark.parametrize("change", INVALID.values(), ids=INVALID.keys())
def test_invalid_job_refused(change):
    """Guards: security refusal: a job the contract does not describe."""
    with pytest.raises(JobError):
        parse_job(changed(change))


def test_document_must_be_object():
    for document in ([], "job", None, 1):
        with pytest.raises(JobError):
            parse_job(document)


def write(tmp_path, text, name="job.json"):
    path = tmp_path / name
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


HOSTILE_TEXT = {
    "nan": json.dumps(valid_job()).replace('"duration": 312.4', '"duration": NaN'),
    "infinity": json.dumps(valid_job()).replace("5800", "Infinity"),
    "overflowing float": json.dumps(valid_job()).replace("5800", "1e400"),
    "integer of 5000 digits": json.dumps(valid_job()).replace("104857600", "9" * 5000),
    "duplicate key": json.dumps(valid_job())[:-1] + ', "version": 1}',
    "deep nesting": '{"version": 1, "adjust": ' + "[" * 100_000 + "]" * 100_000 + "}",
    "invalid utf-8": b'{"version": 1, "source": {"path": "/v\xff.mkv"}}',
    "not json": "version=1",
}


@pytest.mark.parametrize("text", HOSTILE_TEXT.values(), ids=HOSTILE_TEXT.keys())
def test_hostile_file_refused(tmp_path, text):
    """Guards: security refusal: bytes the JSON parser must not accept."""
    with pytest.raises(JobError):
        parse_job(read_job(str(write(tmp_path, text))))


def test_refusal_names_stay_short(tmp_path):
    """A name from the job is echoed cut short, not at the size of the file."""
    key = "k" * 400_000
    unknown = json.dumps({**valid_job(), key: 1})
    duplicate = unknown[:-1] + f', "{key}": 2}}'
    for text in (unknown, duplicate):
        with pytest.raises(JobError) as refused:
            parse_job(read_job(str(write(tmp_path, text))))
        assert len(str(refused.value)) < 400


def test_oversized_file_refused(tmp_path):
    padded = json.dumps(valid_job()) + " " * player_job.MAX_JOB_BYTES
    with pytest.raises(JobError, match="too large"):
        read_job(str(write(tmp_path, padded)))


def test_symlink_and_fifo_refused(tmp_path):
    """Guards: security refusal: the job is read from a regular file only."""
    target = write(tmp_path, json.dumps(valid_job()))
    link = tmp_path / "link.json"
    link.symlink_to(target)
    with pytest.raises(JobError):
        read_job(str(link))
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    with pytest.raises(JobError):
        read_job(str(fifo))
    with pytest.raises(JobError):
        read_job(str(tmp_path))
    with pytest.raises(JobError):
        read_job(str(tmp_path / "missing.json"))


def source_job(video, **adjust):
    job = valid_job(str(video))
    job["source"]["size"] = video.stat().st_size
    job["source"]["duration"] = 3.0
    job["ranges"] = [{"start": 0.5, "end": 2.5}]
    job["adjust"] = adjust
    return job


def test_changed_or_missing_source_refused(tmp_path, media):
    job = source_job(media["video"])
    job["source"]["size"] += 1
    with pytest.raises(JobError, match="changed after the player saved"):
        load_job(str(write(tmp_path, json.dumps(job))))
    job["source"]["path"] = str(tmp_path / "gone.mp4")
    with pytest.raises(JobError, match="could not be opened"):
        load_job(str(write(tmp_path, json.dumps(job))))
    job["source"]["path"] = str(tmp_path)
    job["source"]["size"] = tmp_path.stat().st_size
    with pytest.raises(JobError, match="not a video file"):
        load_job(str(write(tmp_path, json.dumps(job))))


def test_source_path_is_normalized(tmp_path, media):
    job = source_job(media["video"])
    job["source"]["path"] = str(
        media["root"] / ".." / media["root"].name / "source.mp4"
    )
    source, _metadata = load_job(str(write(tmp_path, json.dumps(job))))
    assert source == str(media["video"])


def test_crop_outside_picture_refused(tmp_path, media):
    # The synthetic source is 128x72.
    crop = {"x": 64, "y": 0, "width": 65, "height": 72}
    job = source_job(media["video"], crop=crop)
    with pytest.raises(JobError, match="does not fit"):
        load_job(str(write(tmp_path, json.dumps(job))))
    crop["width"] = 64
    _source, metadata = load_job(str(write(tmp_path, json.dumps(job))))
    margins = [metadata[f"crop_{side}"] for side in ("left", "right", "top", "bottom")]
    assert margins == [64, 0, 0, 0]


def test_pauses_need_sound_and_denoiser(tmp_path, media, monkeypatch):
    pauses = {"min_pause": 1.0, "sensitivity": 3}
    silent = source_job(media["silent"], remove_pauses=pauses)
    with pytest.raises(JobError, match="no sound"):
        load_job(str(write(tmp_path, json.dumps(silent))))
    monkeypatch.setattr(player_job.shutil, "which", lambda name: None)
    job = source_job(media["video"], remove_pauses=pauses)
    with pytest.raises(JobError, match="dpdfnet-native"):
        load_job(str(write(tmp_path, json.dumps(job))))
    monkeypatch.setattr(player_job.shutil, "which", lambda name: "/usr/bin/" + name)
    _source, metadata = load_job(str(write(tmp_path, json.dumps(job))))
    assert metadata["remove_pauses"] == pauses


def test_values_become_editor_metadata():
    """The converter's editor stores mpv's equalizer steps over 100, and
    saturation from 0 to 2 (docs/player-job.md)."""
    job = parse_job(valid_job())
    job["adjust"].pop("crop")
    job["adjust"]["flip_v"] = False
    metadata = job_metadata(job)
    assert metadata["trim_segments"] == [{"start": 5.0, "end": 20.5}]
    assert metadata["output_mode"] == "join"
    assert metadata["duration"] == 312.4
    assert metadata["brightness"] == pytest.approx(0.10)
    assert metadata["contrast"] == pytest.approx(-0.05)
    assert metadata["saturation"] == pytest.approx(1.35)
    assert metadata["hue"] == 0 and metadata["gamma"] == 0
    assert metadata["rotation"] == 90
    assert metadata["temperature"] == 5800
    assert metadata["equalizer"] == [3, 2, 0, 0, 0, 0, 0, 1, 2, 3]
    assert metadata["audio_delay"] == 0.25
    assert metadata["stabilize"] is True
    assert metadata["source_hdr"] == "pq"
    assert metadata["denoise"] == "off" and metadata["effect_file"] == ""


def test_remove_mode_keeps_ranges_to_remove():
    job = parse_job(changed(lambda j: j.update(ranges_mode="remove")))
    job["adjust"] = {}
    metadata = job_metadata(job)
    assert metadata["output_mode"] == "remove"
    assert metadata["trim_segments"] == [{"start": 5.0, "end": 20.5}]


# Expected margins worked out by hand on a 1920x1080 coded frame: the player
# flips, then crops, then turns by the file's rotation and its own; FFmpeg
# turns by the file's rotation first, then crops, turns and flips.
GEOMETRY = [
    # (crop x, y, w, h), flips, file rotation, job rotation, (l, r, t, b), flips after
    ((0, 140, 1920, 800), (False, False), 0, 0, (0, 0, 140, 140), (False, False)),
    ((100, 0, 800, 1080), (True, False), 0, 0, (1020, 100, 0, 0), (True, False)),
    ((0, 100, 1920, 600), (False, True), 0, 0, (0, 0, 380, 100), (False, True)),
    # Portrait phone video: the letterbox crop removes left and right.
    ((0, 140, 1920, 800), (False, False), 90, 0, (140, 140, 0, 0), (False, False)),
    ((100, 0, 800, 1080), (False, False), 90, 0, (0, 0, 100, 1020), (False, False)),
    ((100, 0, 800, 1080), (False, False), 270, 0, (0, 0, 1020, 100), (False, False)),
    ((100, 50, 800, 900), (False, False), 180, 0, (1020, 100, 130, 50), (False, False)),
    # A flip before a quarter turn is the other flip after it.
    ((0, 0, 1920, 1080), (True, False), 0, 90, (0, 0, 0, 0), (False, True)),
    ((0, 0, 1920, 1080), (True, False), 90, 0, (0, 0, 0, 0), (False, True)),
    ((0, 0, 1920, 1080), (True, False), 90, 90, (0, 0, 0, 0), (True, False)),
]


@pytest.mark.parametrize(
    ("crop", "flips", "file_turn", "turn", "margins", "flips_after"), GEOMETRY
)
def test_geometry_moves_into_turned_frame(
    crop, flips, file_turn, turn, margins, flips_after
):
    job = parse_job(valid_job())
    x, y, w, h = crop
    job["adjust"].update(
        crop={"x": x, "y": y, "width": w, "height": h},
        flip_h=flips[0],
        flip_v=flips[1],
        rotation=turn,
    )
    metadata = job_metadata(job, (1920, 1080, file_turn))
    sides = ("left", "right", "top", "bottom")
    assert tuple(metadata[f"crop_{side}"] for side in sides) == margins
    assert (metadata["flip_h"], metadata["flip_v"]) == flips_after
    assert metadata["rotation"] == turn


def test_parse_leaves_document_alone():
    document = valid_job()
    before = copy.deepcopy(document)
    parse_job(document)
    assert document == before
