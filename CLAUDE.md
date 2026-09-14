# Oxblood — auto music-video generator

## What this is
A CLI tool that takes a song + a source video and auto-edits a music video:
cut on the beat, shots chosen/restyled to match the music's energy and section
structure. Full concept deck: `Oxblood_Concept.pptx` (same folder) — read it
first for the architecture rationale, this file is the buildable spec.

## Current goal: v0
A working end-to-end script, not a polished tool. Success = running it on the
two assets below produces an .mp4 that is clearly cut on the beat and doesn't
crash. Taste/quality tuning is v1+; don't over-engineer v0.

## Test assets (use these for every run while building)
- Song: `Easy__Easy.mp3` (in this folder) — "Easy, Easy" by boomdjango, 3:36.
  - Tempo: 117.5 BPM (already measured via `librosa.beat.beat_track`)
  - Beat grid starts around t=11.77s, beats every ~0.51s (e.g. 11.773, 12.260,
    12.771, 13.259, 13.769...) — use this to sanity-check your own beat
    detection matches before trusting it on other songs.
  - Bar (4 beats) ≈ 2.04s
- Source video: Louis Vuitton FW21 Menswear film, "Peculiar Contrast, Perfect
  Light" (dir. Virgil Abloh), YouTube: https://www.youtube.com/watch?v=vV_QoQD_nrA
  - Download with `yt-dlp` once, cache locally — don't re-download on every run.
  - It's a ~13-minute film with mixed runway/cinematic footage; expect
    somewhere in the range of 150-400 detected shots after scene-splitting.

## Pipeline (build in this order, each stage's output is the next stage's input)

1. **Ingest** — `yt-dlp` to fetch the source video if given a URL; cache to
   disk. Nothing clever needed here.
2. **Audio analysis** (`analyze_audio.py`) — `librosa`: tempo, beat frames →
   beat times, onset strength curve, RMS energy curve, and rough section
   boundaries (`librosa.segment` self-similarity novelty, or just split on
   large energy deltas for v0 — don't over-build section detection yet).
   Output: `audio_analysis.json`.
3. **Video analysis** (`analyze_video.py`) — `PySceneDetect` (content-aware
   detector) to split the source into shots (start/end timestamps). For each
   shot, compute cheap features with OpenCV: mean optical-flow magnitude
   (motion score), mean brightness, dominant color, face count via Haar
   cascade or similar. Output: `shot_library.json`.
4. **Sequencer** (`sequence.py`) — the actual "brain." Walk the beat grid,
   decide cut points (v0: cut every bar in high-energy sections, every 2 bars
   elsewhere — don't need ML here, simple energy-threshold rule is fine),
   pick a shot for each slot (v0: weighted-random from shots whose motion
   score roughly matches the audio energy at that timestamp, avoid repeating
   a shot within the last N picks). Output: `edl.json` — a plain list of
   `{start_in_source, end_in_source, timeline_start, timeline_end, effect}`.
   **This JSON must be human-readable and hand-editable** — that's the
   contract with the renderer, don't skip it and go straight to rendering.
5. **Renderer** (`render.py`) — reads `edl.json`, uses `ffmpeg` (via
   subprocess or `ffmpeg-python`) to trim/concat clips per the EDL, output
   final `.mp4` muxed with the original song as the audio track. v0 effects:
   hard cuts only, maybe simple speed-up on `effect: "fast"`. Don't build the
   full effects library (loops, stutters, LUTs) yet — hard cuts on the beat
   is already the interesting part to validate.

## Explicit non-goals for v0
- No UI, no config file — CLI flags only (`--song`, `--video`, `--out`,
  `--project`).
- No CLIP/semantic matching, no style presets, no color grading.
- No handling for songs/videos other than the two test assets — don't
  generalize prematurely, get this pair working first.

## Stack
Python 3.11+, `librosa`, `PySceneDetect`, `opencv-python`, `yt-dlp`, `ffmpeg`
(system binary, called via subprocess). All cross-platform (Ubuntu now,
macOS later) — don't take any OS-specific dependency.

## Working style
- Cache expensive steps (download, scene-detection, audio analysis) to disk
  as JSON/files so re-runs during iteration are fast.
- One song per project: `--project NAME` (on `oxblood.py` and `reinvent.py`)
  puts every artefact in `projects/NAME/` instead of the repo root, so a
  second song can't overwrite the first one's caches, EDL or render. The
  folder also carries a `project.json` naming its song + video; if either
  changes under the same project name, only that asset's analysis is
  recomputed and the run says so. Without `--project` everything still lands
  in the root, as before.
- After each stage works, actually inspect the output before moving to the
  next stage — e.g. print the shot count and a few sample shots after stage
  3, don't just trust it silently produced something reasonable.
- Once v0 renders something, watch it. The goal is "does this feel cut to
  the music," which you can only judge by watching the output, not by
  reading the EDL.
