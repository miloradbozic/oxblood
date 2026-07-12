#!/usr/bin/env python3
"""Stage 4 — Sequencer (the "brain").

Walks the beat grid and decides cut points, which shot fills each slot, and
(v1) which effect + colour grade each cut gets.

v0/v1 rules (deliberately simple, per spec):
  - cut density: 1 bar (4 beats) per shot in HIGH-energy sections,
    2 bars (8 beats) elsewhere.
  - shot pick: weighted-random among shots whose normalised motion roughly
    matches the audio energy; avoid near-black shots and the last N picks.
  - effect (v1): chosen musically. The vocabulary and how each effect maps to
    an ffmpeg filter live in effects.py.

MODES (v2) — the effect/grade/caption *policy* is swappable, everything else
(the beat walk, shot picking, frame-exact render) is shared:
  - needle_drop : the default house style — beat-cut energy, speed ramps,
    zoom punch-ins, stutters, punchy grades.
  - cover_story : editorial fashion — mono/bleach grades, slow-mo and held
    'freeze' poses, Playfair captions (a title card, hero look-numbers on each
    section, a sign-off). Deliberately calm — no fast/stutter/zoom churn.

Output: edl.json — a flat, human-readable, hand-editable cut list. This is the
contract with the renderer.
"""
import argparse
import json
import sys

import numpy as np

import effects

MODES = ["needle_drop", "cover_story", "wobble", "wobble_color", "auto"]

BAR_BEATS = 4
RECENT_N = 8          # don't reuse a shot within this many picks
MIN_BRIGHT = 0.04     # exclude essentially-black shots (e.g. end credits)
SIGMA = 0.28          # softness of motion<->energy matching

HOT = ("high", "drop")
MAX_FREEZE_SEC = 2.2  # a freeze held longer than this reads as "video stopped"


def cut_step(label):
    """Beats per cut for each structure label — drop = rapid, low = spacious."""
    return {"drop": 2, "high": 4, "mid": 6, "low": 8}.get(label, 8)


def bucket(label):
    """Collapse structure labels to the buckets the mode effect-policies use."""
    if label in ("drop", "high", "build"):
        return "high"
    if label in ("intro", "outro"):
        return label
    return "low"


def wchoice(rng, options):
    """options: list of (item, weight). Returns a weighted-random item."""
    total = sum(w for _, w in options)
    r = rng.random() * total
    acc = 0.0
    for it, w in options:
        acc += w
        if r <= acc:
            return it
    return options[-1][0]


def choose_effect(mode, section, section_start, last_effect, rng):
    """Pick (effect, grade) for a slot given its musical context and mode."""
    if mode == "cover_story":
        return _choose_cover(section, section_start, last_effect, rng)
    if mode in ("wobble", "wobble_color"):
        return _choose_wobble(section, rng, color=(mode == "wobble_color"))
    if mode == "auto":
        return _choose_auto(section, section_start, last_effect, rng)
    return _choose_needle(section, section_start, last_effect, rng)


def _choose_auto(section, section_start, last_effect, rng):
    """Intelligent full-palette policy: deploy the WHOLE effect library by
    energy — punchy motion/glitch on the hot parts, dreamy/atmospheric on the
    calm parts — with the rare, striking looks (mirror/thermal/neon/shatter)
    used sparingly as accents."""
    if section == "high":            # drops / high / builds
        if section_start and rng.random() < 0.6:
            effect = wchoice(rng, [("flash", 1), ("zoom_in", 1), ("mirror", 1)])
        else:
            effect = wchoice(rng, [
                ("cut", 0.22), ("fast", 0.20), ("zoom_in", 0.12),
                ("stutter", 0.10), ("prism", 0.10), ("reverse", 0.08),
                ("echo", 0.06), ("mirror", 0.05), ("flash", 0.04),
                ("thermal", 0.03)])
        grade = wchoice(rng, [("none", 0.4), ("punch", 0.4),
                              ("warm", 0.1), ("cool", 0.1)])
    elif section == "low":           # verses / breakdowns — dreamy, atmospheric
        effect = wchoice(rng, [
            ("slow", 0.20), ("cut", 0.16), ("freeze", 0.12), ("bloom", 0.12),
            ("liquid", 0.10), ("echo", 0.08), ("wobble_color", 0.07),
            ("ripple", 0.06), ("prism", 0.05), ("neon", 0.02), ("shatter", 0.02)])
        grade = wchoice(rng, [("none", 0.4), ("cool", 0.18), ("bw", 0.14),
                              ("mono", 0.14), ("sepia", 0.14)])
    else:                            # intro / outro — soft bookends
        effect = wchoice(rng, [("slow", 0.32), ("freeze", 0.24),
                               ("bloom", 0.22), ("liquid", 0.12), ("cut", 0.10)])
        grade = wchoice(rng, [("none", 0.45), ("cool", 0.2),
                              ("bw", 0.15), ("bleach", 0.2)])
    if effect == last_effect and effect != "cut":
        effect = "cut"
    return effect, grade


def _choose_wobble(section, rng, color=False):
    """'Wobble' mode: the WHOLE video in the motion-smear look, smear amount
    varied by section energy (high = heavier, low = softer). color=True keeps the
    footage's colour (wobble_color_*), else the dark B&W noir variants."""
    p = "wobble_color" if color else "wobble"
    if section == "high":
        effect = wchoice(rng, [(f"{p}_heavy", 0.6), (p, 0.4)])
    elif section == "low":
        effect = wchoice(rng, [(f"{p}_soft", 0.6), (p, 0.4)])
    else:  # intro / outro — calm bookends
        effect = wchoice(rng, [(f"{p}_soft", 0.7), (p, 0.3)])
    return effect, "none"


def _choose_needle(section, section_start, last_effect, rng):
    """Default 'Needle Drop' house style: beat-cut energy + speed/zoom churn."""
    if section == "high":
        if section_start and rng.random() < 0.55:
            effect = wchoice(rng, [("flash", 1), ("zoom_in", 1)])  # accent drop
        else:
            effect = wchoice(rng, [
                ("cut", 0.32), ("fast", 0.26), ("stutter", 0.14),
                ("zoom_in", 0.14), ("reverse", 0.14)])
        grade = wchoice(rng, [("none", 0.5), ("punch", 0.4), ("warm", 0.1)])
    elif section == "low":
        effect = wchoice(rng, [
            ("cut", 0.44), ("slow", 0.30), ("zoom_in", 0.16), ("reverse", 0.10)])
        grade = wchoice(rng, [
            ("none", 0.52), ("bw", 0.2), ("cool", 0.16), ("sepia", 0.12)])
    else:  # intro / outro
        effect = wchoice(rng, [("cut", 0.5), ("slow", 0.3), ("zoom_in", 0.2)])
        grade = wchoice(rng, [("none", 0.6), ("cool", 0.2), ("bw", 0.2)])

    # don't fire the same non-trivial effect twice in a row
    if effect == last_effect and effect != "cut":
        effect = "cut"
    return effect, grade


def _choose_cover(section, section_start, last_effect, rng):
    """'Cover Story': editorial mono/bleach, slow-mo and held freeze 'poses'.
    The first cut of a section is always a hero freeze (its caption is added by
    the sequencer). Deliberately calm — no fast/stutter/zoom churn."""
    if section_start:
        effect = "freeze"                      # hero pose, held for the bar
    elif section == "high":
        effect = wchoice(rng, [("cut", 0.40), ("freeze", 0.34), ("slow", 0.26)])
    elif section == "low":
        effect = wchoice(rng, [("slow", 0.42), ("freeze", 0.30), ("cut", 0.28)])
    else:  # intro / outro title cards
        effect = wchoice(rng, [("freeze", 0.5), ("slow", 0.35), ("cut", 0.15)])
    grade = wchoice(rng, [("mono", 0.62), ("bleach", 0.38)])

    # avoid two identical non-cut effects back-to-back, but keep hero freezes
    if effect == last_effect and effect != "cut" and not section_start:
        effect = "cut"
    return effect, grade


def per_beat_labels(audio):
    """Per-beat structure label + the (start,end) beat bounds of each beat's
    segment (the bounds let us accelerate cuts through a 'build')."""
    n = audio["n_beats"]
    labels = ["low"] * n
    seg = [(0, n)] * n
    for s in audio["sections"]:
        a, b = s["beat_start"], min(s["beat_end"], n)
        for beat in range(a, b):
            labels[beat] = s["label"]
            seg[beat] = (a, b)
    return labels, seg


def pick_shot(shots, target_energy, need_len, recent, rng):
    """Weighted-random shot whose motion matches target_energy, long enough,
    not near-black, not used recently. Returns a shot dict or None."""
    pool = [s for s in shots
            if s["duration"] >= need_len
            and s["brightness"] >= MIN_BRIGHT
            and s["index"] not in recent]
    if not pool:  # relax the recent-use constraint before giving up
        pool = [s for s in shots
                if s["duration"] >= need_len and s["brightness"] >= MIN_BRIGHT]
    if not pool:
        return None
    weights = []
    for s in pool:
        diff = s["motion_norm"] - target_energy
        weights.append(max(np.exp(-(diff * diff) / (2 * SIGMA * SIGMA)), 1e-4))
    total = sum(weights)
    r = rng.random() * total
    acc = 0.0
    for s, w in zip(pool, weights):
        acc += w
        if r <= acc:
            return s
    return pool[-1]


def sequence(audio, video, seed=0, mode="needle_drop"):
    import random
    rng = random.Random(seed)
    beats = audio["beat_times"]
    n = len(beats)
    energy = audio["beat_energy"]
    labels, seg = per_beat_labels(audio)
    duration = audio["duration"]
    shots = video["shots"]

    slots = []  # (t_start, t_end, target_energy, section_label, is_section_start)

    if beats[0] > 0.15:
        slots.append((0.0, beats[0], energy[0] * 0.5, "intro", False))

    i = 0
    prev_label = None
    while i < n - 1:
        lab = labels[i]
        if lab == "build":                     # accelerate cuts into the drop
            a, b = seg[i]
            prog = (i - a) / max(1, b - a)
            step = max(2, int(round(np.interp(prog, [0.0, 1.0], [8, 2]))))
        else:
            step = cut_step(lab)
        j = min(i + step, n - 1)
        seg_e = float(np.mean(energy[i:j])) if j > i else energy[i]
        is_start = (lab in HOT) and (prev_label not in HOT)
        slots.append((beats[i], beats[j], seg_e, lab, is_start))
        prev_label = lab
        i = j

    if duration - beats[-1] > 0.15:
        slots.append((beats[-1], duration, energy[-1] * 0.5, "outro", False))

    edl = []
    recent = []
    last_effect = None
    look_no = 1          # Cover Story: running "look" number for hero captions
    fx_counts = {}
    for k, (t0, t1, tgt, lab, is_start) in enumerate(slots):
        D = t1 - t0
        effect, grade = choose_effect(mode, bucket(lab), is_start, last_effect, rng)

        # a drop's first cut gets a guaranteed 'hit'
        if lab == "drop" and is_start:
            if mode == "needle_drop":
                effect, grade = "flash", "punch"
            elif mode == "auto":
                effect = wchoice(rng, [("flash", 1), ("mirror", 1), ("zoom_in", 1)])
                grade = "punch"
            elif mode in ("wobble", "wobble_color"):
                effect = "wobble_color_heavy" if mode == "wobble_color" else "wobble_heavy"
                grade = "none"
            # cover_story already lands a hero freeze on section starts

        # a long freeze is a still image, which breaks the flow — on long slots
        # swap it for slow-mo (equally calm, but the image keeps moving)
        if effect == "freeze" and D > MAX_FREEZE_SEC:
            effect = "slow"

        # Cover Story editorial captions: title card, hero look-numbers, sign-off
        text = None
        if mode == "cover_story":
            if lab == "intro":
                text = "COVER STORY"
            elif lab == "outro":
                text = "FIN"
            elif is_start:
                text = f"N°{look_no:02d}"
                look_no += 1

        # required source length depends on the effect (fast needs 2x, etc.)
        need_len = D * effects.source_factor(effect)
        shot = pick_shot(shots, tgt, need_len, recent, rng)
        if shot is None:  # no shot long enough -> fall back to a plain cut
            effect, grade = "cut", grade
            need_len = D
            shot = pick_shot(shots, tgt, need_len, recent, rng)
        if shot is None:  # truly nothing (shouldn't happen)
            shot = max(shots, key=lambda s: s["duration"])
            need_len = min(need_len, shot["duration"])

        max_off = max(0.0, shot["duration"] - need_len)
        off = rng.random() * max_off
        src_start = shot["start"] + off
        src_end = src_start + need_len
        speed = {"fast": 2.0, "slow": 0.5}.get(effect, 1.0)

        entry = {
            "index": k,
            "shot": shot["index"],
            "timeline_start": round(t0, 3),
            "timeline_end": round(t1, 3),
            "duration": round(D, 3),
            "start_in_source": round(src_start, 3),
            "end_in_source": round(src_end, 3),
            "effect": effect,
            "grade": grade,
            "speed": speed,
            "section": lab,
            "target_energy": round(tgt, 3),
            "shot_motion": shot["motion_norm"],
        }
        if text:
            entry["text"] = text
        edl.append(entry)
        recent.append(shot["index"])
        if len(recent) > RECENT_N:
            recent.pop(0)
        last_effect = effect
        fx_counts[effect] = fx_counts.get(effect, 0) + 1

    return {
        "song": audio["song"],
        "video": video["video"],
        "fps": video["fps"],
        "tempo": audio["tempo"],
        "duration": duration,
        "seed": seed,
        "mode": mode,
        "n_cuts": len(edl),
        "effect_counts": fx_counts,
        "edl": edl,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default="audio_analysis.json")
    ap.add_argument("--shots", default="shot_library.json")
    ap.add_argument("--out", default="edl.json")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--mode", default="needle_drop", choices=MODES)
    args = ap.parse_args()

    audio = json.load(open(args.audio))
    video = json.load(open(args.shots))
    result = sequence(audio, video, seed=args.seed, mode=args.mode)

    with open(args.out, "w") as f:
        json.dump(result, f, indent=2)
    print(f"[seq] wrote {args.out}  (mode={args.mode})", flush=True)

    edl = result["edl"]
    durs = np.array([e["duration"] for e in edl])
    used = set(e["shot"] for e in edl)
    grades = {}
    for e in edl:
        grades[e["grade"]] = grades.get(e["grade"], 0) + 1
    caps = sum(1 for e in edl if e.get("text"))
    print(f"[seq] {len(edl)} cuts, {len(used)} distinct shots used")
    print(f"[seq] effects: {result['effect_counts']}")
    print(f"[seq] grades:  {grades}")
    print(f"[seq] captions: {caps}")
    print(f"[seq] slot durations: min={durs.min():.2f} "
          f"med={np.median(durs):.2f} max={durs.max():.2f}s")
    print(f"[seq] timeline covers 0 -> {edl[-1]['timeline_end']:.2f}s "
          f"(song {result['duration']:.2f}s)")
    gaps = [round(edl[i+1]["timeline_start"] - edl[i]["timeline_end"], 4)
            for i in range(len(edl) - 1)]
    print(f"[seq] max timeline gap between slots: {max(abs(g) for g in gaps)}")
    print("[seq] first 6 cuts:")
    for e in edl[:6]:
        print(f"   slot {e['index']:2d} [{e['timeline_start']:6.2f}->"
              f"{e['timeline_end']:6.2f}] {e['section']:5s} shot#{e['shot']:3d} "
              f"{e['effect']:8s} {e['grade']:6s} {e.get('text', '')}")


if __name__ == "__main__":
    sys.exit(main())
