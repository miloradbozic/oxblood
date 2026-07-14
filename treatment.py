#!/usr/bin/env python3
"""Treatment generator — REINVENTION.md core loop, step 3.

Reads audio_analysis.json (musical structure) + footage_model.json (the
perceptual layer) and writes a TREATMENT: the one-page creative plan the whole
edit compiles from. This is where the editorial grammar (REINVENTION.md, P1–P42)
is instantiated as concrete decisions BEFORE any cut exists — a director writing
the plan, not an editor deciding shot by shot.

Outputs:
  treatment.json  — machine-readable, the compiler's single input
  TREATMENT.md    — the human-readable contract the owner reads / edits

Every field cites the principle it satisfies. Deterministic given --seed.
"""
import argparse
import json
import random
import statistics
import sys

# --- editorial grammar constants (from the rulebook) --------------------------

# cut density by structure label — beats per cut (P8 varies within; this is the
# section's baseline). Mirrors sequence.py so the compiler stays consistent.
# `peak`/`floor` are the synthesized-structure labels (R3): a pseudo-peak cuts
# SLOWER than a real drop (the cut floor rises when there's no drop to detonate).
CUT_BEATS = {"drop": 2, "high": 4, "mid": 6, "low": 8, "build": "accel",
             "intro": 8, "outro": 8, "peak": 4, "floor": 8}

# content-bucket targets per section type (P4), ±15% tolerance. Values are
# percentages performance / action / texture / place.
BUCKETS = {
    "drop":  (60, 25, 15, 0),
    "high":  (45, 30, 15, 10),
    "build": (40, 35, 15, 10),
    "mid":   (40, 25, 25, 10),
    "low":   (35, 20, 25, 20),
    "intro": (10, 20, 30, 40),
    "outro": (20, 15, 25, 40),
    "peak":  (45, 30, 15, 10),
    "floor": (30, 20, 25, 25),
}

# effect budget: fraction of cuts that may carry a non-grade effect (P29/P34).
# Synthesized-structure sections (peak/floor) keep effects near zero — R3 says
# the form is carried by the arc and holds, not effects.
EFFECT_BUDGET = {"drop": 0.50, "high": 0.30, "build": 0.35,
                 "mid": 0.15, "low": 0.12, "intro": 0.10, "outro": 0.15,
                 "peak": 0.10, "floor": 0.0}

# colour arc ramp (P20): energy tier -> section grade. One arc, cold->punchy,
# every point staying inside the footage palette. Grades exist in effects.py.
GRADE_RAMP = [(0.20, "cool"), (0.40, "mono"), (0.60, "bleach"),
              (0.80, "none"), (1.01, "punch")]

# texture families (P22): named effect vocabularies. A treatment picks ≤2 and
# every effect in the video must come from them.
FAMILIES = {
    "bloom":      ["bloom", "flash"],        # optical glow / light accents
    "speed_ramp": ["fast", "slow", "zoom_in"],  # motion, to land peaks (P18)
    "glitch":     ["prism", "echo"],
    "liquid":     ["ripple", "liquid", "shatter"],
    "mono_smear": ["wobble", "wobble_color"],
    "kaleido":    ["mirror"],
    "false_col":  ["thermal", "neon"],
}


def grade_for(energy):
    for hi, g in GRADE_RAMP:
        if energy < hi:
            return g
    return "punch"


# --- treatment assembly -------------------------------------------------------

def choose_strategy(shots, usable):
    heroes = [s for s in usable if s["is_hero"]]
    stab = sum(s["stability"] for s in usable) / max(len(usable), 1)
    perf = sum(1 for s in usable if s["bucket"] == "performance") / max(len(usable), 1)
    if len(heroes) >= 5 and stab >= 0.55:
        return ("holds_and_hero_economy",
                "Hero-rich and stable — peaks are carried by held hero shots, "
                "not cut-rate. Restraint is the house style (P29, P31, P33).")
    if perf >= 0.3:
        return ("presence",
                "Faces carry this library — peaks lean on performance shots, "
                "action as accent (P35).")
    return ("rhythm_and_colour",
            "Strongest material is motion and palette — peaks are carried by "
            "cut-rate and the colour arc, not held heroes (P34).")


def choose_families(strategy, usable):
    """Pick ≤2 texture families (P22) suited to the library."""
    stab = sum(s["stability"] for s in usable) / max(len(usable), 1)
    if strategy == "holds_and_hero_economy":
        return ["bloom", "speed_ramp"]      # atmosphere + peak-landing motion
    if stab < 0.5:
        return ["mono_smear", "bloom"]      # shaky -> smear hides it (P40)
    return ["speed_ramp", "glitch"]


def build_palette_arc(sections, anchors):
    arc = []
    for i, s in enumerate(sections):
        arc.append({"section": i, "label": s["label"],
                    "grade": grade_for(s["energy"]),
                    "note": f"E={s['energy']:.2f}"})
    return {"anchors": [{"hex": a["hex"], "weight": a["weight"]} for a in anchors],
            "direction": "cold/desaturated verses -> punchier drops, "
                         "always inside the anchors (P20)",
            "arc": arc}


# a detonation is a *moment of presence*, not just a pretty frame — so a hero's
# suitability to detonate a peak weights composition (hero_index) AND content
# bucket. A held `place` shot makes a weak climax; a face/action lands.
BUCKET_DETON_BONUS = {"performance": 0.08, "action": 0.05,
                      "texture": 0.0, "place": -0.05}


def deton_score(s):
    return s["hero_index"] + BUCKET_DETON_BONUS.get(s["bucket"], 0.0)


def assign_heroes(sections, shots):
    """Map heroes to structural peaks. Best hero -> LAST peak (P7); quality
    rises toward the climax (P28). Each peak's first frame is a hero (P11).
    Detonation suitability weights content bucket, not composition alone — the
    climax should land on a face or an action, not a still `place` shot."""
    heroes = sorted((s for s in shots if s["is_hero"]),
                    key=lambda s: -deton_score(s))
    peaks = [(i, s) for i, s in enumerate(sections)
             if s["label"] in ("drop", "high", "peak")]
    if not peaks or not heroes:
        return {"detonations": [], "climax_hero": None, "reserve": []}

    picked = heroes[:len(peaks)]
    # escalate: earliest peak gets the lowest-suitability of the picked set,
    # latest peak (climax) gets the best.
    by_time = sorted(peaks, key=lambda p: p[1]["start"])
    by_quality_asc = sorted(picked, key=deton_score)
    detonations = []
    for (sec_i, sec), hero in zip(by_time, by_quality_asc):
        detonations.append({
            "section": sec_i, "label": sec["label"], "at": sec["start"],
            "shot": hero["index"], "hero_index": hero["hero_index"],
            "bucket": hero["bucket"],
            "role": "climax" if sec is by_time[-1][1] else "detonation"})
    reserve = [h["index"] for h in heroes[len(peaks):]]
    return {"detonations": detonations,
            "climax_hero": by_quality_asc[-1]["index"],
            "reserve": reserve}


def elect_motif(footage, bookend_cluster):
    """Elect one recurring image (P25); plan escalating recurrences (P28)."""
    cands = [m for m in footage["summary"]["motif_candidates"]
             if m["scene_cluster"] != bookend_cluster]
    if not cands:
        cands = footage["summary"]["motif_candidates"]
    if not cands:
        return None
    m = cands[0]
    members = sorted((s for s in footage["shots"]
                      if s.get("scene_cluster") == m["scene_cluster"]),
                     key=lambda s: -s["composition"])
    shots = [s["index"] for s in members[:3]]
    return {"scene_cluster": m["scene_cluster"], "best_shot": m["best_shot"],
            "shots": shots,
            "recurrences": [
                {"when": "intro (first 20% — establish)", "escalation": "clean, wide"},
                {"when": "second verse / mid", "escalation": "tighter framing"},
                {"when": "before the final drop", "escalation": "longer hold + grade shift"}]}


def find_bookend(footage, duration_hint):
    """A dupe pair framing opposite ends of the FILM = a natural open/close
    rhyme (P27)."""
    groups = {}
    for s in footage["shots"]:
        g = s.get("dupe_group")
        if g is not None:
            groups.setdefault(g, []).append(s)
    span_all = footage["shots"][-1]["end"] - footage["shots"][0]["start"]
    best = None
    for gid, grp in groups.items():
        if len(grp) < 2:
            continue
        grp = sorted(grp, key=lambda s: s["start"])
        span = (grp[-1]["start"] - grp[0]["start"]) / max(span_all, 1e-9)
        if span > 0.5 and (best is None or span > best[0]):
            best = (span, gid, grp)
    if best is None:
        return None
    _, gid, grp = best
    return {"cluster": gid, "open_shot": grp[0]["index"],
            "close_shot": grp[-1]["index"],
            "note": "same framing at opposite ends of the film — open on it, "
                    "close on it (P27)"}


def plan_holds(sections, shots, synthesized=False):
    # pre-drop hold (P10): the 2 bars before each drop (or pseudo-peak) are one
    # calm shot. Synthesized structure re-anchors P10 onto pseudo-peaks (R3).
    anchor = ("drop", "peak") if synthesized else ("drop",)
    pre = [{"before_drop_at": s["start"], "bars": 2,
            "note": "one unbroken calm shot with rising tension (P10)"}
           for s in sections if s["label"] in anchor]
    # confident hold (P31): the calmest sustained section gets a >=8s held shot,
    # but never a section that already owns the pre-drop hold (P10). When the
    # structure is synthesized, R3 makes the confident hold mandatory TWICE — it
    # becomes a primary form-carrier, not a single flourish.
    predrop = {i - 1 for i, s in enumerate(sections)
               if s["label"] in anchor and i - 1 >= 0}
    lows = [(i, s) for i, s in enumerate(sections)
            if s["label"] in ("low", "mid", "floor") and i not in predrop]
    long_enough = [s for s in shots if s["duration"] >= 8 and s["stability"] >= 0.6
                   and not s["junk"]]
    cands = [x["index"] for x in
             sorted(long_enough, key=lambda x: -x["duration"])[:3]]
    confident, confident_sections = None, []
    if lows and long_enough:
        by_len = sorted(lows, key=lambda p: -(p[1]["end"] - p[1]["start"]))
        want = 2 if synthesized else 1
        for i, s in by_len[:want]:
            confident_sections.append(i)
        confident = {"section": confident_sections[0], "min_seconds": 8,
                     "sections": confident_sections,
                     "candidate_shots": cands,
                     "note": "hold one shot >=8s — the moment that says someone "
                             "chose this (P31)"
                             + (" — mandatory x2, carrying the form (R3)"
                                if synthesized else "")}
    return {"pre_drop": pre, "confident": confident}


def per_section_intents(sections):
    out = []
    for i, s in enumerate(sections):
        lab = s["label"]
        pb = BUCKETS.get(lab, BUCKETS["mid"])
        out.append({
            "section": i, "label": lab,
            "start": s["start"], "end": s["end"], "energy": s["energy"],
            "cut_beats": CUT_BEATS.get(lab, 8),
            "bucket_pct": {"performance": pb[0], "action": pb[1],
                           "texture": pb[2], "place": pb[3]},
            "effect_budget": EFFECT_BUDGET.get(lab, 0.15),
            "grade": grade_for(s["energy"]),
        })
    return out


def generate(audio, footage, seed=0):
    rng = random.Random(seed)
    shots = footage["shots"]
    usable = [s for s in shots if not s["junk"]]
    sections = audio["sections"]
    structure = audio.get("structure", {"synthesized": False, "has_drop": True})
    synth = structure.get("synthesized", False)

    strat_key, strat_text = choose_strategy(shots, usable)
    if synth:
        # R3: honesty first — the plan declares it is carried by color/patience.
        strat_text = ("**No drop detected — this edit is carried by color and "
                      "patience (R3).** Peaks are pseudo-elected by energy; the "
                      "palette arc and two confident holds carry the form, and "
                      "effects stay near zero. ") + strat_text
    families = choose_families(strat_key, usable)
    bookend = find_bookend(footage, audio["duration"])
    motif = elect_motif(footage, bookend["cluster"] if bookend else -1)
    intents = per_section_intents(sections)

    # P40 — shake caps effects. When the library is handheld-leaning, shake and
    # treatment compound into mush: cap every section's effect budget at half.
    med_stab = statistics.median(s["stability"] for s in usable) if usable else 1.0
    p40 = med_stab < 0.5
    if p40:
        for s in intents:
            s["effect_budget"] = round(s["effect_budget"] * 0.5, 3)
    # R3: with no drop, the arc is the form — hold effects to near zero.
    if synth:
        for s in intents:
            s["effect_budget"] = round(min(s["effect_budget"], 0.1) * 0.5, 3)

    return {
        "song": audio["song"], "video": footage["video"],
        "duration": audio["duration"], "tempo": audio["tempo"],
        "seed": seed,
        "strategy": {"key": strat_key, "text": strat_text},
        "structure": structure,
        "median_stability": round(med_stab, 3),
        "shake_cap": p40,
        "texture_families": families,
        "family_vocabulary": {f: FAMILIES[f] for f in families},
        "palette": build_palette_arc(sections, footage["summary"]["palette_anchors"]),
        "heroes": assign_heroes(sections, shots),
        "motif": motif,
        "bookend": bookend,
        "holds": plan_holds(sections, shots, synthesized=synth),
        "sections": intents,
    }


# --- human-readable render ----------------------------------------------------

def fmt_t(t):
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def render_md(T):
    L = []
    L.append(f"# Treatment — {T['song']}")
    L.append(f"*{T['video']} · {fmt_t(T['duration'])} · {T['tempo']:.0f} BPM · "
             f"seed {T['seed']}*\n")
    L.append(f"## Strategy\n{T['strategy']['text']}\n")
    if T.get("shake_cap"):
        L.append(f"> Handheld-leaning footage (median stability "
                 f"{T['median_stability']:.2f}) — effect budget capped at half "
                 "quota so shake and treatment don't compound into mush (P40).\n")

    fams = ", ".join(f"**{f}** ({'/'.join(T['family_vocabulary'][f])})"
                     for f in T["texture_families"])
    L.append(f"## Texture families (P22)\nEvery effect comes from: {fams}. "
             "Nothing else.\n")

    L.append("## Palette arc (P20)")
    L.append("Anchors: " + " · ".join(f"`{a['hex']}` {a['weight']:.0%}"
                                       for a in T["palette"]["anchors"]))
    L.append(f"Direction: {T['palette']['direction']}\n")

    h = T["heroes"]
    L.append("## Hero plan (P1 / P7 / P11)")
    L.append(f"Best hero **#{h['climax_hero']}** is saved for the final peak (P7). "
             "Each peak detonates on a hero at its motion peak (P11); quality "
             "rises toward the climax (P28):")
    for d in h["detonations"]:
        L.append(f"- {fmt_t(d['at'])} {d['label']:5s} → shot **#{d['shot']}** "
                 f"(idx {d['hero_index']:.2f}, {d['bucket']}) — {d['role']}")
    L.append(f"\nReserve heroes (play clean, P33): "
             f"{', '.join('#'+str(x) for x in h['reserve']) or '—'}\n")

    if T["motif"]:
        m = T["motif"]
        L.append("## Motif (P25 / P28)")
        L.append(f"Elected image: scene cluster {m['scene_cluster']} "
                 f"(shots {', '.join('#'+str(s) for s in m['shots'])}). Recurs, "
                 "escalating each time:")
        for r in m["recurrences"]:
            L.append(f"- {r['when']} — {r['escalation']}")
        L.append("")

    if T["bookend"]:
        b = T["bookend"]
        L.append("## Bookend (P27)")
        L.append(f"Open on **#{b['open_shot']}**, close on **#{b['close_shot']}** "
                 f"— {b['note']}\n")

    ho = T["holds"]
    L.append("## Holds")
    for p in ho["pre_drop"]:
        L.append(f"- **Pre-drop hold** at {fmt_t(p['before_drop_at'])}: "
                 f"{p['bars']} bars, {p['note']}")
    if ho["confident"]:
        c = ho["confident"]
        secs = ", ".join(str(x) for x in c.get("sections", [c["section"]]))
        L.append(f"- **Confident hold** in section(s) {secs}: "
                 f"{c['note']} (candidates "
                 f"{', '.join('#'+str(x) for x in c['candidate_shots'])})")
    L.append("")

    L.append("## Per-section intent")
    L.append("| # | time | label | cut | grade | fx≤ | perf/act/tex/place |")
    L.append("|---|------|-------|-----|-------|-----|--------------------|")
    for s in T["sections"]:
        b = s["bucket_pct"]
        cut = s["cut_beats"] if s["cut_beats"] != "accel" else "8→2"
        L.append(f"| {s['section']} | {fmt_t(s['start'])} | {s['label']} | "
                 f"{cut}b | {s['grade']} | {s['effect_budget']:.0%} | "
                 f"{b['performance']}/{b['action']}/{b['texture']}/{b['place']} |")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default="audio_analysis.json")
    ap.add_argument("--footage", default="footage_model.json")
    ap.add_argument("--out", default="treatment.json")
    ap.add_argument("--md", default="TREATMENT.md")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    audio = json.load(open(args.audio))
    footage = json.load(open(args.footage))
    T = generate(audio, footage, seed=args.seed)
    json.dump(T, open(args.out, "w"), indent=1)
    open(args.md, "w").write(render_md(T) + "\n")
    print(f"[treatment] wrote {args.out} + {args.md}")

    h = T["heroes"]
    print(f"[treatment] strategy: {T['strategy']['key']}")
    print(f"[treatment] families: {T['texture_families']}")
    print(f"[treatment] {len(h['detonations'])} hero detonations, "
          f"climax hero #{h['climax_hero']}, {len(h['reserve'])} in reserve")
    print(f"[treatment] motif cluster: "
          f"{T['motif']['scene_cluster'] if T['motif'] else None}; "
          f"bookend: {(T['bookend']['open_shot'], T['bookend']['close_shot']) if T['bookend'] else None}")


if __name__ == "__main__":
    sys.exit(main())
