"""CLI entry point for rendering the marathon animation."""

from __future__ import annotations

import argparse
from pathlib import Path

from animation import AnimationConfig, render_animation
from gpx_track import load_track
from participants import load_participants


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Animate a marathon field on top of a light basemap."
    )
    parser.add_argument("--gpx", type=Path, required=True,
                        help="GPX file with the race course")
    parser.add_argument("--results", type=Path, required=True,
                        help="Live-results JSON with participant times")
    parser.add_argument("--output", type=Path, default=Path("output/marathon.mp4"),
                        help="Output video path (.mp4 or .gif)")
    parser.add_argument("--duration", type=int, default=60,
                        help="Video duration in seconds")
    parser.add_argument("--fps", type=int, default=30,
                        help="Frames per second")
    parser.add_argument("--dot-size", type=float, default=8.0,
                        help="Matplotlib scatter-point size (points^2)")
    parser.add_argument("--dot-alpha", type=float, default=0.5,
                        help="Base dot opacity in [0, 1]. Lower values help "
                             "when dots stack tightly on a narrow route.")
    parser.add_argument("--finished-fade", type=float, default=180.0,
                        help="Race-seconds over which finishers fade out. "
                             "0 hides them instantly.")
    parser.add_argument("--position-jitter", type=float, default=15.0,
                        help="Fixed per-runner jitter radius in metres applied every frame")
    parser.add_argument("--participant-id", type=str, default=None,
                        help="Bib number of a single runner to highlight. "
                             "When set, all other dots render as low-alpha "
                             "gray and the selected runner is drawn at 2x size.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    print(f"Loading track from {args.gpx} …")
    track = load_track(args.gpx)
    print(f"  track length: {track.total_distance_m / 1000:.2f} km "
          f"({len(track.lat)} points)")

    print(f"Loading participants from {args.results} …")
    participants = load_participants(args.results)
    print(f"  kept {participants.num_runners} finishers with complete splits")
    print(f"  fastest finish: {participants.finish_times_s.min() / 60:.1f} min")
    print(f"  slowest finish: {participants.finish_times_s.max() / 60:.1f} min")

    config = AnimationConfig(
        output_path=args.output,
        fps=args.fps,
        duration_s=args.duration,
        dot_size=args.dot_size,
        dot_alpha=args.dot_alpha,
        position_jitter_m=args.position_jitter,
        finished_fade_s=args.finished_fade,
        highlight_id=args.participant_id,
    )

    print(f"Rendering animation → {args.output}")
    render_animation(track, participants, config)
    print("Done.")


if __name__ == "__main__":
    main()
