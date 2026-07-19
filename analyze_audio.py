#!/usr/bin/env python3
"""Stage 2 — Audio analysis.

librosa: tempo, beat times, onset-strength curve, RMS energy curve, and rough
section boundaries (contiguous high/low-energy runs over the beat grid).

Output: audio_analysis.json  (cached; re-run with --force to recompute).
"""
import argparse
import json
import os
import sys

import numpy as np
import librosa

SR = 22050
HOP = 512
BAR_BEATS = 4


def _beat_sync(feat, beat_frames):
    """Mean each feature over the frames inside each beat -> (F, n_beats)."""
    edges = list(beat_frames) + [feat.shape[1]]
    cols = [feat[:, a:max(b, a + 1)].mean(axis=1)
            for a, b in zip(edges[:-1], edges[1:])]
    return np.stack(cols, axis=1)


# a real drop stands clearly above the rest of the song. If the hottest
# sustained segment isn't at least this prominent over the median segment
# energy, the song has no drop and we synthesize a pseudo-structure (R3).
DROP_PROMINENCE = 0.18


def detect_structure(y, sr, beat_frames, beat_times, beat_energy, duration):
    """Segment the song by timbre+harmony change (beat-synchronous, so
    boundaries land on beats) and label each segment by RELATIVE energy.

    Two regimes (R3, spec Gen 11 S3):
      * confident drop — the hottest sustained segment stands clearly above the
        song: tag it `drop`, tag a ramp into it `build` (the normal path).
      * no drop (ambient / lo-fi) — energy is too flat to fake a peak. Synthesize
        a pseudo-structure: the most intense ~25% of segments become `peak`
        (pseudo-drop-equivalents the grammar re-anchors P10/P11/P24 onto), the
        calmest becomes `floor`. The edit is then carried by color and patience.

    Returns (segments, structure_meta)."""
    n = len(beat_times)
    be = np.asarray(beat_energy)
    if n < 8:
        seg = [{"start": round(beat_times[0], 3) if n else 0.0,
                "end": round(duration, 3), "label": "mid",
                "energy": round(float(be.mean()) if n else 0.0, 3),
                "beat_start": 0, "beat_end": n}]
        return seg, {"synthesized": True, "confidence": 0.0, "has_drop": False,
                     "note": "Song too short to read structure — carried by "
                             "color and patience (R3)."}

    # beat-synchronous timbre (MFCC) + harmony (chroma) feature matrix
    mfcc = librosa.feature.mfcc(y=y, sr=sr, hop_length=HOP, n_mfcc=13)
    chroma = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=HOP)
    feat = _beat_sync(np.vstack([mfcc, chroma]), beat_frames)[:, :n]
    feat = librosa.util.normalize(feat, axis=1)

    # agglomerative segmentation into ~ one part per 16s (clamped)
    k = int(np.clip(round(duration / 16.0), 5, 12))
    k = min(k, n - 1)
    bounds = sorted(set([0, n] + [int(b) for b in
                                  librosa.segment.agglomerative(feat, k)]))

    segs = [{"beat_start": a, "beat_end": b, "energy": float(be[a:b].mean())}
            for a, b in zip(bounds[:-1], bounds[1:]) if b - a >= 2]
    if not segs:
        segs = [{"beat_start": 0, "beat_end": n, "energy": float(be.mean())}]

    # relative-energy tiers across the song
    es = np.array([s["energy"] for s in segs])
    span = es.max() - es.min() + 1e-9
    for s in segs:
        ne = (s["energy"] - es.min()) / span
        s["label"] = "low" if ne < 0.34 else ("mid" if ne < 0.67 else "high")

    # --- confidence gate: is there a REAL drop? ---
    peak = float(es.max())
    med = float(np.median(es))
    prominence = (peak - med) / (peak + 1e-9)
    sustained = any(s["energy"] >= 0.9 * peak
                    and (s["beat_end"] - s["beat_start"]) >= 4 for s in segs)
    confident = prominence >= DROP_PROMINENCE and sustained and len(segs) >= 3

    if confident:
        # the hottest sustained segment(s) -> the drop / main hook
        for s in segs:
            if s["energy"] >= 0.9 * peak and (s["beat_end"] - s["beat_start"]) >= 4:
                s["label"] = "drop"
        # a build = a mid/high segment that ramps UP straight into a drop
        for i in range(len(segs) - 1):
            s, nxt = segs[i], segs[i + 1]
            if nxt["label"] == "drop" and s["label"] in ("mid", "high"):
                a, b = s["beat_start"], s["beat_end"]
                m = (a + b) // 2
                if m > a and b > m and be[m:b].mean() >= be[a:m].mean():
                    s["label"] = "build"
        meta = {"synthesized": False, "confidence": round(prominence, 3),
                "has_drop": True,
                "note": f"Drop detected (prominence {prominence:.2f})."}
    else:
        # --- structure synthesis (R3): elect pseudo-peaks + a floor ---
        order = sorted(range(len(segs)), key=lambda i: -segs[i]["energy"])
        k_peak = max(1, round(len(segs) * 0.25))
        peak_idx = set(order[:k_peak])
        floor_i = min(range(len(segs)), key=lambda i: segs[i]["energy"])
        for i, s in enumerate(segs):
            if i in peak_idx:
                s["label"] = "peak"       # pseudo-drop-equivalent
            elif i == floor_i:
                s["label"] = "floor"      # the calmest sustained stretch
            # others keep their low/mid/high tier (the color arc still travels)
        meta = {"synthesized": True, "confidence": round(prominence, 3),
                "has_drop": False,
                "note": "No drop detected — this edit is carried by color and "
                        "patience (R3). Peaks are pseudo-elected by energy; the "
                        "arc and the confident hold carry the form."}

    for s in segs:
        s["start"] = round(float(beat_times[s["beat_start"]]), 3)
        s["end"] = round(float(beat_times[s["beat_end"]]) if s["beat_end"] < n
                         else duration, 3)
        s["energy"] = round(s["energy"], 3)
    return segs, meta


def analyze(song_path):
    print(f"[audio] loading {song_path} ...", flush=True)
    y, sr = librosa.load(song_path, sr=SR, mono=True)
    duration = float(len(y) / sr)
    print(f"[audio] {duration:.2f}s @ {sr}Hz", flush=True)

    # --- tempo + beats ---
    tempo, beat_frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=HOP)
    tempo = float(np.atleast_1d(tempo)[0])
    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=HOP)
    beat_times = [float(t) for t in beat_times]
    if len(beat_times) >= 2:
        beat_period = float(np.median(np.diff(beat_times)))
    else:
        beat_period = 60.0 / tempo
    print(f"[audio] tempo={tempo:.2f} BPM, {len(beat_times)} beats, "
          f"period~{beat_period:.3f}s", flush=True)

    # --- onset strength + RMS curves (frame-aligned) ---
    onset_env = librosa.onset.onset_strength(y=y, sr=sr, hop_length=HOP)
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    frame_times = librosa.frames_to_time(
        np.arange(len(rms)), sr=sr, hop_length=HOP)

    # --- per-beat energy (RMS sampled at each beat, normalised 0..1) ---
    # This is the signal the sequencer keys off: "how hot is the music here."
    beat_rms = np.interp(beat_times, frame_times, rms)
    lo, hi = np.percentile(beat_rms, 5), np.percentile(beat_rms, 95)
    beat_energy = np.clip((beat_rms - lo) / (hi - lo + 1e-9), 0.0, 1.0)
    beat_energy = [float(e) for e in beat_energy]

    # --- musical structure: segment by timbre+harmony change, label each part
    #     by relative energy (low/mid/high/drop) and flag pre-drop builds ---
    sections, structure = detect_structure(
        y, sr, np.asarray(beat_frames), beat_times, beat_energy, duration)

    # Downsample the continuous curves for a readable, not-huge JSON.
    step = max(1, len(rms) // 2000)
    curve_times = [round(float(t), 3) for t in frame_times[::step]]
    rms_ds = [round(float(v), 5) for v in rms[::step]]
    onset_ds = [round(float(v), 4) for v in onset_env[::step]]

    return {
        "song": os.path.basename(song_path),
        "sr": sr,
        "hop_length": HOP,
        "duration": round(duration, 3),
        "tempo": round(tempo, 3),
        "beat_period": round(beat_period, 4),
        "bar_beats": BAR_BEATS,
        "bar_period": round(beat_period * BAR_BEATS, 4),
        "n_beats": len(beat_times),
        "beat_times": [round(t, 3) for t in beat_times],
        "beat_energy": [round(e, 4) for e in beat_energy],
        "structure": structure,
        "sections": sections,
        "curve_times": curve_times,
        "rms": rms_ds,
        "onset_env": onset_ds,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--song", default="Easy__Easy.mp3")
    ap.add_argument("--out", default="audio_analysis.json")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if os.path.exists(args.out) and not args.force:
        print(f"[audio] {args.out} exists; use --force to recompute. Skipping.")
        return

    data = analyze(args.song)
    with open(args.out, "w") as f:
        json.dump(data, f, indent=2)
    print(f"[audio] wrote {args.out}", flush=True)

    # quick self-inspection
    from collections import Counter
    st = data["structure"]
    print(f"[audio] structure: {'SYNTHESIZED (no drop)' if st['synthesized'] else 'drop detected'}"
          f" (confidence {st['confidence']})")
    labs = Counter(s["label"] for s in data["sections"])
    print(f"[audio] {len(data['sections'])} segments {dict(labs)}")
    for s in data["sections"]:
        print(f"   {s['start']:6.1f}-{s['end']:6.1f}s  {s['label']:5s}  "
              f"E={s['energy']:.2f}")
    print(f"[audio] first beats: {data['beat_times'][:6]}")


if __name__ == "__main__":
    sys.exit(main())
