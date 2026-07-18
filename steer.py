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

    # 3a. colour intent — NEGATED B&W ("don't want black and white", "colored",
    #     "keep the color") must be checked BEFORE the B&W-request branch.
    bw_mentioned = ("black and white" in t or "b&w" in t or "mono" in t
                    or "monochrome" in t)
    wants_color = ("colored" in t or "colour" in t or "in color" in t
                   or "keep color" in t or "keep the color" in t
                   or (bw_mentioned and less))
    if wants_color:
        ops.append({"type": "amend", "field": "keep_color"})
        ops.append({"type": "ban", "effect": "wobble"})   # the B&W smear
        notes.append("keep colour: desaturating grades remapped (mono->warm, "
                     "bleach->cool), B&W smear banned")

    # 3b. people-only ("just him solo / her solo / both of them", "people only")
    if (("solo" in t and ("him" in t or "her" in t))
            or "people only" in t or "only people" in t
            or "both of them" in t):
        ops.append({"type": "amend", "field": "people_only"})
        notes.append("fills restricted to people shots (performance/action)")

    # 3c. grade shifts
    if wants_color:
        pass                                   # colour intent already handled
    elif "black and white" in t or "b&w" in t or "mono" in t or "monochrome" in t:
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


# --- Taste Profile (R5): the always-scope, cross-project standing preferences --
PROFILE = "profile.json"
PROMOTE_THRESHOLD = 3      # same fix N projects running -> propose making it standing


def op_shape(op):
    """Canonical, text-independent signature of an override — for tallying
    repeats across projects (R5 promotion). Pins are moment-specific → never."""
    t = op.get("type")
    if t == "amend":
        f = op.get("field")
        if f == "effect_budget":
            return f"amend:effect_budget:{op.get('labels')}:{op.get('factor')}"
        if f == "grade":
            return f"amend:grade:{op.get('labels')}:{op.get('grade')}"
        if f == "texture_families":
            return f"amend:texture_families:{op.get('value')}"
        if f == "climax_bucket":
            return f"amend:climax_bucket:{op.get('value')}"
        return f"amend:{f}"
    if t == "ban":
        return f"ban:effect={op.get('effect')}:shot={op.get('shot')}"
    return None


def describe_op(op):
    t = op.get("type")
    if t == "amend":
        f = op["field"]
        if f == "effect_budget":
            where = op.get("labels") or "everywhere"
            return f"scale effect budget x{op['factor']} in {where}"
        if f == "grade":
            return f"grade -> {op['grade']} in {op.get('labels') or 'all sections'}"
        if f == "texture_families":
            return f"texture families -> {op['value']}"
        if f == "climax_bucket":
            return f"climax -> {op['value']} shot"
        return f"amend {f}"
    if t == "ban":
        bits = []
        if op.get("effect"):
            bits.append(f"never effect '{op['effect']}'")
        if op.get("shot") is not None:
            bits.append(f"never shot #{op['shot']}")
        return "; ".join(bits)
    if t == "pin":
        return f"{op.get('pin','content')} pin @{op.get('at')}s -> shot #{op.get('shot')}"
    return str(op)


# --- CLI ----------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Owner control layer (Pillar 2)")
    ap.add_argument("--ledger", default=LEDGER)
    ap.add_argument("--profile", default=PROFILE,
                    help="standing-preferences store (always-scope, R5)")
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

    cu = sub.add_parser("cuts", help="word-sync cut points (owner beats the beat grid)")
    cu.add_argument("--times", required=True,
                    help="comma-separated timeline seconds, e.g. 47.48,48.17,48.31")
    cu.add_argument("--shots", default=None,
                    help="optional comma-separated shot index per sub-slot")
    cu.add_argument("--in-points", default=None,
                    help="optional comma-separated source in-point per sub-slot")
    cu.add_argument("--effects", default=None,
                    help="optional comma-separated effect per sub-slot")
    cu.add_argument("--note", default="word-sync cuts")
    cu.add_argument("--scope", default="video")

    pr = sub.add_parser("prompt", help="natural-language steer")
    pr.add_argument("text")
    pr.add_argument("--scope", default="video",
                    help="cut|section|video|always (always -> Taste Profile)")
    pr.add_argument("--treatment", default="treatment.json",
                    help="base treatment for the P42 consent diff")
    pr.add_argument("--footage", default="footage_model.json")

    sub.add_parser("list", help="show the ledger")
    sub.add_parser("clear", help="wipe the ledger")

    prof = sub.add_parser("profile", help="the standing Taste Profile (R5)")
    prof.add_argument("--review", action="store_true",
                      help="next-project-start batched view of standing prefs")
    prof.add_argument("--remove", type=int, default=None, help="drop entry by id")
    prof.add_argument("--clear", action="store_true")

    pm = sub.add_parser("promote", help="propose standing prefs from repeated fixes (R5)")
    pm.add_argument("--accept", action="store_true",
                    help="accept the proposals and add them to the profile")

    args = ap.parse_args()

    # scope routes the store: 'always' writes to the profile, else the ledger.
    def store_for(scope):
        return args.profile if scope == "always" else args.ledger

    if args.cmd == "clear":
        save({"version": 1, "entries": []}, args.ledger)
        print("[steer] ledger cleared")
        return

    if args.cmd == "list":
        led = load(args.ledger)
        if not led["entries"]:
            print("[steer] ledger empty")
        for e in led["entries"]:
            print(f"  #{e['id']} [{e['scope']}/{e['source']}] {describe_op(e['op'])}"
                  + (f"   \"{e['text']}\"" if e.get('text') else ""))
        return

    if args.cmd == "profile":
        prof_store = load(args.profile)
        if args.clear:
            save({"version": 1, "entries": [], "tally": {}}, args.profile)
            print("[steer] profile cleared"); return
        if args.remove is not None:
            prof_store["entries"] = [e for e in prof_store["entries"]
                                     if e["id"] != args.remove]
            save(prof_store, args.profile)
            print(f"[steer] removed profile entry #{args.remove}"); return
        entries = prof_store.get("entries", [])
        if args.review:
            if not entries:
                print("[steer] no standing preferences yet — a fresh directorial read.")
                return
            print(f"Before we begin — {len(entries)} standing preference(s) from "
                  "past projects (R5). Edit/remove any that don't fit this one:")
        else:
            if not entries:
                print("[steer] profile empty (no always-scope preferences)")
                return
            print("Taste Profile (always-scope standing preferences):")
        for e in entries:
            print(f"  #{e['id']} {describe_op(e['op'])}"
                  + (f"   \"{e['text']}\"" if e.get('text') else ""))
        return

    if args.cmd == "promote":
        return promote(args)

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
        path = store_for(args.scope)
        store = load(path)
        e = add(store, path, "manual", None, args.scope, op)
        print(f"[steer] +#{e['id']} {op['pin']} pin @{args.at}s -> shot #{op['shot']}"
              + (" (snapshotted)" if "cut" in op else ""))
        return

    if args.cmd == "cuts":
        times = sorted(float(x) for x in args.times.split(","))
        if len(times) < 2:
            print("[steer] cuts needs at least 2 times"); sys.exit(1)
        op = {"type": "cutpoints", "times": [round(t, 3) for t in times],
              "note": args.note}
        if args.shots:
            op["shots"] = [int(x) for x in args.shots.split(",")]
        if args.in_points:
            op["in_points"] = [float(x) for x in args.in_points.split(",")]
        if args.effects:
            op["effects"] = [x.strip() for x in args.effects.split(",")]
        path = store_for(args.scope)
        store = load(path)
        e = add(store, path, "manual", None, args.scope, op)
        durs = ", ".join(f"{times[i+1]-times[i]:.2f}s" for i in range(len(times)-1))
        print(f"[steer] +#{e['id']} word-sync: {len(times)-1} cuts "
              f"({durs}) — \"{args.note}\"")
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
        path = store_for(args.scope)
        store = load(path)
        e = add(store, path, "manual", None, args.scope, op)
        dst = "profile" if args.scope == "always" else "ledger"
        print(f"[steer] +#{e['id']} ban ({dst}): {describe_op(op)}")
        return

    if args.cmd == "prompt":
        ops, note = parse_prompt(args.text)
        if not ops:
            print(note); sys.exit(2)
        path = store_for(args.scope)
        store = load(path)
        for op in ops:
            add(store, path, "prompt", args.text, args.scope, op)
        dst = "profile (standing)" if args.scope == "always" else "ledger"
        print(f"[steer] +{len(ops)} op(s) -> {dst} from \"{args.text}\": {note}")
        # P42: a global redirect must show its Treatment diff (consent). Show the
        # combined effect of profile + ledger now, if treatment + footage exist.
        if os.path.exists(args.treatment) and os.path.exists(args.footage):
            try:
                import treatment_diff
                base = json.load(open(args.treatment))
                foot = json.load(open(args.footage))
                combined = {"entries": load(args.profile)["entries"]
                            + load(args.ledger)["entries"]}
                text, _ = treatment_diff.render_diff(base, combined, foot)
                print(text)
            except Exception as ex:                    # diff is advisory, never fatal
                print(f"[steer] (diff preview unavailable: {ex})")
        return


def promote(args):
    """R5: batched at next-project start, never mid-flow. Tally this project's
    video-scope overrides against past projects; when the same fix recurs
    PROMOTE_THRESHOLD times, propose making it a standing preference."""
    led = load(args.ledger)
    prof = load(args.profile)
    prof.setdefault("tally", {})
    prof.setdefault("entries", [])
    existing_shapes = {op_shape(e["op"]) for e in prof["entries"]}

    # count each distinct promotable override shape from this finished project
    seen = {}
    for e in led["entries"]:
        if e.get("scope") not in ("video", "section"):
            continue
        sh = op_shape(e["op"])
        if sh and sh not in existing_shapes and sh not in seen:
            seen[sh] = e["op"]
            prof["tally"][sh] = prof["tally"].get(sh, 0) + 1

    proposals = [(sh, op) for sh, op in seen.items()
                 if prof["tally"][sh] >= PROMOTE_THRESHOLD]
    save(prof, args.profile)     # persist the updated tallies either way

    if not seen:
        print("[promote] nothing new to consider.")
        return
    if not proposals:
        print("[promote] noted this project's fixes; none has recurred "
              f"{PROMOTE_THRESHOLD}x yet. Current tallies:")
        for sh in seen:
            print(f"   {prof['tally'][sh]}x  {describe_op(seen[sh])}")
        return

    print(f"Before we begin — {len(proposals)} fix(es) you've made "
          f"{PROMOTE_THRESHOLD}+ projects running. Make them standing (always)?")
    for sh, op in proposals:
        print(f"   • {describe_op(op)}")
    if not args.accept:
        print("   run `steer.py promote --accept` to add them to the profile.")
        return
    for sh, op in proposals:
        add(prof, args.profile, "promotion", None, "always", op)
    print(f"[promote] added {len(proposals)} standing preference(s) to the profile.")


if __name__ == "__main__":
    sys.exit(main())
