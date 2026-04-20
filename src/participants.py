"""Parse the marathon results JSON and build a piecewise-linear pace model.

The source JSON comes from a live-results widget. Each participant is a list
of 24 fields; the columns we care about are documented in TableDefinition
inside the JSON itself but are hard-coded here for clarity:

    col  3  : name (with HTML)
    col  7  : 5 km split time
    col  9  : 10 km split time
    col 11  : half-marathon (21.1 km) split time
    col 13  : 30 km split time
    col 15  : 40 km split time
    col 16  : location/status — "Finish-" means finished
    col 17  : netto (chip) finish time, wrapped in HTML

Runners that didn't finish, were disqualified, or are missing any intermediate
split are filtered out — the caller gets a clean DataFrame-like structure.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# Checkpoint distances in metres. Index 0 is the start; the last is the
# actual marathon distance. Runners have measured times at all of these
# except index 0 (assumed to be 0) and the last (which is the netto time).
CHECKPOINT_DISTANCES_M = np.array(
    [0.0, 5_000.0, 10_000.0, 21_100.0, 30_000.0, 40_000.0, 42_195.0],
    dtype=np.float64,
)

# Column indices into each SlaveRow. The JSON's TableDefinition confirms these.
_COL_ID = 1  # bib number
_COL_NAME = 3
_COL_LOCATION = 16
_COL_NETTO = 17
_SPLIT_COLS = (7, 9, 11, 13, 15)  # 5k, 10k, 21.1k, 30k, 40k

_FINISH_STATUS = "Finish-"

# Netto time is served as "<b>H:MM:SS</b><br/><small><i>XX.XXXkm/h</i></small>".
# We only need the H:MM:SS inside the <b> tag.
_NETTO_RE = re.compile(r"<b>(\d+:\d{2}:\d{2})</b>")


@dataclass
class Participants:
    """Parsed field of finishers with a piecewise-linear speed model.

    Attributes
    ----------
    names : np.ndarray of str, shape (R,)
    checkpoint_times_s : np.ndarray of float, shape (R, 7)
        Cumulative elapsed time in seconds at each checkpoint for each runner.
        Column 0 is always 0 (the start). The pace between two consecutive
        checkpoints is assumed constant.
    """

    names: np.ndarray
    ids: np.ndarray
    checkpoint_times_s: np.ndarray

    @property
    def num_runners(self) -> int:
        return len(self.names)

    @property
    def finish_times_s(self) -> np.ndarray:
        return self.checkpoint_times_s[:, -1]

    def distances_at(self, elapsed_s: float) -> np.ndarray:
        """Distance along the track for every runner at a given elapsed time.

        Vectorised piecewise-linear interpolation: for each runner we find
        which segment their current elapsed time falls in, then linearly
        interpolate distance within that segment using the segment's average
        speed. Runners past their finish time are clamped at 42.195 km.
        """
        times = self.checkpoint_times_s  # (R, 7)

        # searchsorted gives us, per row, the index of the first checkpoint
        # whose time is >= elapsed_s. Subtract 1 to get the segment index.
        # np.searchsorted isn't natively vectorised per-row, so we do it
        # column-wise: compare elapsed_s against each checkpoint's time for
        # each runner to find which segment they're currently in.
        #
        # segment_idx[r] is in [0, 6]: the runner is between checkpoint
        # segment_idx[r] and segment_idx[r]+1. If elapsed_s exceeds their
        # finish time, we'll detect it and clamp below.
        num_runners, num_checkpoints = times.shape
        # Boolean matrix: True where this checkpoint's time is still ahead.
        ahead = times > elapsed_s
        # argmax of booleans returns the first True; if no True exists the
        # runner has finished, argmax returns 0 which we'll override.
        first_ahead = np.argmax(ahead, axis=1)
        has_finished = ~ahead.any(axis=1)
        # segment index is (first_ahead - 1), clipped so that runners who
        # haven't even reached the first checkpoint stay in segment 0.
        segment_idx = np.clip(first_ahead - 1, 0, num_checkpoints - 2)

        row_idx = np.arange(num_runners)
        t_start = times[row_idx, segment_idx]
        t_end = times[row_idx, segment_idx + 1]
        d_start = CHECKPOINT_DISTANCES_M[segment_idx]
        d_end = CHECKPOINT_DISTANCES_M[segment_idx + 1]

        # Fraction of the current segment that the runner has covered.
        segment_duration = t_end - t_start
        # Guard against zero-duration segments (shouldn't happen with real
        # data but defending against bad input is cheap).
        safe_duration = np.where(segment_duration > 0, segment_duration, 1.0)
        fraction = (elapsed_s - t_start) / safe_duration
        fraction = np.clip(fraction, 0.0, 1.0)

        distances = d_start + fraction * (d_end - d_start)
        distances[has_finished] = CHECKPOINT_DISTANCES_M[-1]
        return distances


def _parse_hms_to_seconds(hms: str) -> float | None:
    """Convert 'H:MM:SS' (or 'HH:MM:SS') to seconds, or None if unparseable."""
    if not hms:
        return None
    parts = hms.strip().split(":")
    if len(parts) != 3:
        return None
    try:
        h, m, s = (int(p) for p in parts)
    except ValueError:
        return None
    return float(h * 3600 + m * 60 + s)


def _extract_netto_seconds(netto_field: str | None) -> float | None:
    """Pull the chip-time H:MM:SS out of the HTML-wrapped netto column."""
    if not netto_field:
        return None
    match = _NETTO_RE.search(netto_field)
    if not match:
        return None
    return _parse_hms_to_seconds(match.group(1))


def _strip_html(text: str | None) -> str:
    """Crude but sufficient: drop tags and collapse whitespace."""
    if not text:
        return ""
    no_tags = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", no_tags).strip()


def load_participants(results_path: Path) -> Participants:
    """Load the results JSON, keeping only finishers with all intermediate splits.

    The strictness here is deliberate: a runner missing the 30 km split would
    give us a 21.1-km-to-40-km segment twice as long as the others, which
    would distort the piecewise-linear pace model. Better to drop them.
    """
    with open(results_path) as f:
        payload = json.load(f)

    rows = payload["Groups"][0]["SlaveRows"]

    names: list[str] = []
    ids: list[str] = []
    times_rows: list[list[float]] = []

    for row in rows:
        if row[_COL_LOCATION] != _FINISH_STATUS:
            continue

        split_seconds = [_parse_hms_to_seconds(row[c]) for c in _SPLIT_COLS]
        if any(s is None for s in split_seconds):
            continue

        finish_seconds = _extract_netto_seconds(row[_COL_NETTO])
        if finish_seconds is None:
            continue

        # Sanity check: times must be strictly increasing. A data glitch here
        # (e.g. a bad chip read) would produce a segment with negative or
        # zero duration, giving meaningless speeds.
        checkpoint_times = [0.0, *split_seconds, finish_seconds]
        if any(b <= a for a, b in zip(checkpoint_times, checkpoint_times[1:])):
            continue

        names.append(_strip_html(row[_COL_NAME]))
        ids.append(str(row[_COL_ID]).strip())
        times_rows.append(checkpoint_times)

    return Participants(
        names=np.asarray(names),
        ids=np.asarray(ids),
        checkpoint_times_s=np.asarray(times_rows, dtype=np.float64),
    )
