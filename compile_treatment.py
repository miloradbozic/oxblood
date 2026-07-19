#!/usr/bin/env python3
"""Treatment compiler — REINVENTION.md core-loop step 4.

Deterministically compiles a TREATMENT (treatment.json) into edl.json — the cut
list render.py already understands. The plan decides; this turns it into cuts:

  1. Build the beat-locked slot grid from each section's cut density (P8).
  2. Reserve the structural moments the Treatment named — pre-drop holds (P10),
     the confident hold (P31), hero detonations on their motion peak (P9/P11),
     bookend open/close (P27), motif recurrences (P25/P28).
  3. Fill the rest: pick shots by the section's bucket ratio (P4) and energy,
     grade every cut with the section's arc colour (P20/P21), and spend effects
     only from the chosen texture families, within the section budget (P22/P29).
  4. Write a provenance `why` on every cut (R1) so nothing is unexplained.

Every cut boundary lands on a beat; the timeline is contiguous, so render.py's
frame-grid snapping keeps it exact. Deterministic given --seed.
"""
import argparse
import json
import os
import random
import sys

import numpy as np

import effects
from treatment import FAMILIES

RECENT_N = 8            # don't reuse a shot within this many picks
SIGMA = 0.30           # softness of motion<->energy matching
MIN_BRIGHT = 0.04


def flatten_families(treatment):
    vocab = []
    for f in treatment["texture_families"]:
        vocab += treatment["family_vocabulary"][f]
    return vocab


def amend_treatment(T, op, shots_by_index):
    """Apply one prompt-amendment op to treatment dict T IN PLACE. Returns a
    shot index to reserve (or None). Shared by the compiler and the P42 diff
    preview so a re-render and its consent diff are computed the same way."""
    f = op["field"]
    if f == "effect_budget":
        for s in T["sections"]:
            if op["labels"] is None or s["label"] in op["labels"]:
                s["effect_budget"] = round(s["effect_budget"] * op["factor"], 3)
    elif f == "grade":
        for s in T["sections"]:
            if op["labels"] is None or s["label"] in op["labels"]:
                s["grade"] = op["grade"]
    elif f == "texture_families":
        T["texture_families"] = op["value"]
        T["family_vocabulary"] = {x: FAMILIES[x] for x in op["value"]}
    elif f == "climax_bucket":
        heroes = [s for s in shots_by_index.values() if s.get("is_hero")]
        pool = [h for h in heroes if h["bucket"] == op["value"]] or heroes
        if pool:
            best = max(pool, key=lambda h: h["hero_index"])
            for d in T["heroes"]["detonations"]:
                if (d.get("role") == "climax"
                        or d["shot"] == T["heroes"]["climax_hero"]):
                    d.update(shot=best["index"], bucket=best["bucket"],
                             hero_index=best["hero_index"])
            T["heroes"]["climax_hero"] = best["index"]
            return best["index"]
    elif f == "keep_color":
        # "I want it colored": remap desaturating grades to colour-preserving
        # ones, keeping the arc's cold->warm direction (P20) intact.
        remap = {"mono": "warm", "bleach": "cool", "bw": "warm"}
        for s in T["sections"]:
            s["grade"] = remap.get(s["grade"], s["grade"])
        for a in T["palette"]["arc"]:
            a["grade"] = remap.get(a["grade"], a["grade"])
        # drop the B&W smear family if present (wobble_color stays available)
        if "mono_smear" in T["texture_families"]:
            fams = [x for x in T["texture_families"] if x != "mono_smear"]
            if "bloom" not in fams:
                fams.append("bloom")
            T["texture_families"] = fams
            T["family_vocabulary"] = {x: FAMILIES[x] for x in fams}
    elif f == "people_only":
        # "just him solo, her solo, both of them": fills draw only from
        # people buckets; texture/place drop out of the interleave (P4).
        for s in T["sections"]:
            s["bucket_pct"] = {"performance": 70, "action": 30,
                               "texture": 0, "place": 0}
    return None


def wchoice(rng, options):
    total = sum(w for _, w in options)
    if total <= 0:
        return options[0][0]
    r = rng.random() * total
    acc = 0.0
    for it, w in options:
        acc += w
        if r <= acc:
            return it
    return options[-1][0]


def pick_inpoint(shot, need_len, rng, land_peak=False):
    lo = shot["start"]
    hi = max(lo, shot["end"] - need_len)
    if land_peak and shot.get("motion_peaks"):
        pk = shot["motion_peaks"][0]["t"]        # strongest peak (absolute t)
        return min(max(pk - 0.4, lo), hi)        # peak lands ~0.4s after the cut
    return lo + rng.random() * (hi - lo)


class Compiler:
    def __init__(self, treatment, audio, footage, seed=0, ledger=None, profile=None):
        self.T = treatment
        self.rng = random.Random(seed)
        self.beats = audio["beat_times"]
        self.energy = audio["beat_energy"]
        self.n = len(self.beats)
        self.duration = audio["duration"]
        self.beat_period = audio.get("beat_period", 0.5)
        self.sections = audio["sections"]
        self.tsec = treatment["sections"]        # per-section intent (aligned)
        self.shots = {s["index"]: s for s in footage["shots"]}
        self.usable = [s for s in footage["shots"]
                       if not s["junk"] and s["brightness"] >= MIN_BRIGHT
                       and s.get("dupe_best", True)]
        self.vocab = flatten_families(treatment)
        self.recent = []
        # shots the Treatment reserves — kept out of the fill pool
        self.reserved_shots = set()
        for d in treatment["heroes"]["detonations"]:
            self.reserved_shots.add(d["shot"])
        if treatment["bookend"]:
            self.reserved_shots.update([treatment["bookend"]["open_shot"],
                                        treatment["bookend"]["close_shot"]])
        if treatment["motif"]:
            self.reserved_shots.update(treatment["motif"]["shots"])

        # --- Pillar 2: precedence pins > prompts(video) > Treatment > profile.
        #     Apply the standing profile FIRST as the weak base, then this
        #     project's ledger on top, so a video-scope prompt overrides a
        #     standing preference on the same field. ---
        self.banned_shots, self.banned_effects, self.pins = set(), set(), []
        self.cut_regions = []
        self.video_end = max(s["end"] for s in footage["shots"])
        self.matched_pins = set()
        self._apply_ledger(profile or {"entries": []})
        self._apply_ledger(ledger or {"entries": []})

    def _apply_ledger(self, ledger):
        for e in ledger.get("entries", []):
            op = e["op"]
            if op["type"] == "pin":
                self.pins.append(op)   # a pin fixes a MOMENT, not the shot everywhere
            elif op["type"] == "cutpoints":
                self.cut_regions.append(op)
            elif op["type"] == "ban":
                if "shot" in op:
                    self.banned_shots.add(op["shot"])
                if "effect" in op:
                    self.banned_effects.add(op["effect"])
            elif op["type"] == "amend":
                self._amend(op)

    def _amend(self, op):
        reserved = amend_treatment(self.T, op, self.shots)
        self.tsec = self.T["sections"]          # mutated in place
        self.vocab = flatten_families(self.T)   # families may have changed
        if reserved is not None:
            self.reserved_shots.add(reserved)

    # ---- slot grid -----------------------------------------------------------

    def build_slots(self):
        """List of slots (beat-index ranges) tagged with their section + kind.
        kind is one of: fill, detonation, predrop_hold, confident_hold."""
        # which sections are drops -> the section BEFORE each gets a pre-drop hold
        # a `peak` is a synthesized pseudo-drop (R3): P10/P11 re-anchor onto it.
        drop_secs = {i for i, s in enumerate(self.sections)
                     if s["label"] in ("drop", "peak")}
        predrop_secs = {i - 1 for i in drop_secs if i - 1 >= 0}
        conf = self.T["holds"]["confident"]
        conf_secs = set(conf.get("sections", [conf["section"]])) if conf else set()
        # dedup: the inviolable pre-drop hold (P10) owns a section that also
        # wants the confident hold (P31) — don't stack two holds in one section.
        conf_secs -= predrop_secs
        deton_sec = {d["section"]: d["shot"]
                     for d in self.T["heroes"]["detonations"]}

        slots = []
        # intro pad
        if self.beats[0] > 0.15:
            slots.append(dict(t0=0.0, t1=self.beats[0], si=-1, label="intro",
                              energy=self.energy[0] * 0.5, kind="fill"))

        for si, sec in enumerate(self.sections):
            a, b = sec["beat_start"], min(sec["beat_end"], self.n - 1)
            if b <= a:
                continue
            lab = sec["label"]
            cut_beats = self.tsec[si]["cut_beats"]

            # section-internal cut points (beat indices), honouring reservations
            points = [a]
            i = a

            # confident hold (P31): one ~8s slot at the section start
            if si in conf_secs:
                hold_beats = max(2, int(round(8.0 / self.beat_period)))
                j = min(a + hold_beats, b)
                points.append(j)
                i = j

            # pre-drop hold (P10): reserve the final 8 beats of the section
            hold_start = None
            if si in predrop_secs:
                hold_start = max(i, b - 8)

            while i < b:
                if hold_start is not None and i >= hold_start:
                    points.append(b)          # one unbroken hold to the drop
                    i = b
                    break
                if cut_beats == "accel":       # build: 8 -> 2 beats
                    prog = (i - a) / max(1, b - a)
                    step = max(2, int(round(np.interp(prog, [0, 1], [8, 2]))))
                else:
                    step = int(cut_beats)
                j = min(i + step, b)
                if hold_start is not None and j > hold_start:
                    j = hold_start
                points.append(j)
                i = j
            points = sorted(set(points))

            for k in range(len(points) - 1):
                p0, p1 = points[k], points[k + 1]
                kind = "fill"
                if k == 0 and si in deton_sec:
                    kind = "detonation"
                elif hold_start is not None and p0 >= hold_start:
                    kind = "predrop_hold"
                elif si in conf_secs and k == 0:
                    kind = "confident_hold"
                seg_e = float(np.mean(self.energy[p0:p1])) if p1 > p0 else sec["energy"]
                slots.append(dict(t0=self.beats[p0], t1=self.beats[p1], si=si,
                                  label=lab, energy=seg_e, kind=kind,
                                  first=(k == 0)))

        # outro pad
        if self.duration - self.beats[-1] > 0.15:
            slots.append(dict(t0=self.beats[-1], t1=self.duration, si=len(self.sections) - 1,
                              label="outro", energy=self.energy[-1] * 0.5, kind="fill"))

        # --- Pillar 2: owner word-sync cutpoints REPLACE the beat grid -------
        # Inside the region the owner's times are the only cut boundaries:
        # partially-overlapping fill slots are truncated at the region edges,
        # interior beat boundaries are removed, and exactly len(times)-1
        # `word_sync` slots are inserted (one shot per syllable).
        CONSUMABLE = ("fill", "word_sync", "detonation")   # owner's grid may
        # replace these; the inviolable holds (P10/P31) stay protected.
        for region in self.cut_regions:
            times = sorted(region["times"])
            r0, r1 = times[0], times[-1]
            donor = next((s for s in slots
                          if s["kind"] in CONSUMABLE and s["t0"] <= r0 < s["t1"]),
                         slots[0])
            rebuilt = []
            for sl in slots:
                if sl["kind"] not in CONSUMABLE or sl["t1"] <= r0 + 0.02 \
                   or sl["t0"] >= r1 - 0.02:
                    rebuilt.append(sl)               # untouched
                    continue
                if sl["t0"] < r0 - 0.04:             # left edge fragment
                    rebuilt.append(dict(sl, t1=r0))
                if sl["t1"] > r1 + 0.04:             # right edge fragment
                    rebuilt.append(dict(sl, t0=r1))
                # interior of the region is dropped — owner's grid replaces it
            insert_at = next((i for i, s in enumerate(rebuilt)
                              if s["t0"] >= r1 - 0.04), len(rebuilt))
            words = [dict(donor, t0=a, t1=b, kind="word_sync",
                          note=region.get("note", "word-sync"))
                     for a, b in zip(times[:-1], times[1:])]
            for j, w in enumerate(words):   # owner-named shots/in-points/effects
                shots_ov = region.get("shots")
                ins_ov = region.get("in_points")
                fx_ov = region.get("effects")
                if shots_ov and j < len(shots_ov):
                    w["shot_override"] = shots_ov[j]
                if ins_ov and j < len(ins_ov):
                    w["in_override"] = ins_ov[j]
                if fx_ov and j < len(fx_ov):
                    w["effect_override"] = fx_ov[j]
            rebuilt[insert_at:insert_at] = words
            slots = sorted(rebuilt, key=lambda s: s["t0"])
        return slots

    # ---- shot selection ------------------------------------------------------

    def pick_fill_shot(self, energy, need_len, want_bucket):
        pool = [s for s in self.usable
                if s["duration"] >= need_len
                and s["index"] not in self.recent
                and s["index"] not in self.reserved_shots
                and s["index"] not in self.banned_shots]
        if not pool:
            pool = [s for s in self.usable if s["duration"] >= need_len
                    and s["index"] not in self.reserved_shots
                    and s["index"] not in self.banned_shots]
        if not pool:
            return None
        in_bucket = [s for s in pool if s["bucket"] == want_bucket]
        cand = in_bucket if in_bucket else pool
        weights = []
        for s in cand:
            diff = s["motion_norm"] - energy
            w = np.exp(-(diff * diff) / (2 * SIGMA * SIGMA))
            w *= 0.5 + s["composition"]           # prefer stronger compositions
            weights.append(max(w, 1e-4))
        return cand[self._weighted_index(weights)]

    def _weighted_index(self, weights):
        total = sum(weights)
        r = self.rng.random() * total
        acc = 0.0
        for i, w in enumerate(weights):
            acc += w
            if r <= acc:
                return i
        return len(weights) - 1

    def sample_bucket(self, si):
        b = self.tsec[si]["bucket_pct"] if 0 <= si < len(self.tsec) else \
            {"performance": 40, "action": 25, "texture": 25, "place": 10}
        return wchoice(self.rng, [(k, v) for k, v in b.items()])

    # ---- compile -------------------------------------------------------------

    def run(self):
        slots = self.build_slots()
        motif_shots = list(self.T["motif"]["shots"]) if self.T["motif"] else []
        # choose up to 3 fill slots for motif recurrences: early / mid / pre-drop
        fill_idx = [i for i, s in enumerate(slots) if s["kind"] == "fill"]
        motif_slot_ids = []
        if motif_shots and fill_idx:
            picks = [fill_idx[len(fill_idx) // 6],
                     fill_idx[len(fill_idx) // 2],
                     fill_idx[max(0, len(fill_idx) - 3)]]
            motif_slot_ids = sorted(set(picks))
        bookend = self.T["bookend"]

        edl = []
        for k, sl in enumerate(slots):
            si = sl["si"]
            D = sl["t1"] - sl["t0"]
            grade = self.tsec[si]["grade"] if 0 <= si < len(self.tsec) else "none"
            effect, why, land_peak = "cut", "", False

            # ---- decide shot + effect by slot kind (priority order) ----
            if sl["kind"] == "detonation":
                shot = self.shots[[d for d in self.T["heroes"]["detonations"]
                                   if d["section"] == si][0]["shot"]]
                role = "climax" if shot["index"] == self.T["heroes"]["climax_hero"] else "detonation"
                why = f"hero {role} (P11); heroes play clean (P33)"
                land_peak = True
            elif sl["kind"] == "predrop_hold":
                shot = self._calm_shot(D)
                effect = "slow"
                why = "pre-drop hold (P10) — calm, unbroken, into the drop"
            elif sl["kind"] == "confident_hold":
                shot = self._named_shot(self.T["holds"]["confident"]["candidate_shots"], D)
                why = "confident hold >=8s (P31)"
            elif sl["kind"] == "word_sync":
                if sl.get("effect_override"):
                    effect = sl["effect_override"]
                if sl.get("shot_override") is not None:
                    shot = self.shots[sl["shot_override"]]
                    why = (f"held scene (you) — \"{sl.get('note', '')}\"; "
                           "your cut grid, your shot"
                           + (f", {effect}" if effect != "cut" else ""))
                else:
                    bucket = self.sample_bucket(si)
                    shot = self.pick_fill_shot(sl["energy"], D, bucket)
                    if shot is None:
                        shot = self._calm_shot(D)
                    why = (f"word-sync cut (you) — \"{sl.get('note', '')}\"; "
                           "on the vocal, clean cut")
            elif k == 0 and bookend:
                shot = self.shots[bookend["open_shot"]]
                why = "bookend open (P27)"
            elif k == len(slots) - 1 and bookend:
                shot = self.shots[bookend["close_shot"]]
                why = "bookend close (P27) — rhymes the open"
            elif k in motif_slot_ids:
                rank = motif_slot_ids.index(k)
                shot = self.shots[motif_shots[min(rank, len(motif_shots) - 1)]]
                esc = ["establish (clean, wide)", "tighter framing", "longer hold + grade"][rank]
                why = f"motif recurrence {rank + 1} (P25/P28) — {esc}"
            else:
                # ---- fill ----
                bucket = self.sample_bucket(si)
                budget = self.tsec[si]["effect_budget"] if 0 <= si < len(self.tsec) else 0.15
                vocab = [e for e in self.vocab if e not in self.banned_effects]
                if self.rng.random() < budget and vocab:
                    effect = self.rng.choice(vocab)
                need = D * effects.source_factor(effect)
                shot = self.pick_fill_shot(sl["energy"], need, bucket)
                if shot is None:
                    effect = "cut"
                    shot = self.pick_fill_shot(sl["energy"], D, bucket)
                if shot is None:
                    shot = max(self.usable, key=lambda s: s["duration"])
                fam = next((f for f in self.T["texture_families"]
                            if effect in self.T["family_vocabulary"][f]), None)
                why = (f"fill · {bucket} shot, motion~E · grade '{grade}' from arc (P20/P21)"
                       + (f" · {effect} from {fam} family (P22)" if effect != "cut" else ""))

            # ---- resolve the cut normally FIRST — keeps the RNG stream identical
            #      whether or not a pin overrides this slot, so a pin never
            #      perturbs any other cut ----
            need = D * effects.source_factor(effect)
            if sl.get("in_override") is not None:
                # owner-fixed in-point: trust it. The span may legally cross
                # scene-detection shot boundaries (a continuous take that the
                # detector over-split) — clamp to the SOURCE VIDEO, not the shot.
                in_pt = min(max(sl["in_override"], 0.0), self.video_end - need)
                _ = pick_inpoint(shot, min(need, shot["duration"]), self.rng,
                                 land_peak=land_peak)   # keep RNG stream aligned
            else:
                if shot["duration"] < need:
                    effect, need = "cut", D
                need = min(need, shot["duration"])
                in_pt = pick_inpoint(shot, need, self.rng, land_peak=land_peak)

            # ---- Pillar 2: a pin overrides the resolved cut (precedence) ----
            # Match the slot that CONTAINS the pinned moment (robust when cut
            # density shifts) rather than requiring an exact boundary — a pin at
            # 130s pins whatever cut is playing at 130s. Never silently dropped.
            for pi, pin in enumerate(self.pins):
                if sl["t0"] - 0.02 <= pin["at"] < sl["t1"]:
                    self.matched_pins.add(pi)
                    snap = pin.get("cut", {})
                    shot = self.shots[pin["shot"]]
                    if snap:                       # frozen verbatim from a snapshot
                        effect = snap["effect"]
                        in_pt = snap["start_in_source"]
                        need = snap["end_in_source"] - snap["start_in_source"]
                        if pin["pin"] == "moment":
                            grade = snap["grade"]
                    else:
                        effect = pin.get("effect", "cut")
                        if pin["pin"] == "moment":
                            grade = pin.get("grade", grade)
                    why = ("MOMENT-LOCK (you) — frozen verbatim; survives every re-render"
                           if pin["pin"] == "moment"
                           else "content pin (you) — shot+effect held, grade follows the arc")
                    break

            speed = {"fast": 2.0, "slow": 0.5}.get(effect, 1.0)

            edl.append({
                "index": k, "shot": shot["index"],
                "timeline_start": round(sl["t0"], 3), "timeline_end": round(sl["t1"], 3),
                "duration": round(D, 3),
                "start_in_source": round(in_pt, 3),
                "end_in_source": round(in_pt + need, 3),
                "effect": effect, "grade": grade, "speed": speed,
                "section": sl["label"], "kind": sl["kind"],
                "why": why,
            })
            self.recent.append(shot["index"])
            if len(self.recent) > RECENT_N:
                self.recent.pop(0)

        for pi, pin in enumerate(self.pins):
            if pi not in self.matched_pins:
                print(f"[compile] WARNING: pin @ {pin['at']}s (shot #{pin['shot']}) "
                      f"fell outside the timeline — not applied.", file=sys.stderr)
        return edl

    def _not_banned(self, pool):
        """Bans beat the Treatment (precedence law) — reserved slots included."""
        return [s for s in pool if s["index"] not in self.banned_shots]

    def _calm_shot(self, need_len):
        """Calmest suitable non-banned shot. When a ban empties the pool we
        RELAX the quality bar (stability, then length) rather than violate the
        ban — a ban is the owner's word; hold quality is only the grammar's."""
        cand = self._not_banned(
            [s for s in self.usable if s["duration"] >= need_len * 0.5
             and s["stability"] >= 0.55 and s["index"] not in self.reserved_shots])
        cand.sort(key=lambda s: s["motion_norm"])      # calmest first
        if cand:
            return cand[0]
        relaxed = self._not_banned(
            sorted(self.usable, key=lambda s: -s["duration"]))
        if relaxed:
            return relaxed[0]
        return max(self.usable, key=lambda s: s["duration"])  # nothing else left

    def _named_shot(self, ids, need_len):
        for i in ids:
            s = self.shots.get(i)
            if s and s["duration"] >= need_len * 0.5 \
               and i not in self.banned_shots:
                return s
        # every named candidate banned/short -> longest calm non-banned shot
        return self._calm_shot(need_len)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--treatment", default="treatment.json")
    ap.add_argument("--audio", default="audio_analysis.json")
    ap.add_argument("--footage", default="footage_model.json")
    ap.add_argument("--out", default="edl.json")
    ap.add_argument("--ledger", default=None, help="this project's overrides (Pillar 2)")
    ap.add_argument("--profile", default=None,
                    help="standing preferences (always-scope Taste Profile, R5)")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    T = json.load(open(args.treatment))
    audio = json.load(open(args.audio))
    footage = json.load(open(args.footage))
    ledger = (json.load(open(args.ledger))
              if args.ledger and os.path.exists(args.ledger) else None)
    profile = (json.load(open(args.profile))
               if args.profile and os.path.exists(args.profile) else None)

    comp = Compiler(T, audio, footage, seed=args.seed, ledger=ledger,
                    profile=profile)
    edl = comp.run()
    if profile and profile.get("entries"):
        print(f"[compile] profile: {len(profile['entries'])} standing "
              "preference(s) applied as the base layer (R5)")
    if ledger:
        n_amend = sum(1 for e in ledger["entries"] if e["op"]["type"] == "amend")
        print(f"[compile] ledger: {len(comp.pins)} pin(s), "
              f"{len(comp.banned_shots)} banned shot(s), "
              f"{len(comp.banned_effects)} banned effect(s), {n_amend} amendment(s)")

    fx = {}
    for e in edl:
        fx[e["effect"]] = fx.get(e["effect"], 0) + 1
    out = {"song": T["song"], "video": T["video"], "fps": footage["fps"],
           "tempo": T["tempo"], "duration": T["duration"], "seed": args.seed,
           "mode": "treatment", "n_cuts": len(edl), "effect_counts": fx,
           "edl": edl}
    json.dump(out, open(args.out, "w"), indent=1)
    print(f"[compile] wrote {args.out}: {len(edl)} cuts, effects {fx}")

    # self-inspection: reserved slots + coverage + beat alignment
    kinds = {}
    for e in edl:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    print(f"[compile] slot kinds: {kinds}")
    gaps = [round(edl[i + 1]["timeline_start"] - edl[i]["timeline_end"], 4)
            for i in range(len(edl) - 1)]
    print(f"[compile] covers 0->{edl[-1]['timeline_end']:.2f}/{T['duration']:.2f}s "
          f"max_gap={max(abs(g) for g in gaps) if gaps else 0}")
    print("[compile] reserved cuts:")
    for e in edl:
        if e["kind"] != "fill":
            print(f"   {e['timeline_start']:6.2f}s shot#{e['shot']:3d} "
                  f"{e['effect']:6s} {e['kind']:14s} — {e['why']}")


if __name__ == "__main__":
    sys.exit(main())
