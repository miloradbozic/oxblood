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

Every artefact is written next to the others, so --project NAME keeps a song's
whole working set in projects/NAME/ and two songs never overwrite each other.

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


def project_dir(name):
    """Resolve --project to its directory, creating it. "" means the repo root."""
    if not name:
        return ""
    d = os.path.join("projects", name)
    os.makedirs(d, exist_ok=True)
    return d


def check_assets(d, song, video):
    """Record which assets this project holds; return what changed since last run.

    Without this, re-using a project name with a different song would silently
    reuse the previous song's audio_analysis.json — the same stale-cache trap
    --project exists to prevent, just moved one directory down.
    """
    path = os.path.join(d, "project.json")
    prev = json.load(open(path)) if os.path.exists(path) else {}
    now = {"song": song, "video": video}
    stale = {k for k in now if prev.get(k) and prev[k] != now[k]}
    for k in sorted(stale):
        print(f"[reinvent] {k} changed ({prev[k]} -> {now[k]}); "
              f"recomputing its analysis")
    json.dump(now, open(path, "w"), indent=1)
    return stale


def main():
    ap = argparse.ArgumentParser(description="Oxblood reinvention core loop")
    ap.add_argument("--song", default="Easy__Easy.mp3")
    ap.add_argument("--video", default="mansfallwinter.mp4")
    ap.add_argument("--project", default=None,
                    help="keep this run's artefacts in projects/<NAME>/ instead "
                         "of the repo root, so songs don't overwrite each other")
    ap.add_argument("--out", default=None,
                    help="output .mp4 (default: projects/<NAME>/<NAME>.mp4, "
                         "or out_treatment.mp4 without --project)")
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

    d = project_dir(args.project)

    def P(name):
        return os.path.join(d, name) if d else name

    out = args.out or (P(f"{args.project}.mp4") if args.project
                       else "out_treatment.mp4")
    stale = check_assets(d, args.song, args.video) if d else set()

    force = ["--force"] if args.force else []
    a_force = ["--force"] if (args.force or "song" in stale) else []
    v_stale = args.force or "video" in stale

    # --- R5: offer standing preferences for review at project start ----------
    if args.profile and os.path.exists(args.profile):
        print("=== standing preferences (R5) ===", flush=True)
        subprocess.run([PY, "steer.py", "--profile", args.profile,
                        "profile", "--review"])

    # --- analysis + treatment (skippable for fast recompile loops) -----------
    if not args.from_treatment:
        stage("audio analysis", ["analyze_audio.py", "--song", args.song,
                                 "--out", P("audio_analysis.json")] + a_force)
        if v_stale or not os.path.exists(P("scene_cache.json")):
            stage("scene detection",
                  ["analyze_video.py", "--video", args.video,
                   "--out", P("shot_library.json"),
                   "--scenes", P("scene_cache.json")]
                  + (["--force"] if v_stale else []))
        if v_stale or not os.path.exists(P("footage_model.json")):
            stage("footage model (§2)",
                  ["footage_model.py", "--video", args.video,
                   "--scenes", P("scene_cache.json"),
                   "--out", P("footage_model.json")])
        stage("footage report (R4)",
              ["footage_report.py", "--model", P("footage_model.json"),
               "--out", P("footage_report.md")])
        stage("treatment", ["treatment.py", "--seed", str(args.seed),
                            "--audio", P("audio_analysis.json"),
                            "--footage", P("footage_model.json"),
                            "--out", P("treatment.json"),
                            "--md", P("TREATMENT.md")])

    # a project's own ledger is picked up automatically once steer.py wrote one
    ledger_path = args.ledger
    if ledger_path is None and d and os.path.exists(P("ledger.json")):
        ledger_path = P("ledger.json")

    # --- P42: show the Treatment diff before spending a render (consent) ------
    ledger = (json.load(open(ledger_path))
              if ledger_path and os.path.exists(ledger_path) else None)
    has_amend = ledger and any(e["op"]["type"] == "amend" for e in ledger["entries"])
    if has_amend and os.path.exists(P("treatment.json")):
        subprocess.run([PY, "treatment_diff.py", "--ledger", ledger_path,
                        "--treatment", P("treatment.json"),
                        "--footage", P("footage_model.json")])

    # --- compile the Treatment -> edl.json ------------------------------------
    comp = ["compile_treatment.py", "--seed", str(args.seed),
            "--treatment", P("treatment.json"),
            "--audio", P("audio_analysis.json"),
            "--footage", P("footage_model.json"),
            "--out", P("edl.json")]
    if ledger_path:
        comp += ["--ledger", ledger_path]
    if args.profile:
        comp += ["--profile", args.profile]
    stage("compile", comp)

    # --- resolve a --section into a render window -----------------------------
    window = args.window
    if args.section is not None:
        audio = json.load(open(P("audio_analysis.json")))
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
                  "--out", out, "--edl", P("edl.json"), "--tmp", P("render_tmp")]
    if args.height:
        render_cmd += ["--height", str(args.height)]
    if window:
        render_cmd += ["--window", str(window[0]), str(window[1])]
    stage("render", render_cmd)

    print(f"\n[reinvent] done -> {out}")
    print(f"[reinvent] provenance: `python why.py --edl {P('edl.json')}` "
          f"(add `--at <seconds>`)")
    if d:
        print(f"[reinvent] steer this project: "
              f"`python steer.py --ledger {P('ledger.json')} ...`")


if __name__ == "__main__":
    sys.exit(main())
