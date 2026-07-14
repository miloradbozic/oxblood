#!/usr/bin/env python3
"""Oxblood REINVENTION — the core loop, end to end (spec Gen 13 §1).

  Ingest → Footage Report → Treatment → Compile → Watch → Converse → re-preview

One command chains the reinvention pipeline, each expensive stage cached:
  analyze_audio.py   -> audio_analysis.json   (structure or synthesized R3)
  analyze_video.py   -> scene_cache.json      (shot boundaries)
  footage_model.py   -> footage_model.json    (the perceptual layer, §2)
  footage_report.py  -> footage_report.md     (strategy-first, R4)
  treatment.py       -> treatment.json + TREATMENT.md   (the creative contract)
  compile_treatment  -> edl.json              (deterministic, provenance per cut)
  render.py          -> <out>.mp4

Owner control (Pillar 2) threads through:
  --ledger    this project's pins / bans / prompt-amendments
  --profile   standing preferences (always-scope Taste Profile, R5)
Before a global re-render, the P42 Treatment diff is shown (consent). At project
start, standing preferences are offered for review (R5).

Fast loops:
  --from-treatment   skip analysis+treatment; just recompile (apply overrides) + render
  --section N        re-preview only treatment/audio section N (watch one part)
  --window A B       re-preview only timeline seconds A..B
"""
import argparse
import json
import os
import subprocess
import sys

PY = sys.executable


def stage(name, cmd):
    print(f"\n=== {name} ===", flush=True)
    r = subprocess.run([PY] + cmd)
    if r.returncode != 0:
        print(f"[reinvent] stage '{name}' failed ({r.returncode})", file=sys.stderr)
        sys.exit(r.returncode)


def main():
    ap = argparse.ArgumentParser(description="Oxblood reinvention core loop")
    ap.add_argument("--song", default="Easy__Easy.mp3")
    ap.add_argument("--video", default="mansfallwinter.mp4")
    ap.add_argument("--out", default="out_treatment.mp4")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--ledger", default=None, help="this project's overrides (Pillar 2)")
    ap.add_argument("--profile", default=None, help="standing preferences (R5)")
    ap.add_argument("--height", type=int, default=0)
    ap.add_argument("--window", type=float, nargs=2, metavar=("START", "END"))
    ap.add_argument("--section", type=int, default=None,
                    help="re-preview only this treatment section (fast loop)")
    ap.add_argument("--from-treatment", action="store_true",
                    help="skip analysis+treatment; recompile overrides + render")
    ap.add_argument("--force", action="store_true", help="recompute analysis caches")
    args = ap.parse_args()

    force = ["--force"] if args.force else []

    # --- R5: offer standing preferences for review at project start ----------
    if args.profile and os.path.exists(args.profile):
        print("=== standing preferences (R5) ===", flush=True)
        subprocess.run([PY, "steer.py", "--profile", args.profile,
                        "profile", "--review"])

    # --- analysis + treatment (skippable for fast recompile loops) -----------
    if not args.from_treatment:
        stage("audio analysis", ["analyze_audio.py", "--song", args.song] + force)
        if args.force or not os.path.exists("scene_cache.json"):
            stage("scene detection", ["analyze_video.py", "--video", args.video] + force)
        if args.force or not os.path.exists("footage_model.json"):
            stage("footage model (§2)", ["footage_model.py", "--video", args.video])
        stage("footage report (R4)", ["footage_report.py"])
        stage("treatment", ["treatment.py", "--seed", str(args.seed)])

    # --- P42: show the Treatment diff before spending a render (consent) ------
    ledger = (json.load(open(args.ledger))
              if args.ledger and os.path.exists(args.ledger) else None)
    has_amend = ledger and any(e["op"]["type"] == "amend" for e in ledger["entries"])
    if has_amend and os.path.exists("treatment.json"):
        diff_cmd = ["treatment_diff.py", "--ledger", args.ledger]
        subprocess.run([PY] + diff_cmd)

    # --- compile the Treatment -> edl.json ------------------------------------
    comp = ["compile_treatment.py", "--seed", str(args.seed), "--out", "edl.json"]
    if args.ledger:
        comp += ["--ledger", args.ledger]
    if args.profile:
        comp += ["--profile", args.profile]
    stage("compile", comp)

    # --- resolve a --section into a render window -----------------------------
    window = args.window
    if args.section is not None:
        audio = json.load(open("audio_analysis.json"))
        secs = audio["sections"]
        if not (0 <= args.section < len(secs)):
            print(f"[reinvent] no section {args.section} (have 0..{len(secs)-1})",
                  file=sys.stderr)
            sys.exit(1)
        s = secs[args.section]
        window = [s["start"], s["end"]]
        print(f"[reinvent] re-previewing section {args.section} "
              f"({s['label']}) {s['start']:.1f}..{s['end']:.1f}s")

    # --- render ---------------------------------------------------------------
    render_cmd = ["render.py", "--video", args.video, "--song", args.song,
                  "--out", args.out, "--edl", "edl.json"]
    if args.height:
        render_cmd += ["--height", str(args.height)]
    if window:
        render_cmd += ["--window", str(window[0]), str(window[1])]
    stage("render", render_cmd)

    print(f"\n[reinvent] done -> {args.out}")
    print("[reinvent] provenance: `python why.py` (or `why.py --at <seconds>`)")


if __name__ == "__main__":
    sys.exit(main())
