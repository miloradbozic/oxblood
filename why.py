#!/usr/bin/env python3
"""Provenance reader — REINVENTION.md R1 ("why?" on every cut).

Every cut in the compiled EDL carries a plain-words `why` — its provenance
chain (pin / detonation / arc / motif / fill). This is the surface that turns
the precedence law from something to memorize into a label to read: point at
any moment and the edit tells you why it looks like that. Trust through
explicability.

Usage:
  why.py                       # one line of provenance per cut
  why.py --at 184.0            # explain just the cut playing at 184s
  why.py --kind detonation     # only the reserved (non-fill) structural cuts
"""
import argparse
import json
import sys


def fmt_t(t):
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def line(e):
    fx = e["effect"] if e["effect"] != "cut" else "—"
    return (f"  {fmt_t(e['timeline_start']):>5}  shot #{e['shot']:<3d} "
            f"{fx:<8} {e['grade']:<7} · {e['why']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", default="edl.json")
    ap.add_argument("--at", type=float, default=None,
                    help="explain only the cut playing at this timeline second")
    ap.add_argument("--kind", default=None,
                    help="only cuts of this kind (fill|detonation|predrop_hold|...)")
    args = ap.parse_args()

    data = json.load(open(args.edl))
    edl = data["edl"]

    if args.at is not None:
        e = next((c for c in edl
                  if c["timeline_start"] <= args.at < c["timeline_end"]), None)
        if e is None:
            print(f"[why] no cut at {args.at}s (timeline ends "
                  f"{edl[-1]['timeline_end']:.1f}s)")
            return 1
        print(f'Why does {fmt_t(args.at)} look like this?')
        print(f'  shot #{e["shot"]}  ·  effect: {e["effect"]}  ·  grade: {e["grade"]}'
              f'  ·  {e["duration"]}s  ·  {e["section"]}/{e["kind"]}')
        print(f'  → {e["why"]}')
        return 0

    rows = [e for e in edl if args.kind is None or e["kind"] == args.kind]
    print(f'# Provenance — {data.get("song","?")} ({len(rows)} cuts'
          + (f", kind={args.kind}" if args.kind else "") + ")")
    for e in rows:
        print(line(e))
    # a compact tally of where cuts come from
    kinds = {}
    for e in edl:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    print(f'\n# by kind: {kinds}')
    return 0


if __name__ == "__main__":
    sys.exit(main())
