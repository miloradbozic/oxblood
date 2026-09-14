#!/usr/bin/env python3
"""Stage 3 — Video analysis.

PySceneDetect (content-aware) splits the source into shots. For each shot we
compute cheap OpenCV features on a few sampled frames:
  - motion score   : mean Farneback optical-flow magnitude (how much moves)
  - brightness     : mean luma 0..1
  - dominant_color : k-means dominant BGR of a representative frame -> [r,g,b]
  - face_count     : Haar frontal-face detections on a representative frame

Scene detection is cached to scene_cache.json so re-runs are fast.
Output: shot_library.json
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np
from scenedetect import detect, ContentDetector

# frames sampled per shot for the (expensive) optical-flow motion estimate
FLOW_PAIRS = 4
FLOW_W = 320          # downscale width for optical flow (speed)
MIN_SCENE_LEN = 12    # frames (~0.5s @25fps); avoid ultra-short flicker shots


def get_scenes(video_path, cache="scene_cache.json", force=False):
    if os.path.exists(cache) and not force:
        with open(cache) as f:
            c = json.load(f)
        if c.get("video") == os.path.basename(video_path):
            print(f"[video] using cached scenes ({len(c['scenes'])})", flush=True)
            return c["scenes"], c["fps"]
    print("[video] running scene detection (this reads the whole film)...",
          flush=True)
    scene_list = detect(
        video_path, ContentDetector(threshold=27.0, min_scene_len=MIN_SCENE_LEN))
    cap = cv2.VideoCapture(video_path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    cap.release()
    scenes = [[s.get_seconds(), e.get_seconds()] for s, e in scene_list]
    with open(cache, "w") as f:
        json.dump({"video": os.path.basename(video_path),
                   "fps": fps, "scenes": scenes}, f, indent=2)
    print(f"[video] detected {len(scenes)} scenes @ {fps:.2f}fps", flush=True)
    return scenes, fps


FACE_MODEL = "face_yunet.onnx"  # YuNet (OpenCV 5 dropped Haar cascades)


def load_face_detector():
    if not os.path.exists(FACE_MODEL):
        print(f"[video] {FACE_MODEL} missing; face_count will be 0.", flush=True)
        return None
    return cv2.FaceDetectorYN.create(FACE_MODEL, "", (320, 320), 0.7, 0.3, 5000)


def count_faces(detector, frame):
    if detector is None:
        return 0
    h, w = frame.shape[:2]
    detector.setInputSize((w, h))
    _, faces = detector.detect(frame)
    return 0 if faces is None else int(len(faces))


def read_frame(cap, t_sec):
    cap.set(cv2.CAP_PROP_POS_MSEC, t_sec * 1000.0)
    ok, frame = cap.read()
    return frame if ok else None


def dominant_color(frame, k=3):
    small = cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA)
    Z = small.reshape(-1, 3).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0)
    _, labels, centers = cv2.kmeans(
        Z, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    b, g, r = centers[np.argmax(counts)]
    return [int(r), int(g), int(b)]


def shot_features(cap, start, end, face_detector):
    dur = end - start
    mid = start + dur / 2.0

    # representative frame (middle) for brightness / color / faces
    rep = read_frame(cap, mid)
    if rep is None:
        rep = read_frame(cap, start + 0.05)
    if rep is None:
        return None

    gray = cv2.cvtColor(rep, cv2.COLOR_BGR2GRAY)
    brightness = float(gray.mean() / 255.0)
    color = dominant_color(rep)
    face_count = count_faces(face_detector, rep)

    # motion: mean optical-flow magnitude over a few frame pairs across the shot
    h, w = rep.shape[:2]
    fw = FLOW_W
    fh = int(round(h * fw / w))
    n = FLOW_PAIRS
    mags = []
    # sample interior of the shot; step ~1 frame apart for the pair
    for i in range(n):
        t = start + dur * (i + 0.5) / n
        f1 = read_frame(cap, t)
        f2 = read_frame(cap, min(t + 0.08, end - 0.001))  # ~2 frames @25fps
        if f1 is None or f2 is None:
            continue
        g1 = cv2.cvtColor(cv2.resize(f1, (fw, fh)), cv2.COLOR_BGR2GRAY)
        g2 = cv2.cvtColor(cv2.resize(f2, (fw, fh)), cv2.COLOR_BGR2GRAY)
        flow = cv2.calcOpticalFlowFarneback(
            g1, g2, None, 0.5, 3, 15, 3, 5, 1.2, 0)
        mag = np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
        mags.append(float(mag.mean()))
    motion = float(np.mean(mags)) if mags else 0.0

    return {
        "start": round(float(start), 3),
        "end": round(float(end), 3),
        "duration": round(float(dur), 3),
        "motion": round(motion, 4),
        "brightness": round(brightness, 4),
        "dominant_color": color,
        "face_count": face_count,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", default="mansfallwinter.mp4")
    ap.add_argument("--out", default="shot_library.json")
    ap.add_argument("--scenes", default="scene_cache.json",
                    help="scene-boundary cache (per-project when --project is used)")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    if os.path.exists(args.out) and not args.force:
        print(f"[video] {args.out} exists; use --force to recompute. Skipping.")
        return

    scenes, fps = get_scenes(args.video, cache=args.scenes, force=args.force)

    face_detector = load_face_detector()

    cap = cv2.VideoCapture(args.video)
    shots = []
    for idx, (s, e) in enumerate(scenes):
        feat = shot_features(cap, s, e, face_detector)
        if feat is None:
            continue
        feat["index"] = len(shots)
        shots.append(feat)
        if idx % 25 == 0:
            print(f"[video] shot {idx+1}/{len(scenes)} "
                  f"t={s:6.1f}s motion={feat['motion']:.2f} "
                  f"faces={feat['face_count']}", flush=True)
    cap.release()

    # normalise motion & brightness across the library (0..1) for the sequencer
    if shots:
        mvals = np.array([sh["motion"] for sh in shots])
        mlo, mhi = np.percentile(mvals, 5), np.percentile(mvals, 95)
        for sh in shots:
            sh["motion_norm"] = round(
                float(np.clip((sh["motion"] - mlo) / (mhi - mlo + 1e-9), 0, 1)), 4)

    out = {
        "video": os.path.basename(args.video),
        "fps": fps,
        "n_shots": len(shots),
        "shots": shots,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=2)
    print(f"[video] wrote {args.out} ({len(shots)} shots)", flush=True)

    # self-inspection
    durs = np.array([sh["duration"] for sh in shots])
    mot = np.array([sh["motion"] for sh in shots])
    faces = sum(1 for sh in shots if sh["face_count"] > 0)
    print(f"[video] duration: min={durs.min():.2f} med={np.median(durs):.2f} "
          f"max={durs.max():.2f}s")
    print(f"[video] motion:   min={mot.min():.2f} med={np.median(mot):.2f} "
          f"max={mot.max():.2f}")
    print(f"[video] shots with >=1 face: {faces}/{len(shots)}")
    print(f"[video] longest shots (for filling slots): "
          f"{sorted((sh['duration'] for sh in shots), reverse=True)[:5]}")


if __name__ == "__main__":
    sys.exit(main())
