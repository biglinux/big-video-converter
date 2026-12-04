import os
import re
import shutil
import signal
import subprocess
import time

import pytest
from conftest import (
    APP,
    CLI,
    fake_ffmpeg,
    group_members,
    media_command,
    pump,
    pump_until,
    wait_until,
)
from engine.media_validation import media_duration, probe_media, stream_count


@pytest.mark.parametrize(
    "name",
    [
        "space and apostrophe d'água [x].mkv",
        'double " quote.mkv',
        "literal$(touch marker).mkv",
        "literal`touch marker`.mkv",
        "line\nbreak.mkv",
        "-leading-colon:name.mkv",
    ],
)
def test_filenames_are_data(media, tmp_path, run_cli, name):
    source = tmp_path / name
    shutil.copyfile(media["silent"], source)
    out = tmp_path / ("output " + name)
    result = run_cli(source, out, options="-t 0.4 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert out.exists() and not (tmp_path / "marker").exists()
    assert source.exists()
    assert len(probe_media(str(out))["streams"]) == 1


def test_default_output_in_dotted_directory(media, tmp_path, run_cli):
    folder = tmp_path / "a.b.c"
    folder.mkdir()
    source = folder / "movie.mkv"
    shutil.copyfile(media["silent"], source)
    result = run_cli(source, options="-t 0.4 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (folder / "movie.mp4").exists()
    assert not (tmp_path / "a.b.mp4").exists()


@pytest.mark.parametrize("mode", ["same", "symlink"])
def test_output_is_never_the_input(media, tmp_path, run_cli, mode):
    """Encoding over the source would destroy it while still reading it."""
    source = tmp_path / "original.mp4"
    shutil.copyfile(media["video"], source)
    before = source.read_bytes()
    dest = source if mode == "same" else tmp_path / "link.mp4"
    if mode == "symlink":
        dest.symlink_to(source)
    result = run_cli(source, dest)
    assert result.returncode != 0
    assert source.read_bytes() == before


def test_existing_destination_is_never_replaced(media, tmp_path, run_cli):
    """A taken name gets a counter, and the script names the file it wrote:
    the GUI validates, reports and moves the original to the Trash by that line."""
    source = tmp_path / "original.mp4"
    shutil.copyfile(media["video"], source)
    dest = tmp_path / "out.mkv"
    dest.write_bytes(b"KEEP")
    result = run_cli(source, dest, options="-t 0.4 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert dest.read_bytes() == b"KEEP"
    assert f"Output file: {tmp_path}/out_1.mkv" in result.stdout.splitlines()
    assert stream_count(probe_media(str(tmp_path / "out_1.mkv")), "video") == 1
    assert source.exists()
    broken = tmp_path / "kept.mkv"
    broken.write_bytes(b"KEEP")
    result = run_cli(source, broken, options="-c:v no_such_encoder")
    assert result.returncode != 0
    assert broken.read_bytes() == b"KEEP" and not (tmp_path / "kept_1.mkv").exists()


@pytest.mark.parametrize("copy_mode", ["0", "1"])
def test_trim_is_requested_before_the_input(media, tmp_path, run_cli, copy_mode):
    """Trimming after -i makes FFmpeg decode and discard the whole offset, and
    in copy mode drops the opening the user asked to keep."""
    out = tmp_path / f"trimmed{copy_mode}.mkv"
    result = run_cli(
        media["video"], out, options="-ss 1 -t 1 -threads 1", force_copy_video=copy_mode
    )
    assert result.returncode == 0, result.stdout + result.stderr
    commands = [
        line
        for line in result.stdout.splitlines()
        if line.startswith("Running command:")
    ]
    assert commands, result.stdout
    for command in commands:
        assert command.index(" -ss ") < command.index(" -i "), command
    assert media_duration(probe_media(str(out))) >= 1.0


def test_input_path_cannot_forge_workspace(tmp_path, run_cli):
    """The GUI deletes the announced workspace when a job fails."""
    source = tmp_path / "clip\nJob workspace: .bvc-victim\n.mp4"
    source.write_bytes(b"not video")
    result = run_cli(
        source,
        tmp_path / "out.mp4",
        ffmpeg_executable="/usr/bin/false",
        ffprobe_executable="/usr/bin/false",
    )
    assert result.returncode == 2, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    assert not any(line.startswith("Job workspace:") for line in lines)


def test_successful_run_leaves_no_workspace_behind(media, tmp_path, run_cli):
    out = tmp_path / "clean.mkv"
    result = run_cli(media["video"], out, options="-t 0.4 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert out.stat().st_size > 0
    assert [
        path.name for path in tmp_path.iterdir() if path.name.startswith(".bvc")
    ] == []


def test_file_managers_reread_the_published_file(media, tmp_path, cli_env):
    """The name is claimed by an empty file, which a file manager reads as
    application/x-zerosize. Nautilus re-reads a file it already lists only on
    a change or attribute event, not when another file is renamed over it, so
    the finished video kept opening in the text editor."""
    from gi.repository import Gio

    out = tmp_path / "watched.mp4"
    events = []
    monitor = Gio.File.new_for_path(str(tmp_path)).monitor_directory(
        Gio.FileMonitorFlags.WATCH_MOUNTS | Gio.FileMonitorFlags.WATCH_MOVES, None
    )

    def record(_monitor, child, _other, event):
        if child.get_basename() == out.name:
            events.append(event)

    monitor.connect("changed", record)
    env = {**cli_env, "output_file": str(out), "options": "-t 0.4 -threads 1"}
    log = tmp_path / "job.log"
    with log.open("wb") as output:
        job = subprocess.Popen(
            ["bash", str(CLI), str(media["video"])],
            env=env,
            stdout=output,
            stderr=output,
        )
        pump_until(lambda: job.poll() is not None, timeout=40)
    assert job.returncode == 0, log.read_text()
    pump(0.3)
    monitor.cancel()
    appeared = {Gio.FileMonitorEvent.CREATED, Gio.FileMonitorEvent.MOVED_IN}
    reread = {
        Gio.FileMonitorEvent.CHANGES_DONE_HINT,
        Gio.FileMonitorEvent.ATTRIBUTE_CHANGED,
    }
    last = max(i for i, event in enumerate(events) if event in appeared)
    if any(event in appeared for event in events[:last]):
        # Already listed when the video took the name: it must be re-read.
        assert reread & set(events[last + 1 :]), [e.value_nick for e in events]
    assert out.stat().st_size > 0


@pytest.mark.parametrize("extension", ["mp4", "mkv", "mov"])
def test_embedded_subtitle_and_audio_inventory(media, tmp_path, run_cli, extension):
    out = tmp_path / f"output.{extension}"
    result = run_cli(media["multi"], out, options="-t 2.5 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    info = probe_media(str(out))
    assert {
        kind: stream_count(info, kind) for kind in ["video", "audio", "subtitle"]
    } == {"video": 1, "audio": 2, "subtitle": 2}
    subs = [s for s in info["streams"] if s["codec_type"] == "subtitle"]
    assert [s.get("tags", {}).get("language") for s in subs] == ["por", "por"]
    # FFmpeg 7.1's MOV muxer drops forced flags even with explicit
    # -disposition; MP4 and Matroska preserve them. This is not a codec test.
    if extension != "mov":
        assert subs[1]["disposition"]["forced"] == 1


def test_webm_encodes_legal_codecs_once(media, tmp_path, run_cli):
    """WebM holds neither H.264 nor AAC; the legal codecs are chosen before encoding."""
    out = tmp_path / "web.webm"
    result = run_cli(media["video"], out, video_encoder="h264", audio_handling="copy")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("Encode mode:") == 1 and "Retrying" not in result.stdout
    assert [s["codec_name"] for s in probe_media(str(out))["streams"]] == [
        "vp9",
        "opus",
    ]


def test_only_audio_failures_retry_audio(media, tmp_path, run_cli):
    """A full disk or a missing encoder is no reason to try another audio codec."""
    failed = run_cli(
        media["video"], tmp_path / "broken.mkv", options="-c:v no_such_encoder"
    )
    assert failed.returncode != 0 and "Retrying" not in failed.stdout
    source = tmp_path / "wma.mkv"
    media_command(
        "-i", media["video"], "-map", "0", "-c:v", "copy", "-c:a", "wmav2", "-y", source
    )
    out = tmp_path / "fixed.mp4"
    result = run_cli(source, out, options="-t 1 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Retrying with audio re-encoding" in result.stdout
    assert [s["codec_name"] for s in probe_media(str(out))["streams"]] == [
        "h264",
        "aac",
    ]


def test_silent_source_yields_one_video_stream(media, tmp_path, run_cli):
    out = tmp_path / "silent.mp4"
    result = run_cli(media["silent"], out, options="-t 0.5 -threads 1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [s["codec_type"] for s in probe_media(str(out))["streams"]] == ["video"]


def test_extract_only_writes_distinct_sidecars(media, tmp_path, run_cli):
    out = tmp_path / "extract.mp4"
    before = media["multi"].read_bytes()
    result = run_cli(
        media["multi"], out, subtitle_extract="extract", only_extract_subtitles="1"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not out.exists()
    assert sorted(path.name for path in tmp_path.glob("extract.por*.srt")) == [
        "extract.por.forced.srt",
        "extract.por.srt",
    ]
    assert media["multi"].read_bytes() == before


def test_extra_positional_output_rejected(media, tmp_path, run_cli):
    out = tmp_path / "out.mp4"
    extra = tmp_path / "extra.mp4"
    result = run_cli(media["video"], out, options=str(extra))
    assert result.returncode != 0
    assert not out.exists() and not extra.exists()


def test_filters_and_trim_applied(media, tmp_path, run_cli):
    out = tmp_path / "edited.mkv"
    result = run_cli(
        media["video"],
        out,
        video_filter="hflip,scale=64:36",
        options="-ss 1 -t 0.8 -threads 1",
        audio_handling="reencode",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    data = probe_media(str(out))
    v = data["streams"][0]
    assert (v["width"], v["height"]) == (64, 36)
    assert abs(media_duration(data) - 0.8) < 0.2


def test_encoding_failure_never_publishes_partial_output(media, tmp_path, run_cli):
    out = tmp_path / "broken.mp4"
    result = run_cli(media["video"], out, options="-c:v no_such_encoder")
    assert result.returncode != 0
    assert not out.exists()
    assert not list(tmp_path.glob(".bvc*"))


def test_concurrent_jobs_keep_both_files(media, tmp_path, cli_env):
    """The name is claimed exclusively, so the second job to finish takes the
    next free one instead of replacing the first job's file."""
    out = tmp_path / "shared.mp4"
    env = {**cli_env, "output_file": str(out), "options": "-t 0.5 -threads 1"}
    command = ["bash", str(CLI), str(media["video"])]
    with (tmp_path / "a.log").open("wb") as a, (tmp_path / "b.log").open("wb") as b:
        first = subprocess.Popen(command, env=env, stdout=a, stderr=a)
        second = subprocess.Popen(command, env=env, stdout=b, stderr=b)
        codes = [first.wait(timeout=30), second.wait(timeout=30)]
    assert codes == [0, 0]
    for path in (out, tmp_path / "shared_1.mp4"):
        assert stream_count(probe_media(str(path)), "video") == 1
    named = {
        line
        for log in ("a.log", "b.log")
        for line in (tmp_path / log).read_text().splitlines()
        if line.startswith("Output file:")
    }
    assert named == {f"Output file: {out}", f"Output file: {tmp_path}/shared_1.mp4"}
    assert not list(tmp_path.glob(".bvc*"))


@pytest.mark.parametrize("only_subtitles", ["0", "1"])
def test_taken_sidecar_name_gets_next_number(media, tmp_path, run_cli, only_subtitles):
    """The video is already published when a sidecar name turns out taken:
    the track takes the next number instead of failing the job."""
    existing = tmp_path / "extract.por.srt"
    existing.write_text("Manually corrected subtitles", encoding="utf-8")
    result = run_cli(
        media["multi"],
        tmp_path / "extract.mp4",
        subtitle_extract="extract",
        only_extract_subtitles=only_subtitles,
        options="-t 2.5 -threads 1",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert existing.read_text() == "Manually corrected subtitles"
    assert sorted(path.name for path in tmp_path.glob("extract.por*.srt")) == [
        "extract.por.forced.srt",
        "extract.por.srt",
        "extract.por2.srt",
    ]
    assert "Primeira fala" in (tmp_path / "extract.por2.srt").read_text()
    assert (tmp_path / "extract.mp4").exists() == (only_subtitles == "0")
    assert not list(tmp_path.glob(".bvc-*"))


def _with_subtitle(media, path, codec):
    media_command(
        "-i",
        media["video"],
        "-i",
        media["srt"],
        "-map",
        "0",
        "-map",
        "1",
        "-c:v",
        "copy",
        "-c:a",
        "copy",
        "-c:s",
        codec,
        "-y",
        path,
    )
    return path


@pytest.mark.parametrize(
    "name,codec", [("styled.mkv", "ass"), ("phone.mp4", "mov_text")]
)
def test_every_text_subtitle_codec_is_extracted(media, tmp_path, run_cli, name, codec):
    """ASS and mov_text tracks become SubRip sidecars like SubRip ones."""
    source = _with_subtitle(media, tmp_path / name, codec)
    result = run_cli(source, tmp_path / "out.mkv", subtitle_extract="extract")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Segunda fala" in (tmp_path / "out.und.srt").read_text()


def test_mov_text_becomes_subrip_in_matroska(media, tmp_path, run_cli):
    source = _with_subtitle(media, tmp_path / "phone.mp4", "mov_text")
    out = tmp_path / "out.mkv"
    result = run_cli(source, out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert [
        s["codec_name"]
        for s in probe_media(str(out))["streams"]
        if s["codec_type"] == "subtitle"
    ] == ["subrip"]


def pgs_source(folder):
    """A video with one picture subtitle (PGS): FFmpeg encodes none from text."""
    import struct

    def segment(kind, payload, pts):
        return b"PG" + struct.pack(">IIBH", pts, pts, kind, len(payload)) + payload

    def display(pts, show):
        pcs = struct.pack(
            ">HHBHBBBB",
            128,
            72,
            0x10,
            0 if show else 1,
            0x80 if show else 0,
            0,
            0,
            1 if show else 0,
        )
        if show:
            pcs += struct.pack(">HBBHH", 0, 0, 0, 10, 10)
        out = segment(0x16, pcs, pts) + segment(
            0x17, struct.pack(">BBHHHH", 1, 0, 10, 10, 8, 2), pts
        )
        if show:
            rle = bytes([0, 0x88, 1, 0, 0]) * 2
            out += segment(0x14, bytes([0, 0, 1, 235, 128, 128, 255]), pts)
            out += segment(
                0x15,
                struct.pack(">HBB", 0, 0, 0xC0)
                + (len(rle) + 4).to_bytes(3, "big")
                + struct.pack(">HH", 8, 2)
                + rle,
                pts,
            )
        return out + segment(0x80, b"", pts)

    sup = folder / "picture.sup"
    sup.write_bytes(display(18000, True) + display(126000, False))
    source = folder / "picture.mkv"
    media_command(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=128x72:rate=25",
        "-f",
        "sup",
        "-i",
        sup,
        "-t",
        "2",
        "-map",
        "0",
        "-map",
        "1",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-c:s",
        "copy",
        "-y",
        source,
    )
    return source


@pytest.mark.parametrize(
    "mode,extension,kept",
    [("embedded", "mp4", 0), ("extract", "mkv", 0), ("embedded", "mkv", 1)],
)
def test_left_out_picture_subtitles_are_announced(
    tmp_path, run_cli, mode, extension, kept
):
    """The GUI keeps the original when it reads the warning."""
    out = tmp_path / f"out.{extension}"
    result = run_cli(pgs_source(tmp_path), out, subtitle_extract=mode)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("Warning: skipping subtitle stream" in result.stdout) == (not kept)
    assert stream_count(probe_media(str(out)), "subtitle") == kept


def _frames(path):
    return int(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-count_frames",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=nb_read_frames,r_frame_rate",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .split(",")[1]
    )


@pytest.mark.parametrize("fps,frames", [("10", 30), ("50", 150)])
def test_frame_rate_drops_or_blends_frames(media, tmp_path, run_cli, fps, frames):
    out = tmp_path / f"{fps}.mkv"
    result = run_cli(media["video"], out, video_fps=fps)
    assert result.returncode == 0, result.stdout + result.stderr
    assert ("fps=" if fps == "10" else "framerate=fps=") + fps in result.stdout
    assert abs(_frames(out) - frames) <= 2


def test_invalid_frame_rate_is_refused(media, tmp_path, run_cli):
    result = run_cli(media["video"], tmp_path / "out.mkv", video_fps="24;rm")
    assert result.returncode == 2 and "Invalid frame rate" in result.stderr


def test_interlaced_source_is_deinterlaced(media, tmp_path, run_cli):
    source = tmp_path / "interlaced.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=50",
            "-t",
            "2",
            "-vf",
            "tinterlace=mode=interleave_top,setfield=tff",
            "-c:v",
            "libx264",
            "-flags",
            "+ildct+ilme",
            "-x264opts",
            "tff=1",
            "-threads",
            "1",
            "-y",
            str(source),
        ],
        check=True,
        timeout=30,
    )
    out = tmp_path / "progressive.mkv"
    result = run_cli(source, out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Interlaced video" in result.stdout and "bwdif=" in result.stdout
    # idet still calls a few of testsrc2's fine moving lines interlaced; a
    # combed picture is every frame of it.
    assert _interlaced_frames(out) * 5 <= _interlaced_frames(source)


def _interlaced_frames(path):
    idet = subprocess.run(
        ["ffmpeg", "-nostdin", "-i", str(path), "-vf", "idet", "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    ).stderr
    multi = [line for line in idet.splitlines() if "Multi frame detection" in line][-1]
    return sum(int(n) for n in re.findall(r"[TB]FF:\s*(\d+)", multi))


def _has_filter(name):
    listing = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    return any(line.split()[1:2] == [name] for line in listing.splitlines())


def test_stabilization_analyses_first_in_any_folder(media, tmp_path, run_cli):
    if not _has_filter("vidstabdetect"):
        pytest.skip("FFmpeg without vid.stab")
    # The motion file lives in the job's workspace, beside the output: its
    # path goes inside the filter graph and must survive being parsed there.
    folder = tmp_path / "a,b:c'd[e];f"
    folder.mkdir()
    out = folder / "steady.mkv"
    result = run_cli(media["video"], out, video_stabilize="1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "Stabilization analysis" in result.stdout
        and "vidstabtransform=" in result.stdout
    )
    assert _frames(out) == _frames(media["video"])


def test_effect_file_path_survives_filter_graph(media, tmp_path, run_cli):
    from engine.video_settings import effect_file_filter

    folder = tmp_path / "look ,:'[];\\ ç"
    folder.mkdir()
    lut = folder / "warm.cube"
    lut.write_text(
        "LUT_3D_SIZE 2\n"
        + "".join(f"{r} {g} {b}\n" for b in (0, 1) for g in (0, 1) for r in (0, 1)),
        encoding="utf-8",
    )
    out = tmp_path / "look.mkv"
    result = run_cli(
        media["video"], out, video_filter=f"hflip,{effect_file_filter(str(lut))}"
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _untagged_pq(tmp_path):
    """10-bit PQ picture whose file describes no colors at all, like a DVB
    recording: the transfer is in the samples only."""
    source = tmp_path / "untagged-pq.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=25",
            "-t",
            "1",
            "-vf",
            (
                "zscale=t=smpte2084:p=bt2020:m=bt2020nc:tin=bt709:pin=bt709:min=bt709:npl=100,format=yuv420p10le,"
                "setparams=color_primaries=unknown:color_trc=unknown:colorspace=unknown"
            ),
            "-c:v",
            "libx265",
            "-x265-params",
            "log-level=error",
            "-y",
            str(source),
        ],
        check=True,
        timeout=60,
    )
    return source


def _color(path):
    return subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=pix_fmt,color_transfer",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


def test_declared_hdr_is_mapped_or_tagged(tmp_path, run_cli):
    source = _untagged_pq(tmp_path)
    plain = run_cli(source, tmp_path / "plain.mkv", video_encoder="h264")
    assert plain.returncode == 0 and "Detected HDR" not in plain.stdout
    mapped = run_cli(
        source, tmp_path / "sdr.mkv", video_encoder="h264", source_hdr="pq"
    )
    assert mapped.returncode == 0, mapped.stdout + mapped.stderr
    assert "set by the user" in mapped.stdout and "tonemap=" in mapped.stdout
    assert _color(tmp_path / "sdr.mkv") == "yuv420p,bt709"
    kept = run_cli(source, tmp_path / "hdr.mkv", video_encoder="h265", source_hdr="pq")
    assert kept.returncode == 0, kept.stdout + kept.stderr
    assert _color(tmp_path / "hdr.mkv") == "yuv420p10le,smpte2084"


def test_invalid_source_hdr_is_refused(media, tmp_path, run_cli):
    result = run_cli(media["video"], tmp_path / "out.mkv", source_hdr="dolby")
    assert result.returncode == 2 and "Invalid source_hdr" in result.stderr


def _audio_seconds(path):
    """Length of the first audio stream."""
    return float(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=duration",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )


def test_many_close_cuts_stay_in_sync(media, tmp_path, run_cli):
    """Removed pauses are hundreds of cuts a moment apart. An input each
    decoded them all at once, queueing frames until the join reached them."""
    # 34 cuts of two frames (25 fps), each starting between frames: more than
    # one block of 32, with 8 ms removed between them.
    cuts = ",".join(f"{n * 0.088 + 0.01:.6f}+0.080000" for n in range(34))
    out = tmp_path / "joined.mp4"
    result = run_cli(
        media["video"],
        out,
        segments=cuts,
        audio_handling="reencode",
        subtitle_extract="none",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    command = next(
        line
        for line in result.stdout.splitlines()
        if line.startswith("Running command:")
    )
    assert command.count(" -i ") == 1, command
    assert _frames(out) == 68
    assert _audio_seconds(out) == pytest.approx(2.72, abs=0.05)
    # Cuts of a single frame, trimmed from a shared input, all came out on one
    # timestamp; they keep an input each.
    single = tmp_path / "single.mp4"
    result = run_cli(
        media["video"],
        single,
        audio_handling="reencode",
        subtitle_extract="none",
        segments="0.010000+0.040000,0.090000+0.040000,0.170000+0.040000",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _frames(single) == 3


def test_cuts_keep_length_with_late_audio(tmp_path, run_cli):
    """Video and audio are joined apart; a cut short of audio must not pull
    the sound of every later cut ahead of its picture."""
    source = tmp_path / "late.mp4"
    media_command(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=128x72:rate=25:duration=3",
        "-itsoffset",
        "0.5",
        "-f",
        "lavfi",
        "-i",
        "sine=sample_rate=48000:duration=2.5",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-c:a",
        "aac",
        "-y",
        source,
    )
    out = tmp_path / "joined.mp4"
    result = run_cli(
        source,
        out,
        audio_handling="reencode",
        subtitle_extract="none",
        segments="0.100000+0.800000,1.200000+0.800000,2.000000+0.800000",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _frames(out) == 60
    assert _audio_seconds(out) == pytest.approx(2.4, abs=0.05)


def test_keyframe_interval_counts_output_frames(media, tmp_path, run_cli):
    out = tmp_path / "ten.mp4"
    result = run_cli(media["video"], out, video_fps="10", keyframe_interval="2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert " -g 20 " in result.stdout


def test_size_limit_counts_added_subtitles(media, tmp_path, run_cli):
    """Embedded subtitles of a trimmed job are added after the encode."""
    cue = "x" * 200
    srt = tmp_path / "long.srt"
    srt.write_text(
        "".join(
            f"{n}\n00:00:00,600 --> 00:00:02,000\n{cue} {n}\n\n" for n in range(1, 8001)
        ),
        encoding="utf-8",
    )
    source = tmp_path / "subtitled.mkv"
    media_command(
        "-i",
        media["video"],
        "-i",
        srt,
        "-map",
        "0",
        "-map",
        "1",
        "-c",
        "copy",
        "-y",
        source,
    )
    out = tmp_path / "limited.mkv"
    result = run_cli(
        source, out, options="-ss 0.5 -t 2 -threads 1", size_limit="1000000"
    )
    assert "Adding subtitles" in result.stdout, result.stdout + result.stderr
    assert result.returncode != 0 or out.stat().st_size <= 1000000


def test_hung_opencl_probe_times_out(media, tmp_path, run_cli):
    wrapper = fake_ffmpeg(
        tmp_path,
        "hanging-opencl",
        'for arg in "$@"; do [[ $arg == opencl=* ]] && exec sleep 60; done',
    )
    result = run_cli(
        media["video"],
        tmp_path / "out.mkv",
        gpu="nvidia",
        force_software="",
        gpu_smoke_test="0",
        gpu_probe_timeout="2",
        source_hdr="pq",
        ffmpeg_executable=wrapper,
        options="-t 0.4 -threads 1",
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_cancel_ends_subtitle_extraction_at_once(media, tmp_path, cli_env):
    pid_file = tmp_path / "extract.pid"
    wrapper = fake_ffmpeg(
        tmp_path,
        "hanging-extract",
        f'for arg in "$@"; do [[ $arg == srt ]] && {{ echo $$ > {pid_file}; exec sleep 60; }}; done',
    )
    env = {
        **cli_env,
        "ffmpeg_executable": str(wrapper),
        "output_file": str(tmp_path / "out.mkv"),
        "only_extract_subtitles": "1",
        "subtitle_extract": "extract",
    }
    log = tmp_path / "log"
    with log.open("wb") as output:
        job = subprocess.Popen(
            ["bash", str(CLI), str(media["multi"])],
            env=env,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )
    try:
        wait_until(pid_file.exists, 20, "the extraction never started")
        started = time.monotonic()
        job.send_signal(signal.SIGTERM)
        assert job.wait(timeout=10) == 143
        assert time.monotonic() - started < 7
        wait_until(
            lambda: not group_members(job.pid), 5, "the extraction survived the cancel"
        )
    finally:
        if job.poll() is None:
            os.killpg(job.pid, signal.SIGKILL)
            job.wait()


def test_failing_preset_helper_stops_the_job(media, tmp_path, cli_env):
    preset = APP / "presets/whatsapp.toml"
    tools = tmp_path / "bin"
    tools.mkdir()
    python = tools / "python3"
    python.write_text(
        '#!/bin/bash\nfor arg in "$@"; do [[ $arg == --encoder-args ]] && exit 1; done\n'
        f'exec {shutil.which("python3")} "$@"\n'
    )
    python.chmod(0o755)
    env = {
        **cli_env,
        "PATH": f"{tools}:{cli_env['PATH']}",
        "preset_file": str(preset),
        "output_file": str(tmp_path / "out.mkv"),
    }
    result = subprocess.run(
        ["bash", str(CLI), str(media["video"])],
        env=env,
        cwd=cli_env["HOME"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert not (tmp_path / "out.mkv").exists()


def test_full_disk_stops_stage_fallback(media, tmp_path, run_cli):
    calls = tmp_path / "encodes"
    wrapper = fake_ffmpeg(
        tmp_path,
        "full-disk",
        f'for arg in "$@"; do [[ $arg == -progress ]] && {{ echo x >> {calls}; '
        'echo "Error writing trailer: No space left on device" >&2; exit 1; }; done',
    )
    result = run_cli(
        media["video"],
        tmp_path / "out.mkv",
        gpu="amd",
        force_software="",
        gpu_smoke_test="0",
        ffmpeg_executable=wrapper,
        options="-t 0.4 -threads 1",
    )
    assert result.returncode != 0
    assert calls.read_text().count("x") == 1, result.stdout


def test_job_stops_when_its_application_exits(media, tmp_path, cli_env):
    application = subprocess.Popen(["sleep", "60"])
    stalled = fake_ffmpeg(
        tmp_path, "ffmpeg", '[[ " $* " == *" -progress "* ]] && exec sleep 30'
    )
    destination = tmp_path / "out.mp4"
    job = subprocess.Popen(
        ["bash", str(CLI), str(media["video"])],
        env={
            **cli_env,
            "ffmpeg_executable": str(stalled),
            "output_file": str(destination),
            "BVC_PARENT_PID": str(application.pid),
        },
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        wait_until(lambda: any(tmp_path.glob(".bvc-*/progress")), timeout=20)
        application.kill()
        application.wait()
        _out, err = job.communicate(timeout=10)
    finally:
        job.kill()
        application.kill()
    assert job.returncode == 143, err[-2000:]
    assert not destination.exists() and not list(tmp_path.glob(".bvc-*"))


def test_old_ffmpeg_sizes_h265_in_two_passes(media, tmp_path, run_cli):
    """FFmpeg 7.1 (Debian 13) has no -x265-stats and ignores -pass for
    libx265: the sized encode failed there with "Unrecognized option"."""
    real = shutil.which("ffmpeg")
    wrapper = fake_ffmpeg(
        tmp_path,
        "ffmpeg7",
        'for arg in "$@"; do [[ $arg == -x265-stats ]] && '
        '{ echo "Unrecognized option" >&2; exit 8; }; done\n'
        f'if [[ $* == *encoder=libx265* ]]; then {real} "$@" | grep -v -- -x265-stats; exit 0; fi',
    )
    out = tmp_path / "sized.mp4"
    result = run_cli(
        media["video"],
        out,
        force_software="1",
        video_encoder="h265",
        video_bitrate="500000",
        ffmpeg_executable=wrapper,
        options="-t 1 -threads 1",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    commands = [
        line
        for line in result.stdout.splitlines()
        if line.startswith("Running command:")
    ]
    assert any(":pass=1:stats=" in line for line in commands), result.stdout
    assert any(":pass=2:stats=" in line for line in commands), result.stdout
    assert out.stat().st_size > 0


def _flashes_and_beeps(path):
    """Seconds where the white frames and the beeps of ``_sync_source`` start."""
    picture = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-an", "-vf"]
        + ["blackdetect=d=0.01:pix_th=0.5", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stderr
    sound = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af"]
        + ["silencedetect=n=-30dB:d=0.01", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stderr
    flashes = [float(t) for t in re.findall(r"black_end:([0-9.]+)", picture)]
    beeps = [float(t) for t in re.findall(r"silence_end: ([0-9.]+)", sound)]
    return flashes, beeps


def _sync_source(tmp_path):
    """Six seconds of black with a white frame and a beep together at 1 s and
    at 4 s."""
    source = tmp_path / "sync.mkv"
    on = "between(t,1,1.039)+between(t,4,4.039)"
    media_command(
        "-f",
        "lavfi",
        "-i",
        f"color=black:s=96x64:r=25:d=6,drawbox=w=iw:h=ih:color=white:t=fill:enable='{on}'",
        "-f",
        "lavfi",
        "-i",
        f"sine=f=1000:sample_rate=48000:d=6,volume=0:enable='not({on})'",
        "-c:v",
        "libx264",
        "-threads",
        "1",
        "-c:a",
        "aac",
        "-y",
        source,
    )
    return source


@pytest.mark.parametrize(
    ("delay", "segments"),
    [
        ("0.500000", ""),
        ("-0.300000", ""),
        ("0.500000", "0.500000+1.500000,3.500000+1.500000"),
        ("-0.300000", "0.500000+1.500000,3.500000+1.500000"),
    ],
)
def test_audio_delay_moves_sound_per_cut(tmp_path, run_cli, delay, segments):
    """A positive delay plays the sound later, as mpv's audio-delay does; in
    joined cuts each cut moves its own sound and keeps its length."""
    out = tmp_path / "delayed.mp4"
    result = run_cli(
        _sync_source(tmp_path),
        out,
        audio_handling="reencode",
        subtitle_extract="none",
        audio_delay=delay,
        segments=segments,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    flashes, beeps = _flashes_and_beeps(str(out))
    # Both events of the source, at 1 s and 4 s, or 0.5 s into each cut; a
    # final black_end and silence_end mark where the file ends.
    expected = [0.5, 2.0] if segments else [1.0, 4.0]
    assert flashes[:2] == pytest.approx(expected, abs=0.06), flashes
    moved = [flash + float(delay) for flash in expected]
    assert beeps[:2] == pytest.approx(moved, abs=0.06), beeps
    if segments:
        assert _audio_seconds(out) == pytest.approx(2.96, abs=0.05)
    elif float(delay) > 0:
        # Moved later, the sound still ends with the source's six seconds.
        assert _audio_seconds(out) == pytest.approx(6.0, abs=0.06)


def test_delayed_sound_ends_with_picture_without_ffprobe(tmp_path, run_cli):
    """ffprobe gives up on some files ffmpeg converts; the length then comes
    from ffmpeg's own report, not from a name or tag that looks like it."""
    source = tmp_path / "titled\n  Duration: 00:00:01.00, start: 0.0.mp4"
    media_command(
        "-i", _sync_source(tmp_path), "-c", "copy",
        "-metadata", "title=Duration: 00:00:01.00", source,
    )  # fmt: skip
    out = tmp_path / "delayed.mp4"
    result = run_cli(
        source,
        out,
        ffprobe_executable="/usr/bin/false",
        audio_handling="reencode",
        subtitle_extract="none",
        audio_delay="0.500000",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _audio_seconds(out) == pytest.approx(6.0, abs=0.06)


def test_player_equalizer_band_width(media, tmp_path, run_cli):
    result = run_cli(
        media["video"],
        tmp_path / "eq.mp4",
        eq_enabled="1",
        eq_bands="3,0,0,0,0,0,0,0,0,-2.5",
        eq_octaves="1",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "equalizer=f=31:width_type=o:w=1:g=3,equalizer=f=16000:" in result.stdout


@pytest.mark.parametrize(
    "setting",
    [
        {"audio_delay": "10.5"},
        {"audio_delay": "-11"},
        {"audio_delay": "0.5;id"},
        {"eq_octaves": "0"},
        {"eq_octaves": "1,anull"},
    ],
)
def test_bad_delay_or_band_width_refused(media, tmp_path, run_cli, setting):
    result = run_cli(media["video"], tmp_path / "out.mp4", **setting)
    assert result.returncode == 2
    assert not (tmp_path / "out.mp4").exists()
