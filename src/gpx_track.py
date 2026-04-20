"""GPX track parsing and distance-based position sampling.

The track is represented as three parallel NumPy arrays:
    lat, lon, cumulative_distance_m

Given any distance along the route, we can interpolate a lat/lon position.
This is the core primitive the animation relies on: each runner's position
at frame t is determined by how far along this track they have travelled.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import gpxpy
import numpy as np
from pyproj import Geod

# WGS84 ellipsoid — the standard GPS reference. Gives us accurate geodesic
# distances between consecutive track points regardless of latitude.
_GEOD = Geod(ellps="WGS84")


@dataclass
class Track:
    """A GPX track resampled into arrays suitable for fast position lookup."""

    lat: np.ndarray  # shape (N,)
    lon: np.ndarray  # shape (N,)
    cumulative_distance_m: np.ndarray  # shape (N,), monotonically increasing

    @property
    def total_distance_m(self) -> float:
        return float(self.cumulative_distance_m[-1])

    def positions_at(self, distances_m: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return (lat, lon) arrays for each requested distance along the track.

        Distances are clamped to [0, total_distance_m] so runners past the
        finish simply stay at the finish line rather than wrapping around.
        """
        clamped = np.clip(distances_m, 0.0, self.total_distance_m)
        # np.interp does piecewise-linear interpolation, which is appropriate
        # here because GPX points are dense enough that linear interpolation
        # between consecutive points introduces negligible error.
        lats = np.interp(clamped, self.cumulative_distance_m, self.lat)
        lons = np.interp(clamped, self.cumulative_distance_m, self.lon)
        return lats, lons


def load_track(gpx_path: Path) -> Track:
    """Parse a GPX file and return a Track with precomputed cumulative distances."""
    with open(gpx_path) as f:
        gpx = gpxpy.parse(f)

    lats: list[float] = []
    lons: list[float] = []
    for track in gpx.tracks:
        for segment in track.segments:
            for point in segment.points:
                lats.append(point.latitude)
                lons.append(point.longitude)

    if len(lats) < 2:
        raise ValueError(f"GPX file {gpx_path} contains fewer than 2 points")

    lat_arr = np.asarray(lats, dtype=np.float64)
    lon_arr = np.asarray(lons, dtype=np.float64)

    # Geod.inv handles arrays: pass lon1, lat1, lon2, lat2 for all consecutive
    # pairs at once and get back per-segment distances in metres.
    _, _, segment_lengths = _GEOD.inv(
        lon_arr[:-1], lat_arr[:-1],
        lon_arr[1:], lat_arr[1:],
    )
    # Prepend 0 so cumulative_distance_m[i] = distance from start to point i.
    cumulative = np.concatenate(([0.0], np.cumsum(segment_lengths)))

    return Track(lat=lat_arr, lon=lon_arr, cumulative_distance_m=cumulative)
