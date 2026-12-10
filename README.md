# Oxblood

An automatic music-video editor. Give it a song and raw footage; it returns a cut that is locked to the beat, paced to
the song's structure, and planned the way a director would plan it. You steer it in plain language ("slower here", "more
faces in the chorus") instead of on a timeline.

Demo and landing page: https://oxblood.netlify.app

## How it works

The pipeline is a chain of small, cached stages. Each stage writes a plain JSON artifact that the next one reads, so
every decision can be inspected, edited by hand and re-run.

```
song.mp3 ─▶ analyze_audio.py ─▶ audio_analysis.json   tempo, beat grid, sections (intro / build / drop / breakdown)
video.mp4 ─▶ analyze_video.py ─▶ scene_cache.json      shot boundaries (PySceneDetect)
          ─▶ footage_model.py ─▶ footage_model.json    per-shot perception: motion peaks, faces, stability, palette, hero score
          ─▶ treatment.py     ─▶ treatment.json        the creative plan: per-section density, grade, effect budget, climax hero
          ─▶ compile_treatment.py ─▶ edl.json          deterministic compile of the plan into a beat-locked cut list
          ─▶ render.py        ─▶ out.mp4               ffmpeg render, cuts snapped to the frame grid, original song muxed in
```

`reinvent.py` runs the whole loop with one command; `oxblood.py` is the simpler v0 path (beat grid + energy matching).

### Design decisions

- **Plan before cutting.** `treatment.py` writes a one-page Treatment (`TREATMENT.md`) before a single cut exists. The
  editing rules live in an explicit rulebook (`REINVENTION.md`, principles P1–P42: hero shots saved for structural peaks,
  cut-length patterns instead of a metronome, human presence at least every 20s, and so on), and every field in the
  Treatment cites the principle it comes from.
- **Deterministic.** Same inputs + same seed produce the same video. Changing one rule changes only what that rule
  touches, which makes iterating on taste possible.
- **Owner control that survives re-renders.** `steer.py` records every intervention (pins, bans, prompts) in a ledger
  that the compiler honours on every run. Prompts go through a bounded vocabulary: if a request is outside it, the tool
  says what it *can* do instead of guessing.
- **Diff as consent.** A global change ("warmer, slower verses") first prints the Treatment diff (`treatment_diff.py`)
  before spending a render.
- **Explainable cuts.** Every cut in `edl.json` carries a `why` (pin / structural moment / motif / fill); `why.py --at 184`
  tells you why the frame at 184s looks the way it does.
- **Fuzzy references are a conversation.** `resolve.py "the runway shot"` resolves silently when one shot clearly wins,
  otherwise writes a contact sheet and asks which one, then remembers the answer.

## Running it

Requirements: Python 3.11+, ffmpeg, and `pip install librosa opencv-python scenedetect numpy pillow`.
Face detection uses OpenCV's YuNet model; download `face_detection_yunet_2023mar.onnx` from the OpenCV Zoo and save it
as `face_yunet.onnx` in the repo root.

```bash
python reinvent.py --song song.mp3 --video footage.mp4 --project demo      # full loop, cached per project
python oxblood.py  --song song.mp3 --video footage.mp4 --mode needle_drop  # v0 path; modes: needle_drop, cover_story, wobble, auto
python steer.py prompt "more faces in the chorus"                           # steer, then re-run reinvent.py
python why.py --kind detonation                                             # inspect the structural cuts
```

Songs, source footage and rendered videos are not in the repo (see `.gitignore`).

## Status

Working prototype, built as a personal project. It produces complete, watchable music videos end to end; the editorial
grammar and effect palette (~25 frame-exact effects, several reverse-engineered from reference clips) are still evolving.
`build_log.md` is the running engineering log.
