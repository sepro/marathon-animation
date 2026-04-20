# Marathon Visualization

Animate a marathon field on a light-grayscale basemap. Each finisher is a
dot that moves at their measured pace (piecewise-linear, derived from the
5k/10k/21.1k/30k/40k/finish splits). Dot colour encodes each runner's rank
within the field — green for the leaders, red for the stragglers, gold in
the middle — with saturation growing as the field fans out.

## Project layout

```
.
├── Dockerfile              # Python 3.12 + ffmpeg + Node 22 + Claude Code
├── .devcontainer/
│   └── devcontainer.json   # VS Code devcontainer config
├── requirements.txt
├── data/                   # (not tracked) put your GPX + results JSON here
└── src/
    ├── gpx_track.py        # GPX → track with cumulative distance lookup
    ├── participants.py     # Results JSON → filtered piecewise-speed model
    ├── animation.py        # Matplotlib + contextily rendering
    └── main.py             # CLI entry point
```

## Running

From inside the devcontainer (or any environment with the requirements installed):

```bash
python src/main.py \
    --gpx    data/Leuven_2026/Leuven-Marathon-2026-Marathon.gpx \
    --results data/Leuven_2026/LIVE3_anonymised.json \
    --output output/Leuven_marathon_2026.mp4 \
    --duration 60 \
    --fps 30
```

MP4 output needs `ffmpeg` (already installed in the container). For a `.gif`
output just change the extension — matplotlib will switch to the Pillow
writer automatically.

### CLI flags

| flag | default | purpose |
| ---- | ------- | ------- |
| `--gpx` | required | path to the GPX course file |
| `--results` | required | path to the live-results JSON |
| `--output` | `output/marathon.mp4` | output video path (`.mp4` or `.gif`) |
| `--duration` | `60` | video length in seconds |
| `--fps` | `30` | frames per second |
| `--dot-size` | `8.0` | scatter-point size (points²) |
| `--dot-alpha` | `0.5` | base dot opacity; lower values reveal overplotting density and let the basemap show through |
| `--finished-fade` | `180.0` | race-seconds over which finishers fade out (`0` = hide instantly) |
| `--position-jitter` | `15.0` | per-runner fixed offset radius in metres applied every frame; prevents dots from piling up on the track line |

If the entire race is short and runners are crossing the line rapidly,
reduce `--finished-fade` so the late-race view doesn't accumulate too
many fading ghosts.

### Filtering rules

Runners are included only if **all** of the following hold:
- the `location` field is `Finish-` (so DNFs and DQs are dropped),
- all five intermediate splits (5 km, 10 km, 21.1 km, 30 km, 40 km) parse
  as `H:MM:SS`,
- the netto (chip) finish time parses,
- the checkpoint times are strictly increasing (guards against chip-read
  glitches that would create zero- or negative-duration segments).

With the supplied `LIVE3_anonymised.json` this keeps roughly 2 633 of 3 260 rows.

### Data & GDPR

The raw `LIVE3.json` scraped from the live-results widget contains runner
names and bib numbers and is therefore *not* committed to the repository
(see `.gitignore`). The repo ships `LIVE3_anonymised.json` instead: names
are replaced with `Runner N` and bibs are renumbered sequentially. All
split/finish times, nationality flags, gender and age-category fields are
retained unchanged so the visualisation is identical.

### Colour design

The literal "colour by leader-to-tail gap" reading of the brief has a
problem: that gap grows monotonically, so colours would saturate to the
extremes within minutes and stay there. Instead:

- Each runner's **final finish rank** is computed once before rendering
  and mapped to a fixed colour on a red → gold → green colormap. The
  colour never shifts because someone else crosses the line.
- The **overall saturation** — how far each dot has moved from neutral
  gold toward its final colour — is driven by the standard deviation of
  still-racing runners' distances. Early on, everyone is bunched and all
  dots sit near gold; as the field stretches out, colours pull toward
  their fixed rank-based targets.

Both knobs live in `src/animation.py` (`_RUNNER_CMAP`,
`_FULL_SATURATION_STD_M`) if you want to tweak them.

## Devcontainer

Open the folder in VS Code with the "Dev Containers" extension installed
and pick **Reopen in Container**. The image brings Python, ffmpeg, Node,
and the `claude` CLI, so you can drop into a terminal and run `claude`
to continue the project.

Authenticate once with `claude`; credentials are persisted in a named
Docker volume (`claude-code-config`) so rebuilding the image doesn't
log you out.
