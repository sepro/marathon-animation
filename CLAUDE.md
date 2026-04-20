# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`marathon-viz` animates marathon race progress on a map — ~2,600 finishers rendered as colored dots moving along the course at their measured pace. Colors encode rank (green=fast, red=slow, gold=middle); saturation reflects field spread.

## Running the Tool

```bash
python src/main.py \
    --gpx data/Leuven_2026/Leuven-Marathon-2026-Marathon.gpx \
    --results data/Leuven_2026/LIVE3_anonymised.json \
    --output output/Leuven_marathon_2026.mp4 \
    --duration 60 \
    --fps 30
```

Install dependencies: `pip install -r requirements.txt` (Python 3.12)

## Architecture

**Entry point**: `src/main.py` — parses CLI flags and orchestrates the pipeline.

**Pipeline**: GPX + JSON → `Track` + `Participants` → `render_animation()` → MP4/GIF

### Key modules

- **`src/gpx_track.py`** — Parses GPX into a `Track` dataclass (parallel lat/lon/cumulative_distance arrays). `Track.positions_at(distances_m)` interpolates lat/lon at arbitrary distances via `np.interp`; geodesic distances computed with `pyproj.Geod` (WGS84).

- **`src/participants.py`** — Parses the live-results JSON (SlaveRows format, 24 fields/runner). Filters to finishers with all 6 checkpoints (5k, 10k, 21.1k, 30k, 40k, finish). `Participants.distances_at(elapsed_s)` returns a vectorized piecewise-linear interpolation of every runner's distance simultaneously.

- **`src/animation.py`** — Builds a matplotlib `FuncAnimation`. Per-frame: get distances → interpolate lat/lon → compute rank-based colors → update scatter. Background tiles fetched via contextily (OpenStreetMap, EPSG:3857). Outputs `.mp4` (libx264) or `.gif` (Pillow) based on file extension.

### Data structures

- `Track`: three parallel NumPy arrays enabling O(log n) distance→position lookup.
- `Participants`: 2D array `(R runners × 7 checkpoints)` of times; all distance math is vectorized — no per-runner loops in the render loop.
- `AnimationConfig`: dataclass holding all 16 visualization parameters.

### Color design

Custom `LinearSegmentedColormap` (green→gold→red). Each runner's **final color** is fixed at render time from their finish rank (`final_colors`, shape `(N, 4)`). Per frame, colors blend from neutral gold toward those fixed targets using a saturation factor derived from the std dev of still-racing runners' distances — so colors never shift because someone else finishes.

## No tests exist

There is currently no test suite. The project is a single-execution CLI tool.

## Data handling (GDPR)

The raw `LIVE3.json` scraped from the organiser's live-results widget contains participant names and is git-ignored (`data/**/LIVE3.json`). The committed `LIVE3_anonymised.json` replaces names with `Runner N` and renumbers bibs sequentially; all split/finish times, nationality flags, gender and age category are preserved unchanged. Always point the CLI at the anonymised file and never commit the raw version.
