#!/usr/bin/env python3
"""Oxblood v0 — auto music-video generator (end-to-end orchestrator).

Chains the pipeline stages, each caching its output so re-runs are fast:
  2. analyze_audio.py  -> audio_analysis.json
  3. analyze_video.py  -> shot_library.json   (+ scene_cache.json)
  4. sequence.py       -> edl.json
  5. render.py         -> <out>.mp4

(Stage 1 "ingest"/yt-dlp is unused here — the source video is already local.)

Usage:
  python oxblood.py --song Easy__Easy.mp3 --video mansfallwinter.mp4 --out out.mp4
  python oxblood.py --project brnl33 --song brnl33.mp3 --video dj_milo.mp4
  python oxblood.py --force        # recompute everything from scratch

--project NAME keeps every artefact in projects/NAME/, so a second song does
not overwrite the first one's caches, EDL or render.
"""
import argparse
import os
import subprocess
import sys

PY = sys.executable


def stage(name, cmd):
    print(f"\n=== {name} ===", flush=True)
    r = subprocess.run([PY] + cmd)
    if r.returncode != 0:
        print(f"[oxblood] stage '{name}' failed ({r.returncode})",
              file=sys.stderr)
        sys.exit(r.returncode)


def main():
    ap = argparse.ArgumentParser(description="Oxblood v0 music-video generator")
    ap.add_argument("--song", default="Easy__Easy.mp3")
    ap.add_argument("--video", default="mansfallwinter.mp4")
    ap.add_argument("--project", default=None,
                    help="keep this run's artefacts in projects/<NAME>/ instead "
                         "of the repo root, so songs don't overwrite each other")
    ap.add_argument("--out", default=None,
                    help="output .mp4 (default: projects/<NAME>/<NAME>.mp4, "
                         "or out.mp4 without --project)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--mode", default="needle_drop",
                    choices=["needle_drop", "cover_story", "wobble", "wobble_color", "auto"],
                    help="editing style / mode")
    ap.add_argument("--force", action="store_true",
                    help="recompute analysis caches too")
    ap.add_argument("--height", type=int, default=0,
                    help="output height (0 = match source); width follows aspect")
    ap.add_argument("--window", type=float, nargs=2, metavar=("START", "END"),
                    help="render only timeline seconds START..END (fast preview)")
    args = ap.parse_args()

    d = ""
    if args.project:
        d = os.path.join("projects", args.project)
        os.makedirs(d, exist_ok=True)

    def P(name):
        return os.path.join(d, name) if d else name

    out = args.out or (P(f"{args.project}.mp4") if args.project else "out.mp4")

    force = ["--force"] if args.force else []
    stage("audio analysis", ["analyze_audio.py", "--song", args.song,
                             "--out", P("audio_analysis.json")] + force)
    stage("video analysis", ["analyze_video.py", "--video", args.video,
                             "--out", P("shot_library.json"),
                             "--scenes", P("scene_cache.json")] + force)
    # sequencer + render always re-run (cheap, and depend on all upstream)
    stage("sequence", ["sequence.py", "--seed", str(args.seed),
                        "--mode", args.mode,
                        "--audio", P("audio_analysis.json"),
                        "--shots", P("shot_library.json"),
                        "--out", P("edl.json")])
    render_cmd = ["render.py", "--video", args.video,
                  "--song", args.song, "--out", out,
                  "--edl", P("edl.json"), "--tmp", P("render_tmp")]
    if args.height:
        render_cmd += ["--height", str(args.height)]
    if args.window:
        render_cmd += ["--window", str(args.window[0]), str(args.window[1])]
    stage("render", render_cmd)
    print(f"\n[oxblood] done -> {out}")


if __name__ == "__main__":
    sys.exit(main())
