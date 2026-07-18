#!/usr/bin/env python3
"""Stage 5 — Renderer.

Reads edl.json and renders the final music video with ffmpeg:
  - each slot is trimmed from the source, re-encoded to uniform params
    (<render W>x<render H> / fps / yuv420p / h264) so segments stream-concat,
  - effects are applied per effects.py (simple -vf, or a -filter_complex),
  - cut points are snapped to the global frame grid so beats never drift,
  - the original song is muxed in as the audio track.

Resolution: matches the SOURCE video by default (no more 640x360 hardcode);
`--height N` renders at height N (width follows aspect). Effect pixel-params in
effects.py scale with the render height, so a look is identical at any res.

Fast preview: `--window START END` renders only the timeline seconds START..END
(a handful of cuts) and muxes the matching slice of the song — seconds instead
of a full-song render while iterating.

Output: the final .mp4 (default out.mp4).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

import effects


def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if p.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed ({p.returncode}):\n{' '.join(cmd)}\n"
            f"{p.stdout.decode(errors='replace')[-1500:]}")
    return p.stdout.decode(errors="replace")


def probe_dims(path):
    """(width, height) of a video's first stream."""
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=p=0:s=x", path
    ]).decode().strip()
    w, h = out.split("x")
    return int(w), int(h)


def render_segment(source, entry, fps, nframes, out_path, w=effects.W, h=effects.H):
    # a cut may carry its own source file (e.g. a generated/external clip);
    # start_in_source is then relative to THAT file
    source = entry.get("source_file") or source
    effect = entry["effect"]
    grade = entry.get("grade", "none")
    src_start = entry["start_in_source"]
    src_len = entry["end_in_source"] - entry["start_in_source"]
    text = entry.get("text")

    if effects.is_complex(effect):
        fc = effects.complex_filtergraph(effect, grade, nframes, fps, w, h, text=text)
        filt = ["-filter_complex", fc, "-map", "[out]"]
    else:
        vf = effects.video_filter(effect, grade, nframes, fps, w, h, text=text)
        filt = ["-vf", vf]
    inp = effects.input_args(effect, src_start, src_len, source)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        *inp,
        "-an", *filt,
        "-frames:v", str(nframes),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-video_track_timescale", "12800",
        out_path,
    ]
    run(cmd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--edl", default="edl.json")
    ap.add_argument("--video", default="mansfallwinter.mp4")
    ap.add_argument("--song", default="Easy__Easy.mp3")
    ap.add_argument("--out", default="out.mp4")
    ap.add_argument("--tmp", default="render_tmp")
    ap.add_argument("--keep", action="store_true", help="keep temp segments")
    ap.add_argument("--height", type=int, default=0,
                    help="output height (0 = match source); width follows aspect")
    ap.add_argument("--window", type=float, nargs=2, metavar=("START", "END"),
                    help="render only timeline seconds START..END (fast preview)")
    args = ap.parse_args()

    data = json.load(open(args.edl))
    edl = data["edl"]
    fps = float(data.get("fps", 25.0))

    # render resolution: match the source unless --height overrides
    sw, sh = probe_dims(args.video)
    if args.height and args.height != sh:
        rh = args.height - (args.height % 2)
        rw = round(sw * rh / sh)
        rw -= rw % 2
    else:
        rw, rh = sw - sw % 2, sh - sh % 2

    # optional preview window: only the slots overlapping [START, END]
    if args.window:
        a, b = args.window
        slots = [e for e in edl if e["timeline_end"] > a and e["timeline_start"] < b]
        if not slots:
            print(f"[render] no slots in window {a}..{b}s"); return
        song_offset = slots[0]["timeline_start"]
        prev_end_frame = round(song_offset * fps)  # keep the global frame grid
    else:
        slots = edl
        song_offset = 0.0
        prev_end_frame = 0

    if os.path.exists(args.tmp):
        shutil.rmtree(args.tmp)
    os.makedirs(args.tmp)

    seg_paths = []
    tag = f" window {args.window[0]:.0f}-{args.window[1]:.0f}s" if args.window else ""
    print(f"[render] {len(slots)} segments @ {rw}x{rh} {fps}fps{tag} ...", flush=True)
    for e in slots:
        end_frame = round(e["timeline_end"] * fps)
        nframes = end_frame - prev_end_frame
        prev_end_frame = end_frame
        if nframes <= 0:
            continue
        seg = os.path.join(args.tmp, f"seg_{e['index']:04d}.mp4")
        render_segment(args.video, e, fps, nframes, seg, rw, rh)
        seg_paths.append(seg)
        if e["index"] % 15 == 0:
            print(f"[render]  seg {e['index']:3d} "
                  f"({nframes} frames, {e['effect']})", flush=True)

    # concat (stream copy — all segments share identical codec params)
    listfile = os.path.join(args.tmp, "concat.txt")
    with open(listfile, "w") as f:
        for p in seg_paths:
            f.write(f"file '{os.path.basename(p)}'\n")
    silent = os.path.join(args.tmp, "silent.mp4")
    print("[render] concatenating ...", flush=True)
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", listfile, "-c", "copy", silent])

    # mux the original song (seeked to the window start so audio stays in sync)
    print("[render] muxing song ...", flush=True)
    run(["ffmpeg", "-y", "-loglevel", "error",
         "-i", silent, "-ss", f"{song_offset:.4f}", "-i", args.song,
         "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
         "-shortest", args.out])

    if not args.keep:
        shutil.rmtree(args.tmp)

    # self-inspection: probe the final file
    dur = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", args.out]).decode().strip()
    vinfo = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,width,height,r_frame_rate,nb_frames",
        "-of", "default=noprint_wrappers=1", args.out]
        ).decode().strip().replace("\n", " ")
    size = os.path.getsize(args.out) / 1e6
    print(f"[render] wrote {args.out}  ({size:.1f} MB, {dur}s)")
    print(f"[render] video: {vinfo}")


if __name__ == "__main__":
    sys.exit(main())
