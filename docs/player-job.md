# The job a player hands over

BigVideoPlayer edits a video and Big Video Converter makes the file. Save in the
player writes one job file and starts:

```sh
big-video-converter-gui --job PATH
```

A running converter receives the job through its primary instance, and the
command exits 0 once the job is queued and 2 when it is refused. With no
converter running, the command becomes the converter: it stays open with its
window and exits when that window closes, with 2 if the job was refused. Either
way a refusal shows the converter's error dialog, the immediate signal, since a
player starts it detached.

The player writes the file under `$XDG_STATE_HOME/big-video-converter/jobs/`
(`~/.local/state` without the variable), mode 0600, published by rename. The
converter reads it once and deletes it after queuing the job.

## Format

UTF-8 JSON, one object. Unknown keys are refused, so a field the converter does
not know never passes unnoticed.

```json
{
  "version": 1,
  "source": {"path": "/home/ana/Vídeos/festa.mkv", "size": 104857600, "duration": 312.4},
  "ranges": [{"start": 5.0, "end": 20.5}],
  "ranges_mode": "keep",
  "adjust": {
    "source_colors": "pq",
    "picture": {"brightness": 10, "contrast": -5, "saturation": 35, "gamma": 0, "hue": 0},
    "temperature": 5800,
    "crop": {"x": 0, "y": 140, "width": 1920, "height": 800},
    "rotation": 90,
    "flip_h": false,
    "flip_v": true,
    "effects": [{"id": "blur", "level": 5.0}, {"id": "monochrome"}],
    "equalizer": [3, 2, 0, 0, 0, 0, 0, 1, 2, 3],
    "audio_delay": 0.25,
    "stabilize": true,
    "remove_pauses": {"min_pause": 1.0, "sensitivity": 3}
  }
}
```

| Field | Meaning |
|---|---|
| `version` | `1`. Any other value is refused with "update the converter". |
| `source.path` | Absolute path of a regular local file. |
| `source.size` | Its size in bytes when the player saved; a different size refuses the job, since the marks were made on another file. |
| `source.duration` | Seconds; every range lies inside it. |
| `ranges` | The parts marked, in seconds, sorted, not overlapping, `start < end`. Empty: the whole video. |
| `ranges_mode` | `keep` saves the parts; `remove` saves what lies outside them. |
| `adjust` | Every key optional; a missing key leaves that part of the picture or sound as it is. |

### `adjust`

| Key | Values | Applied as |
|---|---|---|
| `source_colors` | `pq`, `hlg`, `sdr` | The colors of a file that does not describe them, as `--source-hdr` reads them. |
| `picture.brightness`, `contrast`, `saturation`, `gamma`, `hue` | Integers from -100 to 100, 0 unchanged | mpv's video equalizer, whose values the player shows: brightness and contrast ±1, saturation 0 to 2, gamma `8^(v/100)`, hue ±180°. |
| `temperature` | Kelvin from 1000 to 40000 | `colortemperature`. |
| `crop` | Rectangle in source pixels, inside the frame | `crop`, as mpv's `video-crop`. |
| `rotation` | 0, 90, 180, 270, clockwise | `transpose` or a half turn. |
| `flip_h`, `flip_v` | Booleans | `hflip`, `vflip`. |
| `effects` | List of `{"id", "level"}` in the order the player applies them | The table below; an unknown id or a level outside its range is refused. |
| `equalizer` | Ten gains in dB from -12 to 12, for 31 Hz to 16 kHz | The players' ten-band equalizer, on this file alone. |
| `audio_delay` | Seconds from -10 to 10; positive plays the sound later | Shifts the sound against the picture. |
| `stabilize` | Boolean | The converter's two-pass stabilization. |
| `remove_pauses` | `min_pause`: 0.5, 1.0 or 2.0 s; `sensitivity`: 1 to 5 | Finds the pauses as the converter's Find Pauses does and removes them from what the ranges keep. |

Effects are named, never given as filter text, so a job cannot reach a file or
a device through a filter.

| `id` | `level` | Filter |
|---|---|---|
| `monochrome` | none | `monochrome` |
| `vignette` | none | `vignette` |
| `vintage`, `cross_process`, `color_negative` | none | `curves=preset=ID` |
| `mosaic` | block size 4 to 64 | `pixelize=width=L:height=L` |
| `blur` | sigma 1 to 20 | `gblur=sigma=L` |
| `motion_trail` | decay 0.80 to 0.99 | `lagfun=decay=L` |
| `reduce_grain` | strength 1 to 8 | `hqdn3d=luma_spatial=L:chroma_spatial=0.75L:luma_tmp=0.5L` |
| `sharpness` | 10 to 100 | `cas=strength=L/100` |
| `smooth_gradients` | none | `deband` |

The video filters run in mpv's order, so the file looks as the player showed
it: effects, temperature and flip (the player's filter chain), then crop, then
picture, then rotation.
