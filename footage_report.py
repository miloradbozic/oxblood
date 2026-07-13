#!/usr/bin/env python3
"""Footage Report generator — REINVENTION.md R4, proof-of-concept.

Reads footage_model.json and writes footage_report.md: STRATEGY-FIRST (lead
with how the edit will play to this library's strengths; deficits are detail,
never the headline). This is the document the owner sees before the Treatment.
"""
import argparse
import json

import numpy as np


def fmt_t(t):
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def build(fm):
    shots = fm["shots"]
    S = fm["summary"]
    usable = [s for s in shots if not s["junk"]]
    n = len(shots)

    heroes = sorted([s for s in usable if s["is_hero"]],
                    key=lambda s: -s["hero_index"])
    stab = float(np.mean([s["stability"] for s in usable]))
    buckets = {}
    for s in usable:
        buckets[s["bucket"]] = buckets.get(s["bucket"], 0) + 1
    perf_share = buckets.get("performance", 0) / max(len(usable), 1)
    long_holds = [s for s in usable
                  if s["duration"] >= 6 and s["stability"] >= 0.6]
    peaks = sum(len(s["motion_peaks"]) for s in usable)
    anchors = S["palette_anchors"]

    # ---- derive the strategy (the headline) ----
    strengths = []
    if len(heroes) >= 5 and stab >= 0.55:
        strategy = ("Cutting for **holds and hero economy** — this library is "
                    "hero-rich and stable, so peaks are carried by striking "
                    "single shots, not cut-rate.")
    elif perf_share >= 0.3:
        strategy = ("Cutting for **presence** — faces carry this library; "
                    "peaks lean on performance shots, with action as accent.")
    else:
        strategy = ("Cutting for **rhythm and color** — the strongest "
                    "material is motion and palette, so peaks are carried by "
                    "cut-rate and the color arc.")
    if long_holds:
        strengths.append(f"{len(long_holds)} shots support a confident hold "
                         f"of 6s+ (P31 is affordable)")
    if peaks >= n:
        strengths.append(f"{peaks} usable motion peaks with timestamps — "
                         "cut-on-action (P9) has plenty of landing spots")
    if perf_share >= 0.3:
        strengths.append(f"faces appear in {perf_share:.0%} of usable shots — "
                         "the human-presence pulse (P5) is easy to keep")

    lines = []
    lines.append("# Footage Report")
    lines.append(f"*{fm['video']} — {n} shots analyzed, "
                 f"{len(usable)} usable.*\n")
    lines.append(f"## Strategy\n{strategy}\n")
    if strengths:
        lines.append("**What this library affords:**")
        for s in strengths:
            lines.append(f"- {s}")
        lines.append("")

    # ---- heroes ----
    lines.append(f"## Heroes ({len(heroes)})")
    lines.append("Reserved for structural peaks (P1); the best is held for "
                 "the final peak (P7). Heroes play clean (P33).\n")
    for h in heroes:
        face = f", face {h['face_scale']:.0%}" if h["face_scale"] > 0 else ""
        lines.append(f"- shot **#{h['index']}** at {fmt_t(h['start'])} "
                     f"({h['duration']:.1f}s, {h['bucket']}{face}) — "
                     f"hero index {h['hero_index']:.2f}")
    lines.append("")

    # ---- palette ----
    lines.append("## Palette anchors (P20)")
    lines.append("The color arc must travel within these:\n")
    for a in anchors:
        lines.append(f"- `{a['hex']}` — {a['weight']:.0%} of screen time")
    lines.append("")

    # ---- motif ----
    lines.append("## Motif candidates (P25)")
    if S["motif_candidates"]:
        for m in S["motif_candidates"][:3]:
            best = shots[m["best_shot"]]
            lines.append(f"- scene cluster {m['scene_cluster']}: "
                         f"{m['shots']} shots spanning {m['span']:.0%} of the "
                         f"film (best: #{best['index']} at "
                         f"{fmt_t(best['start'])}, comp "
                         f"{best['composition']:.2f})")
    else:
        lines.append("- none found — motif duty falls to the palette arc")
    lines.append("")

    # ---- bookend ----
    pairs = {}
    for s in shots:
        g = s.get("dupe_group")
        if g is not None:
            pairs.setdefault(g, []).append(s)
    bookends = [grp for grp in pairs.values()
                if len(grp) > 1 and
                (grp[-1]["start"] - grp[0]["start"]) >
                0.5 * (shots[-1]["end"] - shots[0]["start"])]
    if bookends:
        g = bookends[0]
        lines.append("## Bookend pair found (P27)")
        lines.append(f"Shots **#{g[0]['index']}** ({fmt_t(g[0]['start'])}) and "
                     f"**#{g[-1]['index']}** ({fmt_t(g[-1]['start'])}) share "
                     "framing at opposite ends of the film — a natural "
                     "opening/closing rhyme.\n")

    # ---- buckets ----
    lines.append("## Content mix (P4)")
    for b in ("performance", "action", "texture", "place"):
        c = buckets.get(b, 0)
        lines.append(f"- {b}: {c} shots ({c / max(len(usable), 1):.0%})")
    lines.append("")

    # ---- detail: deficits last, never the headline ----
    lines.append("<details><summary>Detail: exclusions & caveats</summary>\n")
    junk = [s for s in shots if s["junk"]]
    lines.append(f"- {len(junk)} shots excluded as unusable: "
                 + ", ".join(f"#{s['index']} ({'+'.join(s['junk'])})"
                             for s in junk))
    dupes = sum(len(g) - 1 for g in pairs.values() if len(g) > 1)
    lines.append(f"- {dupes} near-duplicate understudies collapsed (P3)")
    lines.append(f"- mean stability {stab:.2f} — "
                 + ("stable; long holds are safe (P19)" if stab >= 0.55 else
                    "handheld-leaning; effect budget capped (P40)"))
    lines.append("</details>")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="footage_model.json")
    ap.add_argument("--out", default="footage_report.md")
    args = ap.parse_args()
    fm = json.load(open(args.model))
    md = build(fm)
    with open(args.out, "w") as f:
        f.write(md + "\n")
    print(f"[report] wrote {args.out} ({len(md.splitlines())} lines)")


if __name__ == "__main__":
    main()
