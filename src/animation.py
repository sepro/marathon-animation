"""Build and render the marathon animation.

Rendering approach
------------------
For each frame (corresponding to a wall-clock elapsed time t), we:
  1. Ask `Participants` for every runner's current distance along the track.
  2. Ask `Track` for lat/lon at those distances.
  3. Map each runner's distance-percentile-within-field to a colour on a
     red→gold→green diverging palette.
  4. Modulate the colour saturation by the field's standard deviation so
     that early in the race (everyone bunched up) colours stay near gold,
     and as the field fans out the colours pull toward their extremes.

This is more visually meaningful than mapping "leader-to-tail gap" directly
to colour: the gap grows monotonically, so that would just wash everything
toward the extremes within minutes. Using a rank-based mapping keeps gold
in the middle throughout the race, where it belongs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import contextily as cx
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.animation import FuncAnimation, FFMpegWriter, PillowWriter
from matplotlib.colors import LinearSegmentedColormap
from pyproj import Transformer

from gpx_track import Track
from participants import Participants

# Web Mercator (EPSG:3857) is what slippy-map tile servers use. contextily
# expects the axes to be in Web-Mercator metres, so we transform once up front.
_TO_WEB_MERCATOR = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)

# Diverging palette: red (slow) → gold (typical) → green (fast).
# We put green at 0 and red at 1 because we'll feed it *rank ascending by
# distance*, meaning faster runners get low values.
_RUNNER_CMAP = LinearSegmentedColormap.from_list(
    "runner_spread",
    [
        (0.0, "#1b9e3f"),  # fast: saturated green
        (0.5, "#e6b800"),  # median: golden yellow
        (1.0, "#c72828"),  # slow: saturated red
    ],
)

# A muted gold to blend every runner toward while the field is still bunched.
# RGBA tuple (matplotlib format).
_BUNCHED_COLOR = np.array([0.90, 0.72, 0.0, 1.0])

# When the standard deviation of the field's distance (in metres) reaches
# this value, colour saturation is considered "full". Picked to roughly
# correspond to the field being stretched over ~2 km — by which point
# differences are very visible on a marathon track.
_FULL_SATURATION_STD_M = 2_000.0


@dataclass
class AnimationConfig:
    output_path: Path
    fps: int = 30
    duration_s: int = 60  # total length of the video
    # Multiplier on real time: how many race-seconds pass per video-second.
    # For a ~3-hour race with a 60 s video this is ~180.
    time_scale: float | None = None
    dot_size: float = 8.0
    # Base alpha for runner dots. Semi-transparency reveals overplotting
    # density and lets the basemap show through in dense sections.
    dot_alpha: float = 0.5
    position_jitter_m: float = 15.0  # fixed per-runner offset radius in Web Mercator metres
    title: str = "Leuven Marathon 2026"
    dpi: int = 120
    # Longer dimension of the figure in inches. The other dimension is derived
    # from the track's aspect ratio so narrow routes don't waste canvas and
    # square-ish routes still get a ~1:1 figure.
    max_figsize_in: float = 10.0
    # Minimum width in inches so the title doesn't get clipped on very narrow
    # routes. The figure is padded symmetrically to reach this width if the
    # aspect-fit calculation would otherwise produce something narrower.
    min_figsize_in: float = 5.0
    # Extra headroom added to the longer dimension for the title + info box.
    vertical_chrome_in: float = 1.0
    # Seconds of race-time over which a runner fades out after finishing.
    # Setting this to 0 makes finished runners disappear instantly; a few
    # minutes of fade looks better and keeps the finish line from feeling
    # like a vacuum cleaner.
    finished_fade_s: float = 180.0
    # Optional participant ID (bib number) to highlight. When set, all other
    # runners render as gray dots at low opacity and the selected runner
    # keeps their rank-based colour, full opacity, and a larger dot.
    highlight_id: str | None = None


def _compute_colors(final_colors: np.ndarray, distances_m: np.ndarray,
                    racing_mask: np.ndarray,
                    max_saturation: np.ndarray) -> np.ndarray:
    """Blend each runner toward their pre-computed final colour.

    Each runner's target hue is fixed at render time from their finish rank,
    so no runner's colour ever shifts because someone else finishes. The
    saturation (how far from neutral gold toward that target) is driven by
    how spread out the still-racing field is — but per-runner it can only
    ratchet upward while that runner is racing. This locks in a slow
    runner's deep-red colour even when fast finishers cluster at the line
    and the live std dev collapses in the final moments of the race.
    """
    racing_distances = distances_m[racing_mask]
    spread = float(np.std(racing_distances)) if racing_distances.size > 1 else 0.0
    current = min(spread / _FULL_SATURATION_STD_M, 1.0)
    # Ratchet: raise each still-racing runner's max up to the current
    # saturation. Finished runners keep whatever peak they had when they
    # crossed the line (their entry in `max_saturation` is untouched).
    np.maximum(
        max_saturation,
        np.where(racing_mask, current, 0.0),
        out=max_saturation,
    )
    sat = max_saturation[:, np.newaxis]
    return (1.0 - sat) * _BUNCHED_COLOR + sat * final_colors


def _lonlat_to_mercator(lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x, y = _TO_WEB_MERCATOR.transform(lon, lat)
    return np.asarray(x), np.asarray(y)


def _format_hms(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}"


def render_animation(track: Track, participants: Participants,
                     config: AnimationConfig) -> None:
    """Render the animation to `config.output_path` (.mp4 or .gif)."""
    # Figure out total race time to scale. Time-scale defaults so the whole
    # race fits inside the requested video duration.
    longest_finish_s = float(participants.finish_times_s.max())
    if config.time_scale is None:
        time_scale = longest_finish_s / config.duration_s
    else:
        time_scale = config.time_scale

    num_frames = config.fps * config.duration_s

    # Pre-project the track to Web Mercator for plotting.
    track_x, track_y = _lonlat_to_mercator(track.lon, track.lat)

    # Add padding around the track bbox (5% on each side) before computing
    # the figure's aspect ratio, so the padded bbox is what actually drives
    # the figsize calculation.
    x_extent = float(track_x.max() - track_x.min())
    y_extent = float(track_y.max() - track_y.min())
    x_pad = x_extent * 0.05
    y_pad = y_extent * 0.05
    padded_x = x_extent + 2 * x_pad
    padded_y = y_extent + 2 * y_pad

    # Scale so the longer dimension equals max_figsize_in. The title strip
    # adds fixed vertical chrome on top regardless of aspect.
    if padded_x >= padded_y:
        fig_w = config.max_figsize_in
        fig_h = config.max_figsize_in * (padded_y / padded_x) + config.vertical_chrome_in
    else:
        fig_h = config.max_figsize_in + config.vertical_chrome_in
        fig_w = config.max_figsize_in * (padded_x / padded_y)

    # Ensure the figure is at least min_figsize_in wide so the title fits. We
    # only pad the width (never the height) because a too-short figure is
    # impossible given vertical_chrome_in already keeps it tall enough.
    fig_w = max(fig_w, config.min_figsize_in)

    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=config.dpi)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)

    ax.set_xlim(track_x.min() - x_pad, track_x.max() + x_pad)
    ax.set_ylim(track_y.min() - y_pad, track_y.max() + y_pad)

    # Fetch basemap tiles once. Positron is a light-grey style — subtle
    # enough to sit behind coloured dots without competing for attention.
    # If tile fetching fails (offline, rate-limited, firewalled) we fall
    # back to a plain off-white background so the animation still renders.
    try:
        cx.add_basemap(
            ax,
            source=cx.providers.CartoDB.PositronNoLabels,
            crs="EPSG:3857",
            attribution_size=6,
        )
    except Exception as exc:
        print(f"WARNING: basemap tiles unavailable ({exc}); "
              "rendering on plain background.")
        ax.set_facecolor("#f5f5f5")

    # Draw the route itself as a thin dark line on top of the basemap.
    ax.plot(track_x, track_y, color="#444444", linewidth=1.2, alpha=0.7, zorder=2)

    # Resolve the highlighted runner's index, if any. We match on the stringified
    # bib number so "3247" and 3247 both work from the CLI.
    highlight_idx: int | None = None
    if config.highlight_id is not None:
        target = str(config.highlight_id).strip()
        matches = np.where(participants.ids == target)[0]
        if matches.size == 0:
            raise ValueError(
                f"No finisher with ID {target!r} — "
                f"check the bib number against the results JSON."
            )
        highlight_idx = int(matches[0])

    # Pre-compute each runner's final colour from their finish rank. This is
    # fixed for the whole animation so that a runner's hue never changes
    # because someone else crosses the line.
    num_runners = participants.num_runners
    finish_order = np.argsort(participants.finish_times_s)
    final_ranks = np.empty(num_runners, dtype=np.float64)
    final_ranks[finish_order] = np.arange(num_runners, dtype=np.float64)
    # Map 0 (fastest) → green, 1 (slowest) → red.
    final_percentiles = final_ranks / max(num_runners - 1, 1)
    final_colors = _RUNNER_CMAP(final_percentiles)  # (N, 4) RGBA

    # Per-runner saturation ratchet — raised every frame while the runner is
    # racing, never lowered. See `_compute_colors` for the rationale.
    max_saturation = np.zeros(num_runners)

    # Generate a fixed per-runner offset in Web Mercator metres. EPSG:3857
    # coordinates are in metres, so these values are directly in real-world
    # metres. The same offset is applied every frame so each dot stays at a
    # consistent position relative to the track — no frame-to-frame jumping.
    rng = np.random.default_rng(seed=42)
    r = config.position_jitter_m * np.sqrt(rng.random(num_runners))
    theta = rng.uniform(0.0, 2 * np.pi, num_runners)
    runner_offsets = np.column_stack([r * np.cos(theta), r * np.sin(theta)])

    # Place all dots at the jittered start position for frame 0.
    start_x0, start_y0 = _lonlat_to_mercator(
        np.array([track.lon[0]]), np.array([track.lat[0]])
    )
    start_x = np.full(participants.num_runners, start_x0[0]) + runner_offsets[:, 0]
    start_y = np.full(participants.num_runners, start_y0[0]) + runner_offsets[:, 1]

    scatter = ax.scatter(
        start_x, start_y,
        s=config.dot_size,
        c=np.tile(_BUNCHED_COLOR, (participants.num_runners, 1)),
        edgecolors="none",
        zorder=3,
    )

    # Highlighted runner is drawn as a separate scatter at a higher zorder so
    # they're never occluded by the ~2,600 other dots. Matplotlib draws a
    # scatter's points in array order, so without this the dot could end up
    # under any later runner that happens to land on the same pixel.
    highlight_scatter = None
    if highlight_idx is not None:
        highlight_scatter = ax.scatter(
            [start_x[highlight_idx]], [start_y[highlight_idx]],
            s=config.dot_size * 2.0,
            c=[_BUNCHED_COLOR],
            edgecolors="none",
            zorder=4,
        )

    title_text = ax.set_title(
        f"{config.title} — 0:00:00",
        fontsize=14, fontweight="bold", pad=12,
    )
    info_text = ax.text(
        0.02, 0.02,
        f"{participants.num_runners} runners",
        transform=ax.transAxes,
        fontsize=10,
        color="#333333",
        bbox=dict(facecolor="white", alpha=0.7, edgecolor="none", pad=4),
    )

    # Progress logging cadence — every ~10% so a long render gives signs of life.
    progress_step = max(num_frames // 10, 1)

    def update(frame_idx: int):
        elapsed_s = frame_idx * time_scale / config.fps

        if elapsed_s <= 0:
            # Keep the jittered start positions for the very first frame.
            positions = np.column_stack([start_x, start_y])
            colors = np.tile(_BUNCHED_COLOR, (participants.num_runners, 1))
            colors[:, 3] = config.dot_alpha
        else:
            distances = participants.distances_at(elapsed_s)
            lats, lons = track.positions_at(distances)
            xs, ys = _lonlat_to_mercator(lons, lats)
            xs = xs + runner_offsets[:, 0]
            ys = ys + runner_offsets[:, 1]
            positions = np.column_stack([xs, ys])

            racing_mask = elapsed_s < participants.finish_times_s
            colors = _compute_colors(final_colors, distances, racing_mask, max_saturation)

            # Fade runners out over finished_fade_s seconds after they cross.
            # time_since_finish > 0 for finished runners, <= 0 otherwise.
            time_since_finish = elapsed_s - participants.finish_times_s
            if config.finished_fade_s > 0:
                fade = 1.0 - np.clip(
                    time_since_finish / config.finished_fade_s, 0.0, 1.0
                )
            else:
                fade = np.where(time_since_finish > 0, 0.0, 1.0)
            colors[:, 3] = fade * config.dot_alpha

        if highlight_idx is not None:
            # Selected runner keeps whatever colour the logic above produced
            # for them; everyone else becomes low-alpha gray. The selected
            # runner is re-drawn by a separate higher-zorder scatter below so
            # they stay on top.
            selected_color = colors[highlight_idx].copy()
            selected_color[3] = 1.0
            colors[:] = [0.5, 0.5, 0.5, 0.25]

        scatter.set_offsets(positions)
        scatter.set_facecolors(colors)

        if highlight_scatter is not None:
            highlight_scatter.set_offsets(positions[highlight_idx:highlight_idx + 1])
            highlight_scatter.set_facecolors([selected_color])

        title_text.set_text(f"{config.title} — {_format_hms(elapsed_s)}")

        if frame_idx % progress_step == 0 and frame_idx > 0:
            print(f"  frame {frame_idx}/{num_frames} "
                  f"(race t={_format_hms(elapsed_s)})")
        artists = [scatter, title_text]
        if highlight_scatter is not None:
            artists.append(highlight_scatter)
        return tuple(artists)

    anim = FuncAnimation(
        fig, update, frames=num_frames, interval=1000 / config.fps, blit=False,
    )

    output_path = config.output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if output_path.suffix.lower() == ".gif":
        writer = PillowWriter(fps=config.fps)
    else:
        writer = FFMpegWriter(fps=config.fps, bitrate=4000, codec="libx264")

    anim.save(str(output_path), writer=writer, dpi=config.dpi)
    plt.close(fig)
