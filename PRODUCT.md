# OXBLOOD
### Automatic music-video editor — give it a song and raw footage, get back a cut that feels made on purpose.

## What it is
Oxblood is a tool that edits music videos automatically. You hand it two things — a song and a source video (raw footage, a fashion film, phone clips) — and it produces a finished music video: cut precisely on the beat, paced to the song's structure, and styled with cinematic effects. No timeline, no editing software, no manual work.

## What makes it different
**It listens before it cuts.** Oxblood doesn't just detect beats — it reads the *structure* of the song: where the intro is, where tension builds, where the drop hits, where it breathes. The edit responds the way a human editor would:

- **Quiet intro** → long, dreamy shots, soft glow, slow motion
- **Build-up** → cuts accelerate as the tension rises
- **The drop** → rapid-fire cutting (3× denser), glitch effects, punchy color
- **Breakdown** → everything calms down again

Every cut lands within one frame of a musical beat — verified, not approximated.

## Signature styles ("modes")
One command switches the entire personality of the edit:

- **Needle Drop** — high-energy: beat-locked cuts, speed ramps, zoom punch-ins, stutters
- **Cover Story** — fashion editorial: high-contrast mono, held poses, serif captions (N°01…) like a living magazine
- **Wobble** — dreamlike noir: slow-shutter motion smear in crushed B&W (or a color-preserving version)
- **Auto** — the intelligent default: deploys the full effect palette by song section

## The effect library (~25 and growing)
Beat-locked light flickers, water-ripple distortions ("liquid", "shatter"), ghost trails, chromatic prism splits, kaleidoscope mirrors, thermal false-color, neon edge glow, dreamy bloom, freeze poses, film grades — all frame-exact so effects never break beat sync. Several were reverse-engineered from reference clips: show it a look, and that look becomes a named, reusable effect.

## Built like a tool, not a toy
- **Any song** — tempo, beats, and structure detected automatically (tested 117–136 BPM)
- **Full resolution** — renders at source quality (1080p+), with fast low-res previews for iteration
- **Human-editable** — every edit decision is written to a plain, readable cut list (JSON) before rendering; you can change any single cut by hand and re-render
- **Reproducible** — same inputs + same seed = the exact same video; change one rule and everything else stays identical
- **Standard stack** — Python + ffmpeg, runs on a laptop, no cloud or GPU required

## Status
Working prototype. Produces complete, watchable music videos end-to-end today; effect palette, styles, and edit intelligence under active development.
