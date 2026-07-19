#!/usr/bin/env python3
"""Reference resolution — REINVENTION.md F1 ("fuzzy reference is a conversation,
never a coin flip").

An owner says "hold the runway shot", not "hold shot #112". This resolves a
natural-language shot reference against the footage model. If one shot clearly
wins, it resolves silently. If several are plausible, it writes a **contact
sheet** (a few frames per candidate) and asks "this one?" — the owner picks with
`--pick N`, and the resolution is remembered in the ledger so the same phrase
resolves silently next time.

Usage:
  resolve.py "the runway shot"                 # -> single match, or contact sheet
  resolve.py "the runway shot" --pick 112      # record the choice (+ optional pin)
  resolve.py "the opening doorway" --pick 10 --pin --moment --at 0.0
"""
import argparse
import json
import os
import sys

import numpy as np

from steer import add, load, save

# reference words -> the shot bucket(s) they imply (primary, secondary)
BUCKET_WORDS = {
    "runway": ("action", "performance"), "walk": ("action", "performance"),
    "walking": ("action", "performance"), "catwalk": ("action", "performance"),
    "model": ("performance", "action"), "runner": ("action", None),
    "face": ("performance", None), "portrait": ("performance", None),
    "close-up": ("performance", "texture"), "closeup": ("performance", "texture"),
    "person": ("performance", None), "posing": ("performance", None),
    "landscape": ("place", None), "vista": ("place", None),
    "mountain": ("place", None), "building": ("place", None),
    "architecture": ("place", None), "doorway": ("place", None),
    "room": ("place", None), "set": ("place", None), "exterior": ("place", None),
    "interior": ("place", None), "street": ("place", None), "sky": ("place", None),
    "wide": ("place", None), "establishing": ("place", None),
    "texture": ("texture", None), "detail": ("texture", None),
    "fabric": ("texture", None), "material": ("texture", None),
    "surface": ("texture", None), "pattern": ("texture", None),
    "hands": ("texture", "performance"),
}
FACE_WORDS = ("face", "portrait", "close-up", "closeup", "him", "her", "eyes", "looking")
HIGH_MOTION = ("fast", "quick", "kinetic", "energetic", "moving", "movement", "action", "runway", "walk")
LOW_MOTION = ("still", "static", "frozen", "calm", "quiet", "slow", "steady")
BRIGHT = ("bright", "light", "white", "snow", "sunny")
DARK = ("dark", "shadow", "black", "night", "dim")
EARLY = ("start", "opening", "intro", "first", "beginning", "open")
LATE = ("end", "ending", "closing", "last", "final", "close")
MID = ("middle", "mid", "center")
HERO_WORDS = ("hero", "best", "striking", "strongest", "the good one")


def parse_query(text):
    t = text.lower()
    words = set(t.replace("-", " ").split()) | set(t.split())
    q = {"bucket": None, "bucket2": None, "face": False, "motion": None,
         "bright": None, "time": None, "hero": False}
    for w, (b1, b2) in BUCKET_WORDS.items():
        if w in t:
            q["bucket"], q["bucket2"] = b1, b2
            break
    if any(w in t for w in FACE_WORDS):
        q["face"] = True
    if any(w in words for w in HIGH_MOTION):
        q["motion"] = "high"
    elif any(w in words for w in LOW_MOTION):
        q["motion"] = "low"
    if any(w in words for w in BRIGHT):
        q["bright"] = "high"
    elif any(w in words for w in DARK):
        q["bright"] = "low"
    if any(w in words for w in EARLY):
        q["time"] = "early"
    elif any(w in words for w in LATE):
        q["time"] = "late"
    elif any(w in words for w in MID):
        q["time"] = "mid"
    if any(w in t for w in HERO_WORDS):
        q["hero"] = True
    return q


def score_shot(s, q, total):
    if s.get("junk"):
        return -1.0
    sc = 0.0
    if q["bucket"]:
        if s["bucket"] == q["bucket"]:
            sc += 2.0
        elif s["bucket"] == q["bucket2"]:
            sc += 0.8
    if q["face"]:
        sc += min(s.get("face_scale", 0.0) / 0.30, 1.0) * 1.6
    if q["motion"] == "high":
        sc += s.get("motion_norm", 0.0) * 1.4
    elif q["motion"] == "low":
        sc += (1.0 - s.get("motion_norm", 0.0)) * 1.4
    if q["bright"] == "high":
        sc += s.get("brightness", 0.0) * 1.2
    elif q["bright"] == "low":
        sc += (1.0 - s.get("brightness", 0.0)) * 1.2
    frac = s["start"] / total if total else 0.0
    if q["time"] == "early":
        sc += max(0.0, 1.0 - frac * 2.0)
    elif q["time"] == "late":
        sc += max(0.0, (frac - 0.5) * 2.0)
    elif q["time"] == "mid":
        sc += max(0.0, 1.0 - abs(frac - 0.5) * 3.0)
    if q["hero"]:
        sc += 1.6 if s.get("is_hero") else 0.0
    # gentle composition tiebreak so ties resolve to the stronger frame
    sc += s.get("composition", 0.0) * 0.25
    return sc


def rank(footage, text, topk=4):
    total = footage["shots"][-1]["end"] if footage["shots"] else 1.0
    q = parse_query(text)
    scored = [(score_shot(s, q, total), s) for s in footage["shots"]]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: -x[0])
    if not scored:
        return q, [], False
    top = scored[0][0]
    band = [x for x in scored if x[0] >= 0.8 * top][:topk]
    # unambiguous if the winner clears the runner-up by a clear margin
    unambiguous = len(band) == 1 or (len(scored) > 1 and top - scored[1][0] >= 1.2)
    return q, band, unambiguous


def fmt_t(t):
    m, s = divmod(int(t), 60)
    return f"{m}:{s:02d}"


def contact_sheet(video, shots, out_png, tw=240, th=135):
    """Tile 3 frames per candidate shot into a labelled PNG (F1 'this one?')."""
    import cv2
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    rows = []
    for s in shots:
        a, b = s["start"], s["end"]
        thumbs = []
        for frac in (0.25, 0.5, 0.75):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int((a + (b - a) * frac) * fps))
            ok, fr = cap.read()
            if not ok:
                fr = np.zeros((th, tw, 3), np.uint8)
            thumbs.append(cv2.resize(fr, (tw, th)))
        row = np.hstack(thumbs)
        label = f"#{s['index']}  {fmt_t(s['start'])}  {s['bucket']}" + \
                ("  HERO" if s.get("is_hero") else "")
        cv2.rectangle(row, (0, 0), (row.shape[1], 22), (0, 0, 0), -1)
        cv2.putText(row, label, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (255, 255, 255), 1, cv2.LINE_AA)
        rows.append(row)
    cap.release()
    sheet = np.vstack(rows) if rows else np.zeros((th, tw * 3, 3), np.uint8)
    cv2.imwrite(out_png, sheet)
    return out_png


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("phrase")
    ap.add_argument("--footage", default="footage_model.json")
    ap.add_argument("--video", default=None, help="source video (default: model's)")
    ap.add_argument("--ledger", default="ledger.json")
    ap.add_argument("--out", default="contact_sheet.png")
    ap.add_argument("--pick", type=int, default=None, help="record this shot as the answer")
    ap.add_argument("--topk", type=int, default=4)
    # optional: chain the resolved shot straight into a pin (S1)
    ap.add_argument("--pin", action="store_true")
    ap.add_argument("--moment", action="store_true")
    ap.add_argument("--at", type=float, default=None)
    args = ap.parse_args()

    footage = json.load(open(args.footage))
    led = load(args.ledger)
    led.setdefault("resolutions", {})
    key = args.phrase.strip().lower()

    # already resolved? -> silent
    if args.pick is None and key in led["resolutions"]:
        shot = led["resolutions"][key]
        print(f'[resolve] "{args.phrase}" -> shot #{shot} (remembered)')
        return 0

    # record a pick (the owner answered the contact sheet)
    if args.pick is not None:
        led["resolutions"][key] = args.pick
        save(led, args.ledger)
        print(f'[resolve] recorded "{args.phrase}" -> shot #{args.pick}; '
              "it will resolve silently next time.")
        if args.pin:
            shot = next(s for s in footage["shots"] if s["index"] == args.pick)
            at = args.at if args.at is not None else shot["start"]
            op = {"type": "pin", "pin": "moment" if args.moment else "content",
                  "at": at, "shot": args.pick, "effect": "cut"}
            e = add(led, args.ledger, "manual", args.phrase, "video", op)
            print(f"[resolve] + pin #{e['id']} ({op['pin']}) @ {at}s -> shot #{args.pick}")
        return 0

    # resolve now
    q, band, unambiguous = rank(footage, args.phrase, topk=args.topk)
    if not band:
        print(f'[resolve] "{args.phrase}" matched nothing. Query read as: {q}')
        return 2
    if unambiguous:
        s = band[0]
        led["resolutions"][key] = s["index"]
        save(led, args.ledger)
        print(f'[resolve] "{args.phrase}" -> shot #{s["index"]} '
              f'({s["bucket"]}, {fmt_t(s["start"])}) — clear match, recorded.')
        return 0

    # ambiguous -> contact sheet + "this one?"
    video = args.video or footage.get("video", "mansfallwinter.mp4")
    png = contact_sheet(video, [s for _, s in band], args.out)
    print(f'[resolve] "{args.phrase}" is ambiguous — {len(band)} candidates. '
          f"Wrote contact sheet {png}. This one?")
    for sc, s in band:
        face = f", face {s['face_scale']:.0%}" if s.get("face_scale", 0) else ""
        print(f"   #{s['index']:3d}  {fmt_t(s['start'])}  {s['bucket']}{face}  "
              f"(score {sc:.2f})")
    print(f'   pick with:  resolve.py "{args.phrase}" --pick <N>')
    return 0


if __name__ == "__main__":
    sys.exit(main())
