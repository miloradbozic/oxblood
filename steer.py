#!/usr/bin/env python3
"""Steer — the owner control layer (REINVENTION.md Pillar 2).

Records every owner intervention in a LEDGER (ledger.json) so the compiler can
honour it and it survives every re-render. Two ways to steer:

  * pins / bans  — direct, precise edits to specific cuts or shots
  * prompt       — a bounded natural-language vocabulary that compiles to
                   Treatment amendments (spec F2: if a prompt exceeds the
                   vocabulary, we say what we *can* do rather than guess)

Ledger op types the compiler understands:
  pin   {pin: content|moment, at: <timeline s>, shot: N, effect?, grade?}
  ban   {shot: N} | {effect: E, section?: LABEL}
  amend {field: effect_budget|grade|texture_families|climax_bucket|source, ...}

Precedence (compiler enforces): pins > amendments > Treatment > rulebook.
"""
import argparse
import json
import os
import re
import sys

LEDGER = "ledger.json"

# effect names the vocabulary knows, plus loose synonyms -> canonical effects
EFFECT_WORDS = {
    "glitch": ["prism", "echo"], "prism": ["prism"], "echo": ["echo"],
    "thermal": ["thermal"], "neon": ["neon"], "mirror": ["mirror"],
    "kaleidoscope": ["mirror"], "wobble": ["wobble"], "smear": ["wobble"],
    "bloom": ["bloom"], "glow": ["bloom"], "flash": ["flash"],
    "ripple": ["ripple"], "liquid": ["liquid"], "water": ["ripple", "liquid"],
    "zoom": ["zoom_in"], "speed": ["fast", "slow"],
}
FAMILY_WORDS = {
    "glitch": "glitch", "prism": "glitch", "smear": "mono_smear",
    "wobble": "mono_smear", "noir": "mono_smear", "liquid": "liquid",
    "water": "liquid", "kaleidoscope": "kaleido", "mirror": "kaleido",
    "thermal": "false_col", "neon": "false_col", "bloom": "bloom",
    "glow": "bloom", "speed": "speed_ramp", "ramp": "speed_ramp",
    "zoom": "speed_ramp",
}
VERSE_WORDS = ("verse", "verses", "quiet", "calm", "low", "intro", "breakdown")
DROP_WORDS = ("drop", "drops", "chorus", "hook", "peak")


def load(path):
    if os.path.exists(path):
        return json.load(open(path))
    return {"version": 1, "entries": []}


def save(led, path):
    json.dump(led, open(path, "w"), indent=1)


def add(led, path, source, text, scope, op):
    entry = {"id": (led["entries"][-1]["id"] + 1 if led["entries"] else 1),
             "source": source, "text": text, "scope": scope, "op": op}
    led["entries"].append(entry)
    save(led, path)
    return entry


# --- prompt -> ops (bounded vocabulary) --------------------------------------

def parse_prompt(text):
    """Return (list-of-ops, explanation) or ([], help_text) if unrecognized."""
    t = text.lower()
    ops = []
    notes = []

    def has(words):
        return any(w in t for w in words)

    less = any(w in t for w in ("less", "fewer", "reduce", "no ", "without", "drop the", "kill the"))
    more = any(w in t for w in ("more", "heavier", "increase", "add"))

    # 1. named-effect ban / reduce
    for word, effs in EFFECT_WORDS.items():
        if re.search(rf"\b{word}\b", t):
            if any(w in t for w in ("no ", "without", "never", "kill", "remove", "drop the")):
                for e in effs:
                    ops.append({"type": "ban", "effect": e})
                notes.append(f"ban effect(s) {effs}")
            elif less:
                labels = ["low", "mid"] if has(VERSE_WORDS) else None
                ops.append({"type": "amend", "field": "effect_budget",
                            "labels": labels, "factor": 0.5})
                notes.append(f"halve effect budget"
                             + (f" in {labels}" if labels else " everywhere"))
            break

    # 2. generic effect density by section (no specific effect named)
    if not ops and (less or more) and ("effect" in t or "fx" in t or "glitch" in t):
        factor = 0.5 if less else 1.4
        labels = ["low", "mid"] if has(VERSE_WORDS) else (
            ["drop"] if has(DROP_WORDS) else None)
        ops.append({"type": "amend", "field": "effect_budget",
                    "labels": labels, "factor": factor})
        notes.append(f"scale effect budget x{factor}"
                     + (f" in {labels}" if labels else " everywhere"))

    # 3. grade shifts
    if "black and white" in t or "b&w" in t or "mono" in t or "monochrome" in t:
        labels = ["low", "mid"] if has(VERSE_WORDS) else None
        ops.append({"type": "amend", "field": "grade", "labels": labels, "grade": "mono"})
        notes.append("mono grade" + (f" in {labels}" if labels else " (all sections)"))
    elif "warmer" in t or "warm" in t:
        ops.append({"type": "amend", "field": "grade", "labels": None, "grade": "warm"})
        notes.append("warm grade")
    elif "cooler" in t or "colder" in t or "cold" in t:
        ops.append({"type": "amend", "field": "grade", "labels": None, "grade": "cool"})
        notes.append("cool grade")

    # 4. climax bucket
    if any(w in t for w in ("climax", "final", "ending", "last drop")):
        if any(w in t for w in ("face", "performance", "portrait", "person", "close-up", "close up")):
            ops.append({"type": "amend", "field": "climax_bucket", "value": "performance"})
            notes.append("climax -> performance shot")
        elif any(w in t for w in ("action", "movement", "motion")):
            ops.append({"type": "amend", "field": "climax_bucket", "value": "action"})
            notes.append("climax -> action shot")

    # 5. restyle: change texture families
    fams = []
    if "switch to" in t or "restyle" in t or "make it" in t or more:
        for word, fam in FAMILY_WORDS.items():
            if re.search(rf"\b{word}\b", t) and fam not in fams:
                fams.append(fam)
    if fams:
        ops.append({"type": "amend", "field": "texture_families", "value": fams[:2]})
        notes.append(f"texture families -> {fams[:2]}")

    if not ops:
        return [], HELP
    return ops, "; ".join(notes)


HELP = """I can't map that to a change yet. The bounded prompt vocabulary is:
  - "less/no glitch (in the verses)"      -> reduce or ban an effect
  - "more effects in the drops"           -> raise the effect budget there
  - "black & white verses" / "warmer"     -> shift the palette-arc grade
  - "climax should be a face/performance" -> pick a performance climax hero
  - "switch to smear and glitch"          -> change the texture families
For a specific cut, use a pin instead:
  steer.py pin --at <seconds> --shot <N> [--moment]   (moment = freeze exactly)
  steer.py ban --shot <N> | --effect <name>"""


# --- CLI ----------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Owner control layer (Pillar 2)")
    ap.add_argument("--ledger", default=LEDGER)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("pin", help="pin a specific cut")
    p.add_argument("--at", type=float, required=True, help="timeline seconds")
    p.add_argument("--shot", type=int, required=True)
    p.add_argument("--moment", action="store_true",
                   help="freeze shot+effect+grade (else content-pin: grade follows arc)")
    p.add_argument("--effect", default="cut")
    p.add_argument("--grade", default=None)
    p.add_argument("--edl", default="edl.json",
                   help="EDL to snapshot the exact cut from (makes a lock a true freeze)")
    p.add_argument("--scope", default="video")

    b = sub.add_parser("ban", help="never use a shot or effect")
    b.add_argument("--shot", type=int)
    b.add_argument("--effect")
    b.add_argument("--section", default=None)
    b.add_argument("--scope", default="video")

    pr = sub.add_parser("prompt", help="natural-language steer")
    pr.add_argument("text")
    pr.add_argument("--scope", default="video")
    pr.add_argument("--treatment", default="treatment.json",
                    help="base treatment for the P42 consent diff")
    pr.add_argument("--footage", default="footage_model.json")

    sub.add_parser("list", help="show the ledger")
    sub.add_parser("clear", help="wipe the ledger")

    args = ap.parse_args()
    led = load(args.ledger)

    if args.cmd == "clear":
        save({"version": 1, "entries": []}, args.ledger)
        print("[steer] ledger cleared")
        return

    if args.cmd == "list":
        if not led["entries"]:
            print("[steer] ledger empty")
        for e in led["entries"]:
            print(f"  #{e['id']} [{e['scope']}/{e['source']}] {e['op']}"
                  + (f"   \"{e['text']}\"" if e.get('text') else ""))
        return

    if args.cmd == "pin":
        op = {"type": "pin", "pin": "moment" if args.moment else "content",
              "at": args.at, "shot": args.shot, "effect": args.effect}
        if args.grade:
            op["grade"] = args.grade
        # snapshot the full resolved cut so a lock is a true freeze, not a re-derive
        if os.path.exists(args.edl):
            edl = json.load(open(args.edl))["edl"]
            near = min(edl, key=lambda e: abs(e["timeline_start"] - args.at))
            if abs(near["timeline_start"] - args.at) < 0.5:
                op["cut"] = {k: near[k] for k in
                             ("shot", "effect", "grade",
                              "start_in_source", "end_in_source")}
                op["shot"] = near["shot"]
        e = add(led, args.ledger, "manual", None, args.scope, op)
        print(f"[steer] +#{e['id']} {op['pin']} pin @{args.at}s -> shot #{op['shot']}"
              + (" (snapshotted)" if "cut" in op else ""))
        return

    if args.cmd == "ban":
        op = {"type": "ban"}
        if args.shot is not None:
            op["shot"] = args.shot
        if args.effect:
            op["effect"] = args.effect
        if args.section:
            op["section"] = args.section
        if "shot" not in op and "effect" not in op:
            print("[steer] ban needs --shot or --effect"); sys.exit(1)
        e = add(led, args.ledger, "manual", None, args.scope, op)
        print(f"[steer] +#{e['id']} ban: {op}")
        return

    if args.cmd == "prompt":
        ops, note = parse_prompt(args.text)
        if not ops:
            print(note); sys.exit(2)
        for op in ops:
            add(led, args.ledger, "prompt", args.text, args.scope, op)
        print(f"[steer] +{len(ops)} op(s) from \"{args.text}\": {note}")
        # P42: a global redirect must show its Treatment diff (consent). Show it
        # now, at prompt time, if the treatment + footage are available.
        if os.path.exists(args.treatment) and os.path.exists(args.footage):
            try:
                import json as _json
                import treatment_diff
                base = _json.load(open(args.treatment))
                foot = _json.load(open(args.footage))
                text, _ = treatment_diff.render_diff(base, led, foot)
                print(text)
            except Exception as ex:                    # diff is advisory, never fatal
                print(f"[steer] (diff preview unavailable: {ex})")
        return


if __name__ == "__main__":
    sys.exit(main())
