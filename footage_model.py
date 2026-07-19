#!/usr/bin/env python3
"""Footage-understanding model — proof-of-concept for REINVENTION.md §2.

Computes, per shot, the minimum perceptual knowledge the editorial grammar
needs (principle numbers refer to the spec's rulebook):

  Usability   junk flags (P2), stability score (P19/P40)
  Energy      motion profile + peaks WITH timestamps (P9, P11)
  People      face presence/scale (P5), camera-awareness -> performance (P4)
  Cut points  motion direction + subject screen position at in/out (P15, P17),
              coarse gesture phase at the out-point (P16)
  Look        color palette (P20), composition score, hero index (P1)
  Kinship     near-duplicate group (P3), scene/location cluster (P25),
              uniqueness

Reads scene_cache.json (shot boundaries) — does NOT re-run scene detection.
Output: footage_model.json.  Analysis runs on the 360p proxy for speed; all
timestamps are valid for the 1080p master (same timeline).
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

FLOW_W = 320        # downscale width for optical flow
FLOW_DT = 0.08      # seconds between the two frames of a flow pair (~2 frames)
MIN_USABLE = 0.8    # P2: junk floor on usable length (seconds)
FACE_MODEL = "face_yunet.onnx"


# ---------------------------------------------------------------- frame utils

def read_frame(cap, t):
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
    ok, f = cap.read()
    return f if ok else None


def dhash(gray):
    """64-bit difference hash for near-duplicate detection (P3)."""
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    return int(np.packbits(diff.flatten()).view(np.uint64)[0])


def hamming(a, b):
    return bin(a ^ b).count("1")


def lab_palette(frame, k=3):
    """k dominant LAB colors + weights (P20)."""
    small = cv2.resize(frame, (80, 45), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0)
    _, labels, centers = cv2.kmeans(lab, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k).astype(float)
    order = np.argsort(-counts)
    return centers[order].tolist(), (counts[order] / counts.sum()).tolist()


def palette_mean(palette, weights):
    return np.average(np.array(palette), axis=0, weights=np.array(weights))


def lab_to_hex(lab):
    px = np.uint8([[lab]])
    b, g, r = cv2.cvtColor(px, cv2.COLOR_LAB2BGR)[0, 0]
    return f"#{r:02x}{g:02x}{b:02x}"


def edge_spread(gray):
    """Fraction of grid cells containing meaningful edges — environment shots
    (place) have structure everywhere; close-ups (texture) concentrate it."""
    edges = cv2.Canny(gray, 60, 160)
    gh, gw = 6, 8
    h, w = edges.shape
    cells = [edges[i * h // gh:(i + 1) * h // gh, j * w // gw:(j + 1) * w // gw]
             for i in range(gh) for j in range(gw)]
    return float(np.mean([c.mean() > 5.0 for c in cells]))


def subject_point(gray, face_box):
    """Subject anchor: face center if present, else edge center-of-mass."""
    if face_box is not None:
        x, y, w, h = face_box[:4]
        return (float(x + w / 2), float(y + h / 2))
    edges = cv2.Canny(gray, 60, 160).astype(float)
    if edges.sum() < 1:
        return (gray.shape[1] / 2.0, gray.shape[0] / 2.0)
    ys, xs = np.mgrid[0:gray.shape[0], 0:gray.shape[1]]
    return (float((xs * edges).sum() / edges.sum()),
            float((ys * edges).sum() / edges.sum()))


def thirds_score(pt, w, h):
    """1.0 when the subject sits on a rule-of-thirds intersection (P1)."""
    xs = [w / 3, 2 * w / 3]
    ys = [h / 3, 2 * h / 3]
    d = min(np.hypot(pt[0] - x, pt[1] - y) for x in xs for y in ys)
    return float(np.clip(1.0 - d / (0.5 * np.hypot(w, h)), 0.0, 1.0))


# ---------------------------------------------------------------- per shot

def analyze_shot(cap, start, end, detector):
    dur = end - start
    K = int(np.clip(dur / 0.4, 4, 10))          # sample points
    ts = [start + dur * (i + 0.5) / K for i in range(K)]

    fw = FLOW_W
    profile, globals_, coherences = [], [], []
    grays = {}
    for i, t in enumerate(ts):
        f1 = read_frame(cap, t)
        f2 = read_frame(cap, min(t + FLOW_DT, end - 0.001))
        if f1 is None or f2 is None:
            continue
        if i in (0, K // 2, K - 1):
            grays[i] = (t, f1)                   # keep full frames for look/faces
        h0, w0 = f1.shape[:2]
        fh = int(round(h0 * fw / w0))
        g1 = cv2.cvtColor(cv2.resize(f1, (fw, fh)), cv2.COLOR_BGR2GRAY)
        g2 = cv2.cvtColor(cv2.resize(f2, (fw, fh)), cv2.COLOR_BGR2GRAY)
        flow = cv2.calcOpticalFlowFarneback(g1, g2, None,
                                            0.5, 3, 15, 3, 5, 1.2, 0)
        mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
        gx, gy = float(np.median(flow[..., 0])), float(np.median(flow[..., 1]))
        m = float(mag.mean())
        profile.append((round(t, 3), round(m, 4)))
        globals_.append((gx, gy))
        coherences.append(float(np.hypot(gx, gy) / (m + 1e-6)))
    if not profile:
        return None

    mags = np.array([m for _, m in profile])

    # motion peaks with timestamps (P9/P11): local maxima above the shot's 70th pct
    peaks = []
    thr = np.percentile(mags, 70)
    for i in range(len(mags)):
        left = mags[i - 1] if i > 0 else -1
        right = mags[i + 1] if i < len(mags) - 1 else -1
        if mags[i] >= max(left, right) and mags[i] >= thr and mags[i] > 0.05:
            peaks.append({"t": profile[i][0], "strength": round(float(mags[i]), 4)})
    peaks = sorted(peaks, key=lambda p: -p["strength"])[:3]

    # stability (P19/P40): erratic global motion = handheld jitter
    gv = np.array(globals_)
    jitter = float(np.std(np.diff(gv, axis=0))) if len(gv) > 2 else 0.0
    stability = float(1.0 / (1.0 + 3.0 * jitter))

    # look features from the middle frame
    _, mid = grays.get(K // 2, list(grays.values())[0])
    mid_gray = cv2.cvtColor(mid, cv2.COLOR_BGR2GRAY)
    H, W = mid_gray.shape
    brightness = float(mid_gray.mean() / 255.0)
    clipped = float(((mid_gray < 8) | (mid_gray > 247)).mean())
    sharpness = float(cv2.Laplacian(mid_gray, cv2.CV_64F).var())
    contrast = float(np.clip(mid_gray.std() / 64.0, 0, 1))
    palette, pweights = lab_palette(mid)
    spread = edge_spread(mid_gray)
    phash = dhash(mid_gray)
    # center-crop signature: distinguishes SUBJECT dupes from same-room shots
    ch, cw = H // 4, W // 4
    center = mid[ch:H - ch, cw:W - cw]
    phash_c = dhash(cv2.cvtColor(center, cv2.COLOR_BGR2GRAY))
    palette_c, pweights_c = lab_palette(center, k=2)

    # faces on up to 3 kept frames (P5); keep the largest
    face_scale, face_pt, n_faces = 0.0, None, 0
    if detector is not None:
        for _, fr in grays.values():
            h0, w0 = fr.shape[:2]
            detector.setInputSize((w0, h0))
            _, faces = detector.detect(fr)
            if faces is None:
                continue
            n_faces = max(n_faces, len(faces))
            for f in faces:
                if f[3] / h0 > face_scale:
                    face_scale = float(f[3] / h0)
                    face_pt = [float(f[0] + f[2] / 2) / w0,
                               float(f[1] + f[3] / 2) / h0]

    # composition (P1): thirds placement + sharpness + exposure + contrast
    fb = None
    if face_pt is not None:
        fb = [face_pt[0] * W - 10, face_pt[1] * H - 10, 20, 20]
    spt = subject_point(mid_gray, fb)
    composition = float(0.40 * thirds_score(spt, W, H)
                        + 0.25 * contrast
                        + 0.25 * (1.0 - clipped)
                        + 0.10 * min(brightness / 0.5, 1.0) * (brightness < 0.92))

    # in/out cut-point signatures (P15/P17) + coarse gesture phase (P16)
    def endpoint(pair_idx, key_idx):
        gx, gy = globals_[pair_idx]
        ang = float(np.degrees(np.arctan2(gy, gx)))
        t, fr = grays.get(key_idx, (None, None))
        pos = None
        if fr is not None:
            g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
            p = subject_point(g, None if face_pt is None else
                              [face_pt[0] * g.shape[1] - 10,
                               face_pt[1] * g.shape[0] - 10, 20, 20])
            pos = [round(p[0] / g.shape[1], 3), round(p[1] / g.shape[0], 3)]
        mag = float(np.hypot(gx, gy))
        if mag < 0.15:
            phase = "still"
        elif abs(gy) > abs(gx):
            phase = "rising" if gy < 0 else "falling"
        else:
            phase = "lateral"
        return {"direction_deg": round(ang, 1), "subject_pos": pos,
                "gesture": phase, "global_mag": round(mag, 3)}

    return {
        "start": round(start, 3), "end": round(end, 3),
        "duration": round(dur, 3),
        "motion_profile": profile,
        "motion_mean": round(float(mags.mean()), 4),
        "motion_peaks": peaks,
        "flow_coherence": round(float(np.mean(coherences)), 3),
        "stability": round(stability, 3),
        "brightness": round(brightness, 4),
        "clipped": round(clipped, 4),
        "sharpness": round(sharpness, 1),
        "contrast": round(contrast, 3),
        "edge_spread": round(spread, 3),
        "palette_lab": [[round(v, 1) for v in c] for c in palette],
        "palette_w": [round(w, 3) for w in pweights],
        "palette_center": [[round(v, 1) for v in c] for c in palette_c],
        "palette_center_w": [round(w, 3) for w in pweights_c],
        "dhash": str(phash),
        "dhash_center": str(phash_c),
        "n_faces": int(n_faces),
        "face_scale": round(face_scale, 3),
        "face_pos": face_pt and [round(v, 3) for v in face_pt],
        "composition": round(composition, 3),
        "in_point": endpoint(0, 0),
        "out_point": endpoint(len(globals_) - 1, K - 1),
    }


# ---------------------------------------------------------------- library level

def union_find_clusters(n, linked):
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b in linked:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def library_pass(shots):
    n = len(shots)
    pm = [palette_mean(s["palette_lab"], s["palette_w"]) for s in shots]

    # near-duplicates (P3): full-frame AND center-crop (subject) agreement —
    # same room + different model must NOT count as a dupe. Leader clustering
    # (match the leader, not any member) prevents transitive chaining.
    pc = [palette_mean(s["palette_center"], s["palette_center_w"])
          for s in shots]

    def is_dupe(i, j):
        return (hamming(int(shots[i]["dhash"]), int(shots[j]["dhash"])) <= 6
                and hamming(int(shots[i]["dhash_center"]),
                            int(shots[j]["dhash_center"])) <= 6
                and np.linalg.norm(pc[i] - pc[j]) < 10)

    dupe_leaders, dupes = [], []
    for i in range(n):
        placed = False
        for gid, ld in enumerate(dupe_leaders):
            if is_dupe(i, ld):
                dupes[gid].append(i)
                placed = True
                break
        if not placed:
            dupe_leaders.append(i)
            dupes.append([i])
    for gid, grp in enumerate(dupes):
        best = max(grp, key=lambda k: shots[k]["composition"])
        for k in grp:
            shots[k]["dupe_group"] = gid
            shots[k]["dupe_best"] = (k == best)

    # scene/location clusters (P25): leader clustering — a shot joins a cluster
    # only if it matches the cluster's LEADER, which prevents the transitive
    # chaining that merges the whole film into one blob.
    leaders, scenes = [], []
    scene_of = {}
    for i in range(n):
        placed = False
        for gid, ld in enumerate(leaders):
            if np.linalg.norm(pm[i] - pm[ld]) < 13 \
               and abs(shots[i]["brightness"] - shots[ld]["brightness"]) < 0.10 \
               and abs(shots[i]["edge_spread"] - shots[ld]["edge_spread"]) < 0.25:
                scenes[gid].append(i)
                scene_of[i] = gid
                placed = True
                break
        if not placed:
            leaders.append(i)
            scenes.append([i])
            scene_of[i] = len(scenes) - 1
    for gid, grp in enumerate(scenes):
        for k in grp:
            shots[k]["scene_cluster"] = gid
    sizes = {gid: len(grp) for gid, grp in enumerate(scenes)}
    max_sz = max(sizes.values()) if sizes else 1

    # normalized fields + junk flags (P2)
    sharp = np.array([s["sharpness"] for s in shots])
    slo, shi = np.percentile(sharp, 5), np.percentile(sharp, 95)
    mot = np.array([s["motion_mean"] for s in shots])
    mlo, mhi = np.percentile(mot, 5), np.percentile(mot, 95)
    for s in shots:
        s["sharp_norm"] = round(float(np.clip(
            (s["sharpness"] - slo) / (shi - slo + 1e-9), 0, 1)), 3)
        s["motion_norm"] = round(float(np.clip(
            (s["motion_mean"] - mlo) / (mhi - mlo + 1e-9), 0, 1)), 3)
        junk = []
        if s["duration"] < MIN_USABLE:
            junk.append("too_short")
        if s["brightness"] < 0.04:
            junk.append("black")
        if s["brightness"] > 0.97:
            junk.append("blown")
        if s["clipped"] > 0.5:
            junk.append("clipped")
        # blur alone is not junk — atmospheric shots are soft on purpose.
        # Junk only when soft AND flat AND weakly composed (truly dead).
        if s["sharp_norm"] < 0.02 and s["contrast"] < 0.20 \
           and s["composition"] < 0.70 and s["face_scale"] == 0 \
           and s["motion_norm"] < 0.15:
            junk.append("soft_dead")
        s["junk"] = junk

    # content buckets (P4)
    for s in shots:
        if s["face_scale"] >= 0.12:
            b = "performance"
        elif s["motion_norm"] >= 0.45:
            b = "action"
        elif s["edge_spread"] >= 0.55:
            b = "place"
        else:
            b = "texture"
        s["bucket"] = b

    # uniqueness + hero index (P1)
    for k, s in enumerate(shots):
        uniq = 1.0 - (sizes[scene_of[k]] - 1) / max(max_sz - 1, 1)
        s["uniqueness"] = round(float(uniq), 3)
        peak_q = min(s["motion_peaks"][0]["strength"] / (mhi + 1e-9), 1.0) \
            if s["motion_peaks"] else 0.0
        hero = (0.32 * s["composition"]
                + 0.18 * s["sharp_norm"]
                + 0.16 * peak_q
                + 0.14 * uniq
                + 0.10 * min(s["face_scale"] / 0.25, 1.0)
                + 0.10 * (s["duration"] >= 2.5))
        if s["junk"] or (s.get("dupe_group") is not None
                         and not s.get("dupe_best", True)):
            hero = 0.0
        s["hero_index"] = round(float(hero), 3)

    heroes = sorted((s for s in shots if s["hero_index"] > 0),
                    key=lambda s: -s["hero_index"])
    n_heroes = max(3, int(round(0.05 * n)))
    hero_ids = {id(s) for s in heroes[:n_heroes]}
    for s in shots:
        s["is_hero"] = id(s) in hero_ids

    # motif candidates (P25): scene clusters recurring across the timeline
    total_span = shots[-1]["end"] - shots[0]["start"]
    motifs = []
    for gid, grp in enumerate(scenes):
        if len(grp) < 3:
            continue
        ts = [shots[k]["start"] for k in grp]
        span = (max(ts) - min(ts)) / max(total_span, 1e-9)
        if span >= 0.4:
            best = max(grp, key=lambda k: shots[k]["composition"])
            motifs.append({"scene_cluster": gid, "shots": len(grp),
                           "span": round(float(span), 2),
                           "best_shot": best,
                           "composition": shots[best]["composition"]})
    motifs.sort(key=lambda m: -(m["span"] * m["composition"]))

    # global palette anchors (P20)
    allc, allw = [], []
    for s in shots:
        if s["junk"]:
            continue
        for c, w in zip(s["palette_lab"], s["palette_w"]):
            allc.append(c)
            allw.append(w * s["duration"])
    allc = np.array(allc, np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, labels, centers = cv2.kmeans(allc, 4, None, crit, 4, cv2.KMEANS_PP_CENTERS)
    wsum = np.zeros(4)
    for l, w in zip(labels.flatten(), allw):
        wsum[l] += w
    order = np.argsort(-wsum)
    anchors = [{"lab": [round(float(v), 1) for v in centers[i]],
                "hex": lab_to_hex(centers[i]),
                "weight": round(float(wsum[i] / wsum.sum()), 3)}
               for i in order]

    return {"dupe_groups": len(dupes) - sum(1 for g in dupes if len(g) == 1),
            "scene_clusters": len(scenes),
            "motif_candidates": motifs[:5],
            "palette_anchors": anchors}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", default="mansfallwinter.mp4")
    ap.add_argument("--scenes", default="scene_cache.json")
    ap.add_argument("--out", default="footage_model.json")
    args = ap.parse_args()

    with open(args.scenes) as f:
        cache = json.load(f)
    scenes = cache["scenes"]
    print(f"[fm] {len(scenes)} shots from {args.scenes}", flush=True)

    detector = None
    if os.path.exists(FACE_MODEL):
        detector = cv2.FaceDetectorYN.create(FACE_MODEL, "", (320, 320),
                                             0.7, 0.3, 5000)

    cap = cv2.VideoCapture(args.video)
    shots = []
    for i, (s, e) in enumerate(scenes):
        feat = analyze_shot(cap, s, e, detector)
        if feat is None:
            continue
        feat["index"] = len(shots)
        shots.append(feat)
        if i % 25 == 0:
            print(f"[fm] shot {i + 1}/{len(scenes)}  t={s:6.1f}s "
                  f"peaks={len(feat['motion_peaks'])} "
                  f"face={feat['face_scale']:.2f} "
                  f"comp={feat['composition']:.2f}", flush=True)
    cap.release()

    summary = library_pass(shots)
    out = {"video": os.path.basename(args.video),
           "fps": cache["fps"], "n_shots": len(shots),
           "summary": summary, "shots": shots}
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1)
    print(f"[fm] wrote {args.out}", flush=True)

    # self-inspection
    heroes = [s for s in shots if s["is_hero"]]
    junk = [s for s in shots if s["junk"]]
    buckets = {}
    for s in shots:
        buckets[s["bucket"]] = buckets.get(s["bucket"], 0) + 1
    print(f"[fm] heroes: {len(heroes)}  junk: {len(junk)}  "
          f"dupe groups: {summary['dupe_groups']}  "
          f"scene clusters: {summary['scene_clusters']}")
    print(f"[fm] buckets: {buckets}")
    print(f"[fm] palette anchors: "
          f"{[a['hex'] for a in summary['palette_anchors']]}")
    print(f"[fm] motif candidates: {len(summary['motif_candidates'])}")
    for h in sorted(heroes, key=lambda s: -s['hero_index'])[:6]:
        print(f"   hero #{h['index']:3d} t={h['start']:6.1f}s "
              f"idx={h['hero_index']:.3f} comp={h['composition']:.2f} "
              f"face={h['face_scale']:.2f} bucket={h['bucket']}")


if __name__ == "__main__":
    sys.exit(main())
