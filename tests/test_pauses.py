"""Pauses found on DPDFNet-cleaned speech become cuts that keep a little air."""

import re
import shutil
import subprocess
import time

import pytest
from engine.pauses import (
    DEFAULT_VOICE_SENSITIVITY,
    KEEP,
    STEP,
    PauseFinder,
    find_pauses,
)
from gi.repository import GLib


def levels(*runs):
    """An envelope from (level dB, seconds) runs."""
    return [level for level, seconds in runs for _ in range(round(seconds / STEP))]


def test_pauses_pad_speech_and_reach_ends():
    envelope = levels((-80, 1), (-6, 2), (-70, 1.5), (-6, 2), (-80, 1))
    assert find_pauses(envelope, 0.5) == [
        {"start": 0.0, "stop": 1 - KEEP},
        {"start": 3 + KEEP, "stop": 4.5 - KEEP},
        {"start": 6.5 + KEEP, "stop": 7.5},
    ]


def test_short_or_absent_gaps_yield_nothing():
    assert find_pauses(levels((-6, 1), (-70, 0.4), (-6, 1)), 0.5) == []
    assert find_pauses(levels((-6, 3)), 0.5) == []
    assert find_pauses([], 0.5) == []


def test_threshold_tracks_speech_within_bounds():
    # Quiet speech at -40 dBFS keeps a -65 dBFS floor: DPDFNet's residue
    # (about -70) is a pause, a -60 dBFS murmur is not.
    assert find_pauses(levels((-40, 2), (-60, 1), (-40, 2)), 0.5) == []
    quiet = levels((-40, 2), (-70, 1), (-40, 2))
    assert find_pauses(quiet, 0.5) == [{"start": 2 + KEEP, "stop": 3 - KEEP}]
    # Loud speech cannot lift the threshold above -40 dBFS and eat soft words.
    assert find_pauses(levels((0, 2), (-38, 1), (0, 2)), 0.5) == []
    assert find_pauses(levels((float("-inf"), 2)), 0.5) == [{"start": 0.0, "stop": 2.0}]


def ffmpeg(*args):
    return subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", *map(str, args)],
        capture_output=True,
        text=True,
        check=True,
    )


def wait_for(predicate, timeout=60):
    context = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < end, "the analysis did not finish"
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def denoiser_with_voice_sensitivity():
    denoiser = shutil.which("dpdfnet-enhance")
    return (
        denoiser
        and "--voice-sensitivity"
        in subprocess.run(
            [denoiser, "--help"], capture_output=True, text=True, check=False
        ).stdout
    )


@pytest.mark.skipif(
    not (denoiser_with_voice_sensitivity() and shutil.which("espeak-ng")),
    reason="needs dpdfnet-enhance with --voice-sensitivity, and espeak-ng",
)
def test_noisy_video_pause_found_at_edges(tmp_path):
    for name, text in (
        ("one", "The quick brown fox jumps over the lazy dog."),
        ("two", "Then it runs back into the forest."),
    ):
        subprocess.run(
            ["espeak-ng", "-w", str(tmp_path / f"{name}.wav"), text], check=True
        )
    clean = tmp_path / "clean.wav"
    ffmpeg(
        "-v",
        "error",
        "-i",
        tmp_path / "one.wav",
        "-i",
        tmp_path / "two.wav",
        "-filter_complex",
        "[0]apad=pad_dur=1.5[a];[a][1]concat=v=0:a=1,aresample=48000",
        clean,
    )
    report = ffmpeg(
        "-i", clean, "-af", "silencedetect=noise=-50dB:d=0.5", "-f", "null", "-"
    ).stderr
    start = float(re.search(r"silence_start: (\S+)", report)[1])
    stop = float(re.search(r"silence_end: (\S+)", report)[1])
    # The speech is the second audio track, behind noise as loud as its quiet parts.
    video = tmp_path / "talk.mkv"
    ffmpeg(
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=64x36:rate=10",
        "-i",
        clean,
        "-filter_complex",
        "[1]asplit[keep][talk];anoisesrc=r=48000:a=0.03:seed=7[n];"
        "[talk][n]amix=normalize=0:duration=first[noisy]",
        "-map",
        "0:v",
        "-map",
        "[keep]",
        "-map",
        "[noisy]",
        "-shortest",
        "-c:v",
        "libx264",
        "-c:a",
        "flac",
        video,
    )

    found = []
    finder = PauseFinder()
    finder.start(
        PauseFinder.identity(str(video), 1, DEFAULT_VOICE_SENSITIVITY),
        "ffmpeg",
        shutil.which("dpdfnet-enhance"),
        0,
        lambda _f: None,
        lambda _key, levels: found.append(find_pauses(levels, 0.5)),
        lambda message: found.append(message),
    )
    wait_for(lambda: found)

    pauses = found[0]
    assert isinstance(pauses, list), pauses
    # Never into the speech, and close to KEEP from it.
    assert len(pauses) == 1
    assert start < pauses[0]["start"] <= start + KEEP + 0.05
    assert stop - KEEP - 0.05 <= pauses[0]["stop"] < stop


def test_cancel_stops_analysis_and_drops_result(media, tmp_path):
    # A denoiser that never answers keeps the analysis running until cancelled.
    stalled = tmp_path / "stalled-denoiser"
    stalled.write_text("#!/bin/sh\nexec sleep 30\n")
    stalled.chmod(0o755)
    reached = []
    finder = PauseFinder()
    finder.start(
        PauseFinder.identity(str(media["video"]), 0, 3),
        "ffmpeg",
        str(stalled),
        3,
        lambda _f: None,
        lambda *args: reached.append(args),
        lambda message: reached.append(message),
    )
    wait_for(lambda: finder.busy)
    started = time.monotonic()
    finder.cancel()
    finder._thread.join(10)
    assert not finder._thread.is_alive()
    assert time.monotonic() - started < 3
    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)
    assert reached == []


def measure(media, tmp_path, script, sensitivity=3):
    """Run the analysis of the test video with a fake dpdfnet-enhance."""
    denoiser = tmp_path / "dpdfnet-enhance"
    denoiser.write_text("#!/bin/sh\n" + script)
    denoiser.chmod(0o755)
    outcome = []
    PauseFinder().start(
        PauseFinder.identity(str(media["video"]), 0, sensitivity),
        "ffmpeg",
        str(denoiser),
        3,
        lambda _f: None,
        lambda _key, levels: outcome.append(levels),
        lambda message: outcome.append(message),
    )
    wait_for(lambda: outcome)
    return outcome[0]


def test_voice_sensitivity_reaches_denoiser(media, tmp_path):
    args = tmp_path / "args"
    # Records its options and lets the audio through.
    levels = measure(media, tmp_path, f'echo "$@" > "{args}"\nexec cat\n', 5)
    assert len(levels) == pytest.approx(3 / STEP, abs=5)
    assert "--speech-only --voice-sensitivity 5" in args.read_text()


@pytest.mark.parametrize(
    "refusal",
    [
        "dpdfnet-enhance: usage: dpdfnet-enhance [--channels N]",
        'dpdfnet-enhance: unknown argument "--voice-sensitivity"',
    ],
)
def test_old_denoiser_asks_for_update(media, tmp_path, refusal):
    script = f"echo '{refusal}' >&2\nexit 2\n"
    assert measure(media, tmp_path, script) == "Update dpdfnet-native to find pauses."


def _fake_denoiser(tmp_path, monkeypatch, script):
    """dpdfnet-enhance on PATH as ``script``."""
    import os

    folder = tmp_path / "bin"
    folder.mkdir()
    denoiser = folder / "dpdfnet-enhance"
    denoiser.write_text("#!/bin/sh\n" + script)
    denoiser.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_job_pauses_found_on_worker(media, tmp_path, monkeypatch):
    """The first two seconds are muted, then the tone plays: one pause at the
    start, cut back by KEEP from the sound."""
    import threading

    from engine.pauses import pauses_in

    # The analysis hears what the denoiser lets through: here the first
    # 96000 samples (two seconds of 4-byte mono at 48 kHz) are zeroed.
    _fake_denoiser(
        tmp_path,
        monkeypatch,
        "head -c 384000 >/dev/null\nhead -c 384000 /dev/zero\nexec cat\n",
    )
    fractions = []
    pauses = pauses_in(
        str(media["video"]), 1.0, 3, 3.0, threading.Event(), fractions.append
    )
    assert len(pauses) == 1
    assert pauses[0]["start"] == 0.0
    assert pauses[0]["stop"] == pytest.approx(2 - KEEP, abs=0.02)
    assert fractions[-1] == pytest.approx(1.0, abs=0.02)


def test_job_pause_search_stops_on_cancel(media, tmp_path, monkeypatch):
    import threading

    from engine.pauses import pauses_in

    # A denoiser that never answers: no progress comes to notice the cancel.
    _fake_denoiser(tmp_path, monkeypatch, "exec sleep 30\n")
    cancel = threading.Event()
    threading.Timer(0.5, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(OSError):
        pauses_in(str(media["video"]), 1.0, 3, 3.0, cancel, lambda _f: None)
    assert time.monotonic() - started < 5


def test_job_pauses_need_the_denoiser(media, monkeypatch):
    import threading

    from engine import pauses

    monkeypatch.setattr(pauses.shutil, "which", lambda name: None)
    with pytest.raises(OSError, match="dpdfnet-native"):
        pauses.pauses_in(str(media["video"]), 1.0, 3, 3.0, threading.Event(), print)


PAUSE_CUTS = [
    # (segments, duration, pauses, expected), worked out by hand.
    ([], 10.0, [], []),
    ([{"start": 1.0, "end": 4.0}], 10.0, [], [{"start": 1.0, "end": 4.0}]),
    (
        [],
        10.0,
        [{"start": 0.0, "stop": 1.5}, {"start": 4.0, "stop": 6.0}],
        [{"start": 1.5, "end": 4.0}, {"start": 6.0, "end": 10.0}],
    ),
    # Keep mode: a pause across a range's start, one inside, one past its end.
    (
        [{"start": 2.0, "end": 8.0}],
        10.0,
        [
            {"start": 1.0, "stop": 3.0},
            {"start": 4.0, "stop": 5.0},
            {"start": 7.0, "stop": 9.0},
        ],
        [{"start": 3.0, "end": 4.0}, {"start": 5.0, "end": 7.0}],
    ),
    # A sliver of 0.02 s between a range's start and a pause is dropped.
    (
        [{"start": 2.0, "end": 5.0}],
        10.0,
        [{"start": 2.02, "stop": 3.0}],
        [{"start": 3.0, "end": 5.0}],
    ),
    # Remove mode arrives as what is left: two parts, the pause in the second.
    (
        [{"start": 0.0, "end": 2.0}, {"start": 5.0, "end": 10.0}],
        10.0,
        [{"start": 6.0, "stop": 7.5}],
        [
            {"start": 0.0, "end": 2.0},
            {"start": 5.0, "end": 6.0},
            {"start": 7.5, "end": 10.0},
        ],
    ),
    # A pause covering a whole range removes it.
    (
        [{"start": 1.0, "end": 2.0}, {"start": 4.0, "end": 6.0}],
        10.0,
        [{"start": 0.5, "stop": 2.5}],
        [{"start": 4.0, "end": 6.0}],
    ),
]


@pytest.mark.parametrize(("segments", "duration", "pauses", "expected"), PAUSE_CUTS)
def test_pauses_leave_the_kept_parts(segments, duration, pauses, expected):
    from engine.job_options import without_pauses

    assert without_pauses(segments, duration, pauses) == expected


def test_only_pauses_left_is_refused():
    from engine.job_options import without_pauses

    with pytest.raises(ValueError):
        without_pauses(
            [{"start": 1.0, "end": 2.0}], 10.0, [{"start": 0.0, "stop": 3.0}]
        )
    with pytest.raises(ValueError):
        without_pauses([], None, [{"start": 0.0, "stop": 3.0}])
