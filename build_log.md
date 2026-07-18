# Oxblood v0 — build log

Running log of what was built and the judgment calls made. Newest at bottom.

## Environment
- Working dir: `/home/milorad/src/oxblood`, not a git repo.
- Only Python 3.14.4 available (spec asked 3.11+). Risk: `librosa`'s `numba`
  dependency often lags new Python releases. **Verified it installs and runs
  on 3.14** — no fallback needed.
- Created a venv at `.venv` and installed: numpy 2.5.0, scipy 1.18.0,
  librosa 0.11.0, scenedetect 0.7, opencv-python-headless 5.0.0.
- System `ffmpeg`/`ffprobe` present at /usr/bin.

### Asset facts (measured, not assumed)
- `Easy__Easy.mp3`: mp3, 48kHz stereo, duration **202.92s** (spec said 3:36 ≈
  216s; the actual file is ~3:23 — used the measured value everywhere).
  Also carries an embedded mjpeg cover-art stream (harmless).
- `mansfallwinter.mp4`: h264, **640x360, 25 fps**, ~911s (~15.2 min), has an
  aac audio track (ignored — we mux the song instead).

### Judgment calls
- **Stage 1 (Ingest) skipped**: the source video is already local as
  `mansfallwinter.mp4`, so no `yt-dlp` download is needed. Removes a moving
  part. Kept the rest of the pipeline exactly as specced.
- Used `opencv-python-headless` (no GUI libs) since this is a CLI/headless
  box — same cv2 API, avoids missing-libGL issues.

## Stage 2 — Audio analysis (analyze_audio.py) ✅
- Output `audio_analysis.json`: tempo, 393 beat times, per-beat normalised
  energy, 37 rough sections (high/low energy runs), plus downsampled RMS &
  onset curves for inspection.
- Detected tempo **117.45 BPM** — matches spec's 117.5. Beat period 0.511s.
- **Judgment call / spec reconciliation**: my beat grid starts ~3.3s, but the
  spec's example grid starts ~11.77s. Cause: my `Easy__Easy.mp3` is 202.9s
  while the spec author's file was 216s (3:36) — same song, differently
  trimmed, so absolute beat phase shifts even though tempo is identical. So the
  spec's absolute timestamps are not a valid check for THIS file.
- Instead verified phase the right way: mean onset strength ON beats (7.48) vs
  OFF beats (5.26) = **1.42x**, and the optimal phase shift within +/-half a
  beat is **0.000s**. Beats sit on the music. Detection trusted.

## Stage 3 — Video analysis (analyze_video.py) ✅
- Scene detection: **179 shots** (ContentDetector thr=27, min_scene_len=12
  frames). Within the spec's expected 150-400. Cached to scene_cache.json.
- Per-shot features via OpenCV on sampled frames: motion (mean Farneback
  optical-flow magnitude over 4 frame-pairs, computed at 320px for speed),
  brightness, dominant_color (k-means k=3), face_count, plus a library-
  normalised motion_norm 0..1. Output shot_library.json. ~57s total.
- **Judgment call — face detector**: OpenCV 5.0 removed the legacy Haar
  `CascadeClassifier` and bundles no cascade XML. Spec allows "Haar cascade or
  similar", so used OpenCV 5's supported **YuNet** DNN detector
  (face_yunet.onnx, 232KB, fetched once & cached). Result: 98/179 shots have
  >=1 face — plausible for a menswear film.
- **Judgment call — degenerate tail**: shot #178 is 141s of near-black end
  credits (brightness 0.01, color [0,0,0]). Flagged to be excluded from the
  sequencer's candidate pool (brightness < 0.04) so the edit never cuts to
  black. Motion is skewed low (median motion_norm ~0.24) as expected for a
  slow cinematic film; upper deciles supply the high-motion shots.
- Fill pools healthy: 124 shots >=2.1s, 50 >=4.1s, 16 >=8.2s.

## Stage 4 — Sequencer (sequence.py) ✅
- Output edl.json: **70 cuts**, 9 with 2x "fast" effect, 45 distinct shots.
- Cut density: 1 bar (4 beats, ~2.04s) per shot in high-energy sections,
  2 bars (~4.08s) elsewhere. Shot pick = weighted-random by Gaussian match of
  motion_norm to the slot's target energy (sigma 0.28), excluding near-black
  shots and the last 8 picks. In-point randomised within the chosen shot.
- Intro (0 -> first beat) and outro (last beat -> song end) pad slots so the
  timeline spans the song exactly (0 -> 202.92s) for clean audio muxing.
- Deterministic via --seed (default 0) so runs are reproducible/inspectable.
- **Validated**: all interior cut boundaries land exactly on beats (0 off-beat);
  all source in/out ranges inside their shot; source_len/speed == slot duration
  for every slot; fast effect only in high sections; 0 back-to-back repeats.
- **Judgment call**: cut density keys off the section label of the slot's FIRST
  beat (per spec's "use sections"); at a few section boundaries the slot's mean
  energy can differ from that first-beat label. Harmless for v0; soft motion
  matching absorbs it.
## Stage 5 — Renderer (render.py) ✅
- Reads edl.json; per slot trims the source and re-encodes to uniform params
  (640x360 / 25fps / yuv420p / h264) so segments stream-concat cleanly; "fast"
  slots sped via setpts; then muxes the original song as AAC audio.
- **Zero-drift trick**: each clip's frame count = round(timeline_end*fps) -
  round(prev_end*fps), snapping every cut to the global frame grid so beat
  alignment never accumulates rounding error over 70 cuts.
- Fixed a self-inspection bug: this ffmpeg build rejects the ffprobe `np=1`
  shorthand; switched to `noprint_wrappers=1:nokey=1`.
- Output **out.mp4**: 25.6 MB, **202.920s** (== song), h264 640x360 @25fps,
  5072 frames, AAC 48kHz stereo. Render ~27s.

## End-to-end verification ✅
- Added `oxblood.py` single-command orchestrator (`--song --video --out
  [--seed --force]`) chaining all stages; whole pipeline runs from one command.
- **Cut-on-beat proof**: ran scene detection on the *rendered* out.mp4 and
  compared detected cuts to the beat grid. 66 cuts detected; nearest-beat
  distance median **0.011s**, mean 0.013s; **65/66 within a single frame
  (0.040s) of a beat**. The lone 0.198s outlier is a false-positive mid-shot
  detection, not an edit. (A few intended low-contrast cuts between similar
  shots aren't flagged by the detector, but they are present in the file.)
- **Visual check**: tiled 12 frames sampled just after cuts across the whole
  timeline — all real, well-exposed, varied LV FW21 footage (runway, marble
  sets, mountain vista, distinct looks); no black/broken frames.

## Result
`out.mp4` plays correctly and is provably cut on the beat (cuts within ~1 frame
of musical beats), muxed to the full song. v0 goal met.

## v1 — effects library (effects.py, +sequence.py, +render.py) ✅
Added a real effects layer on top of the beat-cut engine. EDL now carries two
independent per-cut fields: `effect` (motion/structural) and `grade` (colour).

**Effects** (ffmpeg filter per effect in effects.py):
- `fast` 2x (setpts), `slow` 0.5x, `reverse` (backward), `zoom_in` (animated
  punch-in via zoompan on a 2x-upscaled source), `flash` (0.12s fade-from-white
  beat accent), `stutter` (loop a half-slot snippet), plus plain `cut`.

**Grades**: `punch` (contrast+sat), `bw`, `warm`, `cool`, `sepia`, `none`.

**Sequencer** now assigns them musically: high-energy sections favour
fast/stutter/zoom/reverse + punch; low-energy favour slow/bw/cool/sepia; the
first cut of a high-energy section gets a flash/zoom accent; no same effect
twice in a row; falls back to a plain cut if no shot is long enough for the
effect (e.g. fast needs 2x source).

**Robustness decisions:**
- SOURCE_FACTOR: each effect declares how much source a slot needs (fast 2x,
  slow 0.5x, stutter 0.6x) so the sequencer picks a long-enough shot and sets
  the in/out points; validated source ranges stay within shots for all 70 cuts.
- **Exact-frame guarantee across all effects**: every filter chain ends with
  `tpad=stop=6:stop_mode=clone` and the renderer caps with `-frames:v N`. tpad
  tops up any 1-frame rounding shortfall (only possible on buffered effects) by
  cloning the last frame; -frames:v caps to exactly N. Unbounded effects never
  hit EOF before the cap, so tpad is a no-op for them. Result: every segment is
  exactly N frames → cuts stay locked to the beat with zero drift.
- **Buffering guard**: `reverse`/`stutter` buffer input, so their ffmpeg input
  is length-bounded with `-t` (via effects.BOUNDED) — otherwise reverse would
  buffer the entire remaining film into RAM. Non-buffering effects keep the
  unbounded-input + frame-cap approach from v0.

**Verification:**
- Isolation test: all 7 effects x grades render without error and produce
  EXACTLY the target 51 frames; flash frame-0 brightness 255 (fires), zoom
  framing changes across the clip, grades visibly distinct (bw grayscale,
  sepia gold, punch saturated).
- Full render out.mp4: 202.920s, 5072 frames (identical to v0 — exactness held
  across every effect). 70 cuts: cut 25, zoom_in 12, reverse 12, slow 9,
  fast 7, stutter 4, flash 1; grades none 32, punch 17, bw 7, cool 6, sepia 5,
  warm 3.
- On-beat proof on the rendered file: **68/69 intended edits realised within 1
  frame** of their beat; 71/73 detected changes sit on a beat (the 2 off-beat
  detections are flash/stutter internal jumps, not edits). Effects did NOT
  break beat alignment.

## v1 result
`out.mp4` is cut on the beat AND now carries a musically-driven mix of speed
ramps, reverses, zoom punch-ins, stutters, a white-flash drop accent, and
colour grades — all reproducible via `python oxblood.py` (seed-controlled) and
hand-editable through edl.json's `effect`/`grade` fields.

## v2 — modes: Cover Story (mode layer over effects.py + sequence.py) ✅
Turned the single house style into a swappable **mode** system: the effect /
grade / caption *policy* is per-mode; the beat-walk, shot picking and frame-
exact render are shared. `--mode {needle_drop,cover_story}` on sequence.py and
oxblood.py; default `needle_drop` == the old v1 behaviour (unchanged).

**Cover Story** (fashion-editorial mode):
- New effect `freeze` — grabs one source frame and holds it for the whole slot
  (`loop=loop=-1:size=1:start=0`, bounded input; frame-exact via the existing
  tpad + `-frames:v N` guard). SOURCE_FACTOR 0.1, added to BOUNDED.
- New grades `mono` (high-contrast B&W) and `bleach` (cold bleach-bypass).
- Editorial captions: bundled **Playfair Display** (assets/PlayfairDisplay.ttf,
  shipped, not a system-font dep) drawn via `drawtext` — an intro "COVER STORY"
  title card, an "N°NN" hero look-number on each high-section start (always a
  freeze), and a "FIN" sign-off. Alpha fade-in. New optional EDL field `text`.
- Policy `_choose_cover`: no fast/stutter/zoom — only cut/slow/freeze + mono/
  bleach; section starts are hero freezes. Deliberately calm.

**Verification:**
- Isolation: freeze+caption+mono, slow+bleach, cut+mono, intro title card all
  render frame-exact (50/50, 82/82, 100/100, 82/82); the alpha-fade drawtext
  expr (commas inside single quotes) parses; `°` + Playfair oldstyle numerals
  render.
- Full render out_cover.mp4: 202.920s (== song), 640x360@25, 5069 frames, AAC;
  70 cuts (freeze 23, cut 31, slow 16), grades mono 44 / bleach 26, 10 captions.
  Beat alignment preserved by construction (timeline math + frame-grid snap
  untouched; every segment frame-exact). Contact sheet across the timeline: one
  coherent B&W/bleach editorial world, captions land, no black/broken frames.

**Deferred (dream-tier) for Cover Story:** true single-accent colour (keep one
hue), matched-cut on motion *direction* (needs analyze_video.py work), film-burn
xfade between sections, `minterpolate` buttery slow-mo. Next signature mode:
**Red Room** (Lynch).

## v2.1 — flicker effects (effects.py) ✅
Reverse-engineered a user-supplied "light switching off" reference clip
(measured per-frame YAVG: it dims to ~0.4x — a DIMMING, not a cut to black — on
an irregular hand-switched rhythm) and added two effects:
- `flicker`      — beat-locked strobe: dark 2 of every 6 frames, in phase with
  the slot's downbeat.
- `flicker_wild` — irregular, reproducible-but-uneven dark bursts (seeded by
  the segment frame count) = a faulty-light / Lynch feel.
Both toggle a full-frame `drawbox=color=black@0.62` via a timeline `enable` expr
(regular `mod` vs a generated union of `between()` ranges). SOURCE_FACTOR 1.0,
not bounded. Verified on source footage: output brightness oscillates ~170<->73
(ratio 0.43, matching the reference's dim-not-black character).
**Placement: manual for now** — not auto-inserted by the sequencer. To use, set
an EDL entry's `"effect"` to `"flicker"` or `"flicker_wild"` (source_factor is
1.0, so no in/out changes needed). Earmarked as the signature move for the
future Red Room (Lynch) mode.

## v2.2 — `wobble` effect (effects.py) ✅
Reverse-engineered a second reference (a screen-capped B&W rap video): measured
SATAVG ~0.05 (pure greyscale), YMIN~12 / YMAX~220 (crushed blacks, blown
highlights, dark low-key), plus heavy slow-shutter motion smear. Packaged the
whole "3am noir" look as ONE self-contained effect `wobble`:
`tmix=frames=5` (woozy motion trails) + `hue=s=0` + a hard S-curve
(`curves=all='0/0 0.30/0.07 0.72/0.97 1/1'`). Ignores the `grade` field.
SOURCE_FACTOR 1.0, not bounded (tmix is a sliding window; frame-exact under the
`-frames:v` cap — verified 90/90). On source footage: SATAVG 0.00, YMIN 7 /
YMAX 246 — matches the reference's greyscale + crush. **Placement: manual** (set
an EDL entry's `effect` to `wobble`). Dials: smear = tmix `frames`; darkness =
the curve. A natural building block for the future Red Room / a Noir mode.

## v2.3 — `wobble` mode + variants (effects.py + sequence.py) ✅
Parameterised the wobble effect into three variants (WOBBLE dict): `wobble_soft`
(tmix 3, gentle curve), `wobble` (5), `wobble_heavy` (8, darker crush) — more
tmix frames = more smear, a harder curve = moodier/darker. Added a whole-video
`wobble` MODE (sequencer `_choose_wobble`): every slot gets a wobble variant
chosen by section energy (high -> heavy/medium, low -> soft/medium, bookends ->
soft) so the noir look breathes with the music instead of one flat setting.
`--mode wobble` on sequence.py / oxblood.py. Render out_wobble.mp4: 202.920s,
5072 frames (still beat-locked), variants wobble 32 / heavy 21 / soft 17.

## v2.4 — water-distortion family: ripple / liquid / shatter (effects.py + render.py) ✅
Reverse-engineered a "water drops shattering the image" reference into a
displacement-WARP family (not a blur). Three named variants:
- `ripple`  — clean traveling-wave ripple (two `geq` sine displacement maps).
- `liquid`  — soft organic refraction (two animated `perlin` maps, contrast 0.8).
- `shatter` — heavy liquid break-up (perlin, contrast 1.3).
All feed ffmpeg `displace=edge=mirror` (map grey 128 = no shift). Because they
need extra generated map inputs, effects.py gained `is_complex()` +
`complex_filtergraph()`, and render.py routes complex effects through
`-filter_complex ... -map [out]` (plain `-vf` for the rest). Same
format/fps/tpad + `-frames:v N` tail keeps them frame-exact (verified 75/75
each). SOURCE_FACTOR 1.0, not bounded. **Placement: manual** (set an EDL entry's
`effect`). Perlin is heavier: a full 70-cut render with 6 water hits ~47s (vs
~20s). Calibration: raw perlin luma swings ~78..182; `eq=contrast` sets the
displacement amplitude.

## v2.5 — avant-garde effect batch (effects.py + render.py) ✅
Six new aesthetic looks, all frame-exact, hand-placeable:
- `echo`    — luminous ghost trails (`lagfun=decay=0.95`; shows on motion).
- `prism`   — chromatic-aberration colour split (`rgbashift=rh=-8:bh=8`).
- `thermal` — false-colour heat map (`pseudocolor=preset=magma`); self-coloured.
- `neon`    — glowing cyan wireframe: `edgedetect=mode=wires` -> `lutrgb=r=0` ->
  `gblur` (edges on black); self-coloured.
- `mirror`  — 4-fold kaleidoscope (crop/hflip/hstack + crop/vflip/vstack); complex.
- `bloom`   — dreamy glow: screen-blend blurred highlights over base; complex.
`echo/prism/thermal/neon` are simple -vf; `mirror/bloom` use the complex path.
Added a NO_GRADE set (thermal/neon + the wobble family) so self-coloured effects
ignore the `grade` field.
**Bug found & fixed:** ffmpeg `blend` on packed `rgb24` corrupts channels (bloom
rendered magenta); converting to planar `gbrp` before `blend` fixes it. Verified
all six render 50/50 frames; showcase montage built on shot #72.

## v3.0 — real resolution + fast preview window (render.py, effects.py, oxblood.py) ✅
Two tool-quality upgrades (not effects):
- **Render at source resolution.** render.py no longer hardcodes 640x360 — it
  probes the source (`probe_dims`) and renders at its W×H; `--height N` overrides
  (width follows aspect, snapped even). effects.py pixel-params now scale with a
  factor s=h/REF_H (360): rgbashift shift, sine ripple amp+wavelength, perlin
  amplitude (contrast*s) & feature size (xscale/s), bloom/neon gblur sigma, and
  the Playfair caption font/offset — so a look is identical at any res. Re-fetched
  the LV film at 1080p via `yt-dlp -f 137` (video-only, 176MB, same 25fps,
  duration 911.36s ≈ the 360p's 911.41s), so the existing shot_library/edl stay
  valid unchanged; just render from mansfallwinter_1080.mp4 at 1920x1080.
- **Fast preview window.** `render.py --window START END` renders only the slots
  overlapping that range and muxes the song seeked to the window start (`-ss`),
  keeping beat sync; prev_end_frame is seeded to the window's first-slot grid
  frame so cuts stay frame-exact. `--height`/`--window` also on oxblood.py. A 35s
  1080p preview renders in ~20s vs a full-song 1080p render (~3+ min).
Verified: 360p-vs-1080p crop shows a clear sharpness win; liquid/wobble render
correctly at 1080p; preview_1080.mp4 = 1920x1080, 36s, in-sync audio.

## v3.1 — smarter "brain": musical structure detection (analyze_audio.py + sequence.py) ✅
Replaced the noisy binary high/low energy-run sections (37 flip-floppy segments)
with real STRUCTURE detection driving the edit:
- analyze_audio.py `detect_structure()`: beat-synchronous MFCC (timbre) + chroma
  (harmony) feature matrix -> `librosa.segment.agglomerative` into ~k=dur/16
  segments (boundaries land on beats). Each segment labelled by RELATIVE energy
  (low/mid/high); the hottest sustained part(s) -> `drop`; a mid/high segment
  ramping up into a drop -> `build`. On "Easy, Easy": 12 clean segments — intro,
  main hook (drop 16-60s), verses, breakdowns (incl. near-silent breaks E~0.00),
  a build 176-184s, and the finale drop 184-203s.
- sequence.py drives cut DENSITY off structure via `cut_step()`: drop=every 2
  beats (rapid), high=4, mid=6, low=8; a `build` accelerates cuts 8->2 beats into
  the drop. `bucket()` maps rich labels back onto the modes' high/low effect
  policies; a drop's first cut gets a guaranteed hit (needle=flash+punch,
  wobble=heavy, cover=hero freeze). Result: 120 cuts, density ~0.9/s on drops vs
  ~0.3/s in breakdowns (3x), timeline still gap-free & beat-exact (verified).
QA: a cv2 song-structure map (segment bands + energy curve + cut ticks — ticks
visibly bunch on the drops) renders from audio_analysis.json + edl.json.

## v3.2 — colour-preserving wobble (effects.py + sequence.py) ✅
The wobble family now has colour-keeping twins next to the B&W noir ones:
`wobble_color` / `_soft` / `_heavy` — same tmix motion smear, but instead of
`hue=s=0` + crush they keep the footage's colour with a light saturation/contrast
nudge (tmix averaging desaturates a touch, so nudge it back). WOBBLE dict values
are now (frames, look-filter chain). New `--mode wobble_color` (sequence.py
`_choose_wobble` gained a `color` flag; the drop-hit uses wobble_color_heavy).
Delivered a full-song wobble_color render at 720p (structure-aware, 120 cuts).

## v3.3 — `auto` mode + freeze cap (sequence.py) ✅
- `--mode auto`: intelligent full-palette policy (`_choose_auto`) — hot sections
  draw from the punchy pool (fast/zoom/stutter/prism/reverse/echo/mirror/flash/
  thermal + punch grades), calm sections from the dreamy pool (slow/freeze/bloom/
  liquid/echo/wobble_color/ripple + desaturated grades), intro/outro soft
  bookends; drop-start gets a flash/mirror/zoom hit. Verified on a NEW song
  (cuti2.mp3, 136 BPM, auto-detected build 28-70s + main drop 70-168s): cut
  density 0.3/s intro -> 0.5/s build -> 1.16/s drop; 164 cuts, whole palette
  spread sensibly.
- **User feedback fix — freeze cap:** a freeze held >2.2s reads as "video
  stopped" and breaks flow (was holding 3.5s on 8-beat low slots). Central rule
  in sequence(): freeze on a slot longer than MAX_FREEZE_SEC (2.2s) swaps to
  `slow` — equally calm but the image keeps moving. Applies to all modes.

## reinvention branch — footage-understanding POC (footage_model.py, footage_report.py) ✅
First implementation step of REINVENTION.md: §2 (footage-understanding model)
as a working proof-of-concept, because the spec's own verdict was "the next
real investment is perceptual, not conceptual."
- **footage_model.py** (~97s on the 360p proxy, timestamps valid for 1080p):
  per shot — motion profile + peaks WITH timestamps (P9/P11), stability
  (P19/P40), face presence/scale via YuNet (P5), composition score
  (thirds+contrast+exposure), LAB palette + center-crop palette, dHash +
  center-crop dHash, edge spread, in/out cut-point signatures (direction,
  subject position, coarse gesture phase — P15/P16/P17), content bucket (P4).
  Library level — junk floor (P2), near-dupes (P3), scene clusters (leader
  clustering — union-find chains everything into one blob), uniqueness, hero
  index (P1), motif candidates (P25), global palette anchors (P20).
- **Calibration fights won:** (1) scene/dupe clustering must be leader-based,
  not union-find — transitive chaining merged 179 shots into 2 clusters;
  (2) "same room, different model" is NOT a dupe — require center-crop
  hash+palette agreement, which cut a false 31-shot dupe blob to true pairs;
  (3) blur alone is not junk — the film's atmospheric snow openers scored
  sharp_norm<0.02 but composition 0.87+; junk now requires soft AND flat AND
  weakly composed. Visual verification via contact sheets for all three.
- **footage_report.py** -> footage_report.md: the spec's R4 Footage Report,
  strategy-first, generated from real data. On the LV film it independently
  reproduced the spec's S1 prediction ("hero-rich → holds and hero economy",
  marble/black/snow anchors) and found a real P27 bookend pair (#10 at 1:56 /
  #175 at 12:40 — same arched-doorway framing at opposite ends of the film).

## reinvention branch — Treatment generator (treatment.py) ✅
Core-loop step 3: turns audio_analysis.json (structure) + footage_model.json
(perceptual layer) into the TREATMENT — the one-page creative plan the edit
compiles from. Instantiates the grammar as concrete decisions BEFORE any cut:
- **Strategy** self-selected from the library (hero-rich+stable → holds & hero
  economy; else presence, or rhythm+colour).
- **Hero economy (P1/P7/P11/P28):** best hero reserved for the LAST peak;
  detonation quality rises toward the climax; reserve heroes play clean (P33).
- **Palette arc (P20):** anchors from footage + per-section grade ramp
  (cold verses → punchier drops, staying inside the anchors).
- **Texture families (P22):** picks ≤2 vocabularies; every effect must come from
  them. LV → {bloom, speed_ramp}.
- **Motif (P25/P28)** elected distinct from the **bookend pair (P27)**;
  **pre-drop holds (P10)** before each drop; a **confident ≥8s hold (P31)** in
  the longest breakdown.
- **Per-section intent:** cut density (P8), bucket ratios (P4), effect budget
  (P29/P34), grade (arc) per section.
Outputs treatment.json (compiler input, gitignored) + TREATMENT.md (the
owner-editable contract). Deterministic via --seed. Known refinement for the
compiler: weight content bucket into detonation suitability (the climax hero
resolved to a `place` shot on composition alone). Next: compile_treatment.py.

## reinvention branch — Treatment compiler + end-to-end loop (compile_treatment.py) ✅
Core-loop step 4: compiles a TREATMENT into edl.json (render.py's format).
- Builds the beat-locked slot grid from each section's cut density (P8),
  reserving structural moments first: pre-drop holds (P10), the confident hold
  (P31), hero detonations landed on the shot's motion peak (P9/P11), bookend
  open/close (P27), motif recurrences (P25/P28); then fills the rest by the
  section's content-bucket ratio (P4) and energy, grading every cut with the
  section's arc colour (P20/P21) and spending effects only from the Treatment's
  texture families within the section budget (P22/P29). Every cut carries a
  provenance `why` (R1).
- On the test pair: 124 cuts, effects only from {bloom, speed_ramp} (bloom/flash/
  fast/slow/zoom — zero out-of-family), timeline contiguous & beat-aligned
  (max_gap 0), 5 detonations + climax hero #167 on the final drop, pre-drop hold
  into it, bookend #10/#175.
- **End-to-end proven:** treatment.py -> compile_treatment.py -> render.py on the
  1080p master (720p out_treatment.mp4, 202.92s, 5072 frames). Verification
  frames confirm the plan materialised: open/close are the same arched-doorway
  composition (P27), heroes detonate on the drops, climax hero opens the final
  drop, calm hold precedes it.
- **v2 refinements noted:** (1) weight content bucket into detonation suitability
  (climax resolved to a `place` shot on composition alone); (2) dedup the
  confident-hold vs pre-drop-hold overlap when they fall in the same section.
Next spec pieces (unbuilt): the Ledger/pins control layer + prompt->Treatment.

## reinvention branch — Pillar 2: control layer (steer.py + compile_treatment.py) ✅
The owner-control half of the spec: a LEDGER of overrides the compiler honours,
so fixes survive every re-render (Pillar 2).
- **steer.py** records interventions: pins (content/moment), bans (shot/effect),
  and a bounded prompt vocabulary that compiles NL → Treatment amendments
  (effect budget, grade, texture families, climax bucket). Unrecognized prompts
  print the vocabulary (spec F2). A pin snapshots the full resolved cut from the
  current EDL, so a lock is a true freeze, not a re-derive.
- **compile_treatment.py --ledger** applies amendments to the Treatment, enforces
  bans as hard constraints, overrides pinned slots. Precedence: pins > amendments
  > Treatment > rulebook. Every affected cut's provenance `why` cites the pin.
- **Determinism fix (load-bearing):** resolve each slot's cut BEFORE applying a
  pin, and don't reserve a pinned shot — so a pin/prompt never perturbs the RNG
  stream of any other cut.
- **Survival guarantee demonstrated (spec S5):** one prompt ("climax should be a
  performance shot") changed exactly **1/124** cuts (climax #167→#34); a
  moment-locked cut stayed byte-identical vs baseline AND survived a full restyle
  ("switch to smear and glitch") that re-dressed 112/124 cuts.
Refinements left: fill isn't fully stable under shot reservation (greedy
recent-list cascade); pin-by-timeline breaks if cut density changes; scopes
beyond `video` (the `always`-scope Taste Profile) not yet wired.

## reinvention branch — compiler refinements (treatment.py + compile_treatment.py) ✅
Closed the three refinements the compiler commits flagged:
- **Detonation suitability weights content bucket** (was: climax resolved to a
  `place` shot on composition alone). A hero's fitness to detonate a peak is now
  `hero_index + bucket_bonus` (performance +0.08, action +0.05, texture 0,
  place −0.05) — a detonation is a moment of presence, not a pretty still. The
  climax on the test pair moved #167 (`place`) → **#34 (`performance`)**, still
  escalating (best suitability on the final drop, P7/P28).
- **Confident-hold / pre-drop-hold dedup (P31 vs P10).** Two holds could land in
  one section (the confident-hold section was also the drop's pre-drop section),
  and the earlier naive fix made the confident hold vanish. Fix is upstream:
  `plan_holds` never elects a pre-drop section for the confident hold; the
  compiler also guards it. Result: both drops get their pre-drop hold AND the
  confident hold survives in a valid calm section (2:09).
- **P40 shake-caps-effects.** treatment.py now measures median library stability;
  when < 0.5 (handheld-leaning) it halves every section's effect budget so shake
  and treatment don't compound into mush, and TREATMENT.md says so. On the stable
  LV film the cap doesn't fire (median stability well above 0.5), as intended.

## reinvention branch — R3 structure synthesis / no-drop degrade path ✅
The robustness centerpiece (spec Gen 10 R3, Gen 11 S3): a song with no drop
(ambient / lo-fi) must degrade into a coherent "carried by color and patience"
edit, not confidently fake a peak. Before this, `detect_structure` ALWAYS tagged
the hottest 4-beat run as a `drop` — a flat track got a fake drop.
- **analyze_audio.py — confidence gate.** After segmentation, measure the drop's
  *prominence* = (peak_energy − median_energy)/peak. A real drop stands clearly
  above the song (Easy,Easy = 0.50); below DROP_PROMINENCE (0.18, and requiring a
  sustained ≥4-beat peak) there is no drop. The analysis JSON now carries a
  top-level `structure {synthesized, confidence, has_drop, note}`.
- **Pseudo-structure (R3).** When not confident: elect the most intense ~25% of
  segments as `peak` (pseudo-drop-equivalents the grammar re-anchors P10/P11 onto)
  and the calmest as `floor`; the color arc still travels across the rest.
- **treatment.py adapts.** Strategy text leads with the honest R3 line; `peak`
  cuts at 4 beats not 2 (cut floor rises); effect budgets collapse to ≈0; the
  confident hold (P31) becomes mandatory ×2 (a primary form-carrier); heroes
  detonate on pseudo-peaks; pre-drop holds re-anchor before pseudo-peaks.
- **compile_treatment.py** treats `peak` like `drop` for pre-drop-hold anchoring
  and honours multiple confident-hold sections.
- **Verified on a synthesized 80s ambient track** (drone + faint 120bpm ticks,
  flat energy): correctly flagged SYNTHESIZED (confidence 0.072); treatment
  announced "No drop detected — carried by color and patience"; compiled to **34
  slow cuts** (vs 124 on the drop track — floor rose), **effects ≈ 0** (1 slow on
  the pre-drop hold), contiguous & beat-aligned (max_gap 0), climax #34 on the
  pseudo-peak, confident hold in the floor section. A 20s window rendered to valid
  360p video (frames well-exposed, brightness 160/131). Regression: Easy,Easy
  still detects its drop (confidence 0.50) — real edit byte-identical to before.

## reinvention branch — P42 diff-as-consent (treatment_diff.py + steer.py) ✅
The spec's consent mechanism (P42, S4): a global redirect must show its Treatment
diff BEFORE it spends a render — non-optional.
- **Refactor first:** pulled the compiler's amendment logic into a shared
  `amend_treatment(T, op, shots)` so a re-render and its consent diff are computed
  the exact same way (one source of truth). Compiler._amend now calls it;
  verified the ledger flow is unchanged (smear+glitch restyle still re-dresses,
  climax prompt still resolves).
- **treatment_diff.py:** deep-copies the base Treatment, applies the ledger's
  prompt-amendments, prints the human-readable changed lines — texture families
  (P22), per-section grade (P20) and effect budget (P29), climax hero (P7/P11).
  Pins/bans are local overrides, summarised not diffed. Also does
  `--to other_treatment.json` for restyle diffs; "no Treatment fields change"
  when nothing moves.
- **steer.py** now shows the cumulative P42 diff automatically the moment a prompt
  is recorded — consent is felt at prompt time, not discovered after a render.
- **Verified:** "less glitch in the verses, black and white verses" prints exactly
  the grade cool/bleach→mono and budget 12%→6% / 15%→8% deltas on the affected
  sections and nothing else; a climax prompt resolving to the already-chosen hero
  shows no climax change; bans surface as a count.

## reinvention branch — Taste Profile: always-scope + R5 promotions (steer.py + compile_treatment.py) ✅
The third state layer of Pillar 2 (spec Gen 13 §4, R5): standing preferences that
persist across projects, expressed as the same amendments/bans, applied UNDER the
per-project ledger (precedence pins > prompts(video) > Treatment > profile).
- **Two stores.** `--scope always` routes an override to **profile.json** (the
  curated, cross-project Taste Profile); cut/section/video scopes stay in the
  per-project **ledger.json**. steer.py picks the store by scope.
- **compile_treatment.py --profile** applies the profile FIRST as the weak base,
  then the ledger on top, so a video-scope prompt overrides a standing preference
  on the same field. Verified: an always-scope "no flash" removed all 5 flash
  cuts from the base edit.
- **R5 promotions, batched at next-project start, never mid-flow.** `steer.py
  promote` tallies this project's video/section-scope fixes against past projects
  (persisted `tally` in the profile); when the same fix recurs 3× it proposes
  "you've made this 3+ projects running — make it standing?", and `--accept` adds
  it. `profile --review` prints the "before we begin — N standing preferences"
  view. Verified end-to-end: a verse effect-cut tallied 1→2→3 across three runs,
  proposed at 3, accepted into the profile, then shown by --review.
- **Also:** steer.py `list`/`ban` now print human-readable op descriptions
  (describe_op) instead of raw dicts.

## reinvention branch — F1 reference resolution + pin robustness (resolve.py + compile_treatment.py) ✅
"Fuzzy reference is a conversation, never a coin flip" (spec F1, S1): an owner
says "the runway shot", not "shot #112".
- **resolve.py** parses an NL reference into soft constraints (content bucket,
  face presence, motion, brightness, film position early/mid/late, hero) and
  scores every footage-model shot. A clear winner resolves silently; several
  plausible shots are **ambiguous** → it writes a labelled **contact sheet**
  (3 frames per candidate, #index/time/bucket/HERO) and asks "this one?". The
  owner answers with `--pick N`; the resolution is remembered in the ledger's
  `resolutions` map so the same phrase resolves silently next time. `--pick`
  can chain straight into a pin (`--pin --moment --at T`) — the whole S1 flow
  "hold the runway shot" in one line.
- **Verified:** "the runway shot" → 4 walking-model candidates → contact sheet
  (visually confirmed: all runway frames, one HERO-tagged); pick #92 recorded;
  re-asking resolved silently; the chained moment-lock landed on shot #92.
- **Pin-by-timeline robustness (fixes a flagged fragility).** The compiler
  matched pins by exact slot-boundary (±0.30s), so a pin between boundaries was
  silently dropped. Now a pin matches the slot that CONTAINS its moment
  (t0 ≤ at < t1) — a pin at 130s pins whatever plays at 130s — and any pin
  outside the timeline prints a WARNING instead of vanishing. Re-verified S5:
  a snapshotted moment-lock's cut content stays byte-identical across a restyle
  that re-dressed 70/124 cuts (only its provenance `why` changes to "MOMENT-LOCK").

## reinvention branch — core-loop orchestrator + section preview + why surface (reinvent.py, why.py) ✅
The glue that makes the whole spec Gen-13 §1 loop one command, and the two
surfaces the spec calls for.
- **reinvent.py** chains the reinvention pipeline end to end — analyze_audio →
  analyze_video (scenes) → footage_model (§2) → footage_report (R4) → treatment →
  compile_treatment(--ledger/--profile) → render — each expensive stage cached
  (skips if its artifact exists unless --force). Pillar 2 threads through: at
  project start it prints the **R5 standing-preferences review**; before a global
  re-render it prints the **P42 Treatment diff** (consent). Fast loops:
  `--from-treatment` skips analysis+treatment and just recompiles overrides +
  renders; `--section N` re-previews only that section (maps it to a render
  window — "watch that section, not the whole film", the Instrument's stolen
  correction loop); `--window A B` for an arbitrary range.
- **why.py** is the R1 provenance surface: `why.py` prints one plain-words line
  of provenance per cut; `why.py --at 184` answers "why does 3:04 look like
  this?" for a single moment; `--kind detonation` filters to the structural cuts.
  The precedence law becomes a label to read, not a rule to memorize.
- **Verified end-to-end** on the test pair via `--from-treatment` with a ledger
  ("black and white verses") + profile ("never thermal"): the R5 review printed
  the standing pref, the P42 diff showed the four cool/bleach→mono verse changes,
  compile applied profile-under-ledger (thermal banned, verses mono), a 13s
  window rendered clean; the full (non-fast) path re-ran report+treatment+compile
  +render with cached analysis; `--section 11` mapped to 184–203s and rendered;
  `why --at`/`--kind` read provenance; the climax frame is a face-forward
  performance shot (#34) in the marble set — the hero economy materialised.

## reinvention branch — second real-world pair + steering session (song2/video2) ✅
First fully-steered edit on brand-new assets (song2.mp3 1:59 + video2.mp4
1572x1080, a dark BLKN performance video; thin 1.4x footage ratio).
- **Adaptive reads confirmed:** strategy flipped to `presence` (59% faces),
  families to {mono_smear, bloom} (shaky footage -> P40), no bookend claimed
  (none exists), 17/83 shots junked. Whole loop raw-assets->film in 6m20s.
- **Owner steering session (3 prompts + 3 bans):** "colored not B&W" -> new
  `keep_color` amend (remaps desaturating grades mono->warm/bleach->cool across
  the arc, drops the B&W smear family) + wobble ban; "more effects on the drop"
  -> drop budget x1.4; "only him/her/both" -> new `people_only` amend (fills
  restricted to performance/action buckets). Letter-card shots (#0 #1 #82)
  found via cluster+dark-text signature, confirmed on a contact sheet (F1
  dialogue), banned. Result: banned shots absent, saturation x5 (2.5->12.5),
  open/climax land on people. P42 diff shown before each re-render.
- **Bug found & fixed — ban precedence in reserved slots:** confident/pre-drop
  holds picked from Treatment-named candidates without checking bans; and the
  `_not_banned` "never empty" fallback quietly un-banned when the ONLY
  qualifying shot was banned (here: the only >=8s stable shot WAS the title
  card). Fix: reserved-slot pickers filter bans first and RELAX quality bars
  (stability, then length) rather than violate a ban — a ban is the owner's
  word; hold quality is only the grammar's.
- **Parser fix:** "black and white" negation — "don't want B&W / colored" now
  parses as keep_color instead of a mono request.

## reinvention branch — word-level lyric sync (lyrics + cutpoints op) ✅
Owner asked for syllable cuts on "Miris mandarine" (mi long / ris blink /
manda / rina). New capability chain:
- **Lyric location:** faster-whisper (small, int8, sr) with word_timestamps on
  song2.mp3 -> 143 words with times (lyrics_words.json); found "Miris" 47.58-
  48.30 / "mandarine" 48.30-48.98 (lang prob 1.00). Syllable boundaries snapped
  to librosa vocal onsets, chosen to shape the requested rhythm: 0.70s / 0.14s
  (3-frame blink) / 0.33s / 0.33s — every cut on a real onset, first cut lands
  just before the 'M' (P13 anticipatory).
- **New ledger op `cutpoints`** (steer.py `cuts --times ... --note ...`): owner
  cut times that REPLACE the beat grid inside their region — edge fill slots
  truncate, interior beat boundaries drop, exactly N word_sync slots insert
  (clean cuts, distinct fill-picked people shots, provenance cites the note).
  First attempt ADDED to the grid (5 slots — a beat boundary survived inside
  "mi"); fixed to replacement semantics. Precedence extended: owner's grid >
  beat grid, but the region edges still land back on the beat grid.
- Verified in edl: exactly 4 word_sync slots, 4 distinct shots, timeline
  contiguous. Also fixed steer.py `cuts` branch store loading (profile-refactor
  regression: unbound `led`).
Renders: out_song2_v3.mp4. Note: whisper transcript is a new analysis surface
(lyrics_words.json) — future prompts can reference lyrics by text.

## reinvention branch — held-scene op (cutpoints + shot/in-point overrides) ✅
Owner request (in Serbian): the girl close-up starting ~1:06 must hold uncut
until the SECOND "rounded synth" beep. Located the synth by spectral signature
(592->937 Hz sustained motif at 68.9s and repeating at 72.54s — identical
fingerprint), confirmed the scene is shot #2 via frame check. `cutpoints` op
extended with optional per-sub-slot `shots` / `in_points` overrides: the owner
can now name WHICH shot fills their cut grid and from which source in-point.
Result: one 5.57s held slot (66.97->72.54) on shot #2 with its original
in-point, out-cut landing exactly on the second synth (already a beat-grid
boundary); miris-mandarine word-sync untouched. out_song2_v4.mp4.

## reinvention branch — chorus moment: flash + beat-flicker (effects override) ✅
Owner picked "nightclub" for the main drop ("Karmin i benzin, ukus ove noći",
81.8-85.0s). `cutpoints` extended with per-sub-slot `effects` override, and
CONSUMABLE kinds now include `detonation` (owner's grid may replace a planned
detonation; inviolable holds stay protected). The moment: the drop-frame shot
(#25, 3.1s source — covers the whole line) plays flash (81.804-82.268, one
beat, white blast on "KAR-") then continues the SAME take under beat-flicker
to 85.008 (out-cut on the beat right after "noći"). Whisper words + beat grid
agreed within one frame (Karmin @81.76 vs downbeat @81.804). in-point clamp
gave a 0.08s splice overlap — invisible under the flash transition.
out_song2_v5.mp4. Note: fills after a consumed region reshuffle (RNG stream);
authored moments are exact.

## reinvention branch — silent outro (lip-motion scan -> voice-over ending) ✅
Owner: music dies at the end but the voice continues, and the on-screen ending
showed moving lips — wanted one unbroken scene where nobody talks. Honest call:
freezing lips on talking footage = generative-AI territory, out of scope; the
film answer is a voice-over hold on genuinely silent footage.
- **New perceptual probe — lip motion:** YuNet mouth-corner landmarks -> mouth
  crop per sampled frame -> median inter-frame diff = lip-stillness score.
  Verdict on the old ending (shot #48): motion 43-51 across the WHOLE 15s take,
  no quiet window exists. Library scan ranked shot #12 4x stiller (11.9) than
  anything else usable.
- Ending rebuilt via cutpoints override: shot #12 (the two of them, her lips
  closed, his face out of frame — nobody visibly talking) held 111.41->118.56
  in 0.5x slow-mo (4.1s source covers 7.15s timeline). out_song2_v6.mp4.
Lip-stillness belongs in footage_model as a first-class per-shot feature
(future: "talking" flag would also improve voice-over and B-roll picks).

## reinvention branch — outro voice-over: silent-lips hold (lip-motion scan) ✅
Owner: "music stops but he still talks — same scene, lips not moving." The
film answer (no generative lip-editing in this pipeline): hold footage where
nobody talks, so the voice reads as voice-over.
- **Lip-motion scanner**: YuNet mouth-corner landmarks -> aligned mouth crops
  across sampled frames -> temporal mean-abs-diff per shot. Findings: the
  embrace hero #48 is lip-busy (45 — singing league), shot #12 is the stillest
  by 2x (14). Beat death located at ~106s (bass-band collapse); voice continues
  to ~111, pad tail to 118.56.
- **Continuous-take discovery**: #12 (34.56-38.64) and #13 (38.64-40.16) are
  one camera take the scene detector over-split — verified frame-by-frame
  across the boundary. Owner in-points may now legally cross shot boundaries:
  with `in_override` the compiler trusts the owner and clamps to the SOURCE
  VIDEO (not the shot), keeping the RNG stream aligned via a dummy draw.
- **The moment**: one 10.84s word_sync slot (107.717 -> 118.561, starts on the
  beat after the music dies) — shot #12+#13 span at 0.5x slow (src 34.60-40.02),
  ending the film on an unbroken slow-motion scene while the spoken outro
  plays. Verified: same scene at 108.3/111.5/114.8/118.2, splice invisible.
out_song2_v6.mp4.

## reinvention-gen branch — GEN-AI experiment: silent whisper scene ✅
First generative-AI shot in the pipeline, isolated on its own branch.
- **Scene ID:** the whisper scene found via face-count/scale candidates + visual
  confirm — shots #17/#18 are the same whisper sequence (two angles); #18 is in
  the cut at 44.30-46.14s.
- **Generation:** extracted a full-res frame (43.4s), uploaded to Higgsfield,
  image-to-video via kling3_0_turbo (3s, 720p, 4.5 credits of 100): "lips
  closed, not speaking, subtle breathing, faint sway". Result kept the scene's
  identity (styling, room, even the source watermark), aspect auto-matched the
  start frame (1156x796), mouth closed throughout — verified on frames.
- **Splice:** render.py now honours per-cut `source_file` (external/generated
  clips as first-class EDL citizens; start_in_source relative to that file).
  Injected into the 44.304 slot by hand-editing edl.json (the EDL contract),
  same grade (cool) applied by the pipeline for consistency. out_song2_gen.mp4.
- **Honest caveats:** (1) generated assets are FILES, not re-derivable — the
  EDL references gen_whisper.mp4 (md5 in repo log); regeneration would produce
  a different clip; (2) manual EDL injection — a `gen` ledger op (prompt +
  model + slot) would make this reproducible-by-reference; (3) this was the
  favourable case (near-still intimate two-shot); talking-head lip-sync removal
  on moving shots remains the hard version.

## reinvention-gen — second gen swap: her camera-gaze, mouth closed ✅
Same recipe as the whisper scene, now routine: slot at 38.73s (shot #52 — she
opens her mouth mid-word at ~39.8s) -> scanned the source take for a
closed-mouth camera-facing frame (113.2s), animated it via kling3_0_turbo
("seductive gaze, lips closed, subtle sway"; declined the suggested IN THE DARK
preset — literal generation preserves scene identity), spliced via source_file
with the slot's existing flash+cool treatment. Scene identity held (set
dressing intact). 4.5 credits (9 total spent, 91 left).
gen_girl.mp4 md5 e3d76d81..., out_song2_gen.mp4 md5 a3f14241...

## reinvention-gen — third gen swap: pre-drop camera gaze ✅
Owner: in the slow-mo pre-drop scene (her lying by the phone, 78.1-81.8s), she
should slowly lift her gaze into the camera right before the drop. (Owner
corrected my dark-frame misread — no "him" in this scene, just her + phone.)
Split the pre-drop hold at the beat 79.947: original slow hold continues to
there, then a gen sub-slot (kling3_0_turbo from the take's own frame at src
148.0) plays her turning her head and locking eyes with the lens — timed so
the gaze lands ~0.5s before the KARMIN flash. Played at 1.0x (the clip was
prompted dreamy-slow), warm grade. Scene identity held (phone, room, even the
background shadow). 4.5 credits (13.5 total, 86.5 left).
gen_bed.mp4 md5 339912a5..., out_song2_gen.mp4 md5 86f5a260...

## reinvention-gen — stitch fix on the pre-drop gaze (owner QC) ✅
Owner caught a pose jump at the hold->gen splice: the gen sub-slot started at
src 0.7s (to land the gaze earlier), skipping the arms-coming-down movement —
original ended arms-up, gen entered arms-down. Fix: the hold now ends EXACTLY
on the gen seed frame (src 148.0; hold src re-derived at 0.5x back from it),
splice moved a beat earlier (79.483), gen plays from frame 0 — so the pose is
continuous and the arm-lowering happens on camera. Gaze lands ~2.0s in, ~0.3s
before the drop. Lesson recorded: when splicing a generated continuation, the
handoff frame must be the seed frame — never trim the gen head for timing;
move the splice instead. out_song2_gen.mp4 md5 68cda12a...
