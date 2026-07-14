#!/usr/bin/env python3
"""Treatment diff — REINVENTION.md P42 ("diff as consent").

Every GLOBAL redirect (a prompt that amends the Treatment) must show its
Treatment diff before it spends a render — the diff is the product's consent
mechanism, and it is non-optional. This module compiles the amended Treatment
the exact same way the compiler will (shared `amend_treatment`) and prints the
human-readable changed lines: texture families, per-section grade / effect
budget, and the climax hero. Pins and bans are local overrides, not Treatment
amendments, so they are summarised, not diffed.

Usage:
  treatment_diff.py --ledger ledger.json          # diff the pending amendments
  treatment_diff.py --to treatment_other.json      # diff two treatment files
"""
import argparse
import copy
import json
import os
import sys

from compile_treatment import amend_treatment


def apply_ledger(base_T, ledger, shots_by_index):
    """Return (amended treatment copy, list of amend ops, pins, bans)."""
    T = copy.deepcopy(base_T)
    amends, pins, bans = [], [], []
    for e in ledger.get("entries", []):
        op = e["op"]
        if op["type"] == "amend":
            amends.append(op)
            amend_treatment(T, op, shots_by_index)
        elif op["type"] == "pin":
            pins.append(op)
        elif op["type"] == "ban":
            bans.append(op)
    return T, amends, pins, bans


def _sec_label(T, i):
    s = T["sections"][i]
    return f"§{i} {s['label']} @{int(s['start'])//60}:{int(s['start'])%60:02d}"


def diff_lines(base, new):
    """Human-readable changed lines between two treatments."""
    L = []
    # texture families (P22)
    if base["texture_families"] != new["texture_families"]:
        L.append(f"  Texture families (P22): {base['texture_families']} "
                 f"→ {new['texture_families']}")
    # per-section grade / effect budget (P20 / P29)
    for i, (a, b) in enumerate(zip(base["sections"], new["sections"])):
        if a["grade"] != b["grade"]:
            L.append(f"  {_sec_label(new, i)}: grade '{a['grade']}' → '{b['grade']}'")
        if a["effect_budget"] != b["effect_budget"]:
            L.append(f"  {_sec_label(new, i)}: effect budget "
                     f"{a['effect_budget']:.0%} → {b['effect_budget']:.0%}")
    # climax hero (P7 / P11)
    ha, hb = base["heroes"], new["heroes"]
    if ha.get("climax_hero") != hb.get("climax_hero"):
        def bkt(T, idx):
            for d in T["heroes"]["detonations"]:
                if d["shot"] == idx:
                    return d["bucket"]
            return "?"
        L.append(f"  Climax hero (P7/P11): #{ha.get('climax_hero')} "
                 f"({bkt(base, ha.get('climax_hero'))}) → #{hb.get('climax_hero')} "
                 f"({bkt(new, hb.get('climax_hero'))})")
    return L


def render_diff(base_T, ledger, footage):
    shots = {s["index"]: s for s in footage["shots"]}
    new_T, amends, pins, bans = apply_ledger(base_T, ledger, shots)
    lines = diff_lines(base_T, new_T)

    out = ["", "── Treatment diff (P42) — what this re-render will change ──"]
    if lines:
        out += lines
    else:
        out.append("  (no Treatment fields change)")
    if pins or bans:
        out.append(f"  + {len(pins)} pin(s), {len(bans)} ban(s) — local overrides "
                   "applied on top (not diffed here)")
    out.append("───────────────────────────────────────────────────────────")
    return "\n".join(out), bool(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--treatment", default="treatment.json")
    ap.add_argument("--footage", default="footage_model.json")
    ap.add_argument("--ledger", default="ledger.json")
    ap.add_argument("--to", default=None,
                    help="diff against another treatment.json instead of a ledger")
    args = ap.parse_args()

    base = json.load(open(args.treatment))
    if args.to:
        other = json.load(open(args.to))
        lines = diff_lines(base, other)
        print("\n── Treatment diff (P42) ──")
        print("\n".join(lines) if lines else "  (no Treatment fields change)")
        print("──────────────────────────")
        return 0

    ledger = (json.load(open(args.ledger))
              if os.path.exists(args.ledger) else {"entries": []})
    footage = json.load(open(args.footage))
    text, changed = render_diff(base, ledger, footage)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
