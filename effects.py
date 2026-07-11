#!/usr/bin/env python3
"""Oxblood v1 — effects library.

Single source of truth for the effect vocabulary, shared by the sequencer
(which decides *which* effect a slot gets and therefore how much source it
needs) and the renderer (which turns an effect into an ffmpeg filter chain).

An EDL entry carries two independent fields:
  - effect : a structural / motion effect  (cut, fast, slow, reverse,
             zoom_in, flash, stutter, freeze)
  - grade  : an optional colour look       (none, punch, bw, warm, cool,
             sepia, mono, bleach)
and, for the Cover Story mode, an optional `text` caption drawn in Playfair.

Design notes that keep the render exact & robust:
  - SOURCE_FACTOR tells how many seconds of source a D-second slot needs
    (fast plays 2x so needs 2*D; slow plays 0.5x so needs 0.5*D; etc.).
  - Effects that buffer the whole input (reverse) or a window (stutter, freeze)
    MUST have their input length-bounded with -t, else ffmpeg would buffer the
    rest of the film. BOUNDED lists them; the renderer passes -t for those only.
  - Every chain ends with `tpad=stop=6:stop_mode=clone` and the renderer caps
    output with `-frames:v N`. tpad tops up any 1-frame shortfall (from
    rounding on bounded effects) by cloning the last frame; -frames:v caps the
    result to exactly N. Unbounded effects never reach EOF before the cap, so
    tpad is a harmless no-op for them. Net: every segment is exactly N frames,
    so cuts stay locked to the beat with zero drift.
"""
import os
import random

W, H = 640, 360
REF_H = 360           # baseline height the pixel-based effect params are tuned for

# bundled editorial serif for Cover Story captions (cross-platform: shipped,
# not a system-font dependency)
FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "assets", "PlayfairDisplay.ttf")

# how many seconds of source a D-second slot consumes, per effect
SOURCE_FACTOR = {
    "cut": 1.0,
    "fast": 2.0,
    "slow": 0.5,
    "reverse": 1.0,
    "zoom_in": 1.0,
    "flash": 1.0,
    "stutter": 0.6,   # a short snippet, looped to fill the slot
    "freeze": 0.1,    # (Cover Story) grab a frame and hold it for the slot
    "flicker": 1.0,      # beat-locked strobe: light on/off (dims, not black)
    "flicker_wild": 1.0, # irregular, hand-switched faulty-light flicker
    "wobble": 1.0,       # "3am noir": slow-shutter motion smear + dark B&W
    "wobble_soft": 1.0,  #   lighter smear / less crush
    "wobble_heavy": 1.0, #   heavy smear / darker crush
    "wobble_color": 1.0,       # same woozy smear but KEEPS the footage's colour
    "wobble_color_soft": 1.0,
    "wobble_color_heavy": 1.0,
    "ripple": 1.0,       # water: clean traveling-wave ripple (sine displace)
    "liquid": 1.0,       # water: soft organic refraction (perlin displace)
    "shatter": 1.0,      # water: heavy liquid break-up (perlin displace)
    "echo": 1.0,         # luminous ghost trails (lagfun)
    "prism": 1.0,        # chromatic-aberration colour split (rgbashift)
    "thermal": 1.0,      # false-colour heat map (pseudocolor)
    "neon": 1.0,         # glowing edge outlines (edgedetect colormix)
    "mirror": 1.0,       # kaleidoscope: 4-fold symmetry
    "bloom": 1.0,        # dreamy highlight glow
}

# effects whose ffmpeg filter buffers input -> must bound input with -t
BOUNDED = {"reverse", "stutter", "freeze"}

EFFECTS = list(SOURCE_FACTOR.keys())

# colour looks (resolution-independent; applied after scaling)
GRADES = {
    "none": None,
    "punch": "eq=contrast=1.16:saturation=1.5:brightness=0.02",
    "bw": "hue=s=0,eq=contrast=1.12",
    "warm": "colorbalance=rm=0.10:gm=0.03:bm=-0.10,eq=saturation=1.06",
    "cool": "colorbalance=rm=-0.09:gm=0.0:bm=0.12",
    "sepia": ("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0"
              ":.272:.534:.131"),
    # editorial looks (Cover Story)
    "mono": "hue=s=0,eq=contrast=1.32:brightness=-0.02",   # high-contrast B&W
    "bleach": ("eq=saturation=0.36:contrast=1.26:brightness=0.02,"
               "colorbalance=rm=-0.03:bm=0.05"),           # bleach-bypass, cold
}
GRADE_NAMES = list(GRADES.keys())

# wobble variants: name -> (tmix frames, curve points). More frames = more
# motion smear; a harder/darker curve = moodier. Used to vary the look across a
# whole-video "wobble" pass so it breathes instead of sitting at one setting.
WOBBLE = {
    # name: (tmix frames, look-filter chain applied after the smear)
    "wobble_soft":  (3, "hue=s=0,curves=all='0/0 0.35/0.18 0.75/0.90 1/1'"),
    "wobble":       (5, "hue=s=0,curves=all='0/0 0.30/0.07 0.72/0.97 1/1'"),
    "wobble_heavy": (8, "hue=s=0,curves=all='0/0 0.40/0.04 0.82/0.99 1/1'"),
    # colour-preserving smear: keep the footage's colour, just the woozy trails
    # (tmix averaging desaturates a touch, so nudge saturation back up)
    "wobble_color_soft":  (3, "eq=saturation=1.10"),
    "wobble_color":       (5, "eq=saturation=1.12:contrast=1.05"),
    "wobble_color_heavy": (8, "eq=saturation=1.16:contrast=1.08"),
}

# water-distortion family (a displacement WARP, not a blur). Each needs a
# -filter_complex because it feeds `displace` two generated map inputs.
RIPPLE = {
    "ripple":  {"type": "sine",   "amp": 9},        # clean traveling waves
    "liquid":  {"type": "perlin", "contrast": 0.8}, # soft organic refraction
    "shatter": {"type": "perlin", "contrast": 1.3}, # heavy liquid break-up
}

# effects that supply their own colour and should ignore the `grade` field
NO_GRADE = set(WOBBLE) | {"thermal", "neon"}


def source_factor(effect):
    return SOURCE_FACTOR.get(effect, 1.0)


def is_bounded(effect):
    return effect in BOUNDED


def is_complex(effect):
    """These effects need a -filter_complex (extra generated inputs, or a
    split/merge graph), not a simple one-in/one-out -vf chain."""
    return effect in RIPPLE or effect in ("mirror", "bloom")


def _drawtext(text, h):
    """One editorial caption in bundled Playfair, lower-left, fading in.
    Sizes scale with the render height so captions read the same at any res."""
    s = h / REF_H
    fs, x, yo, sh = round(26 * s), round(36 * s), round(54 * s), max(1, round(s))
    return (f"drawtext=fontfile='{FONT}':text='{text}'"
            f":fontcolor=white:fontsize={fs}:x={x}:y=h-{yo}"
            f":shadowcolor=black@0.4:shadowx={sh}:shadowy={sh}"
            ":alpha='min(1,max(0,(t-0.12)/0.3))'")


# how dark the "light off" state gets: black-overlay opacity (0.62 -> ~38% left)
FLICKER_ALPHA = 0.62


def _flicker_enable(nframes, wild):
    """Timeline 'enable' expr choosing which frames are dimmed ('light off')."""
    if not wild:
        return "lt(mod(n,6),2)"          # dark 2 of every 6 frames, on the beat
    # irregular: seeded by segment length so it's reproducible but uneven
    rng = random.Random((nframes * 2654435761) & 0xffffffff)
    terms, n = [], rng.randint(1, 5)     # short bright lead-in
    while n < nframes:
        dark = rng.randint(1, 5)         # dark burst 1-5 frames
        a, b = n, min(n + dark - 1, nframes - 1)
        terms.append(f"between(n,{a},{b})")
        n = b + 1 + rng.randint(2, 10)   # varied bright gap 2-10 frames
    return "+".join(terms) if terms else "lt(mod(n,6),2)"


def _flicker_box(nframes, wild):
    """A full-frame black box toggled on/off = the light switching."""
    return (f"drawbox=x=0:y=0:w=iw:h=ih:t=fill:color=black@{FLICKER_ALPHA}"
            f":enable='{_flicker_enable(nframes, wild)}'")


def video_filter(effect, grade, nframes, fps, w=W, h=H, text=None):
    """Build the ffmpeg -vf chain for one segment."""
    parts = []
    s = h / REF_H     # scale pixel-based params to the render resolution

    # --- motion / structural head ---
    if effect == "fast":
        parts.append("setpts=PTS/2.0")
    elif effect == "slow":
        parts.append("setpts=PTS*2.0")
    elif effect == "reverse":
        parts.append("reverse")
    elif effect == "flash":
        # fade in FROM white over the first 0.12s = a beat-hit accent
        parts.append("fade=t=in:st=0:d=0.12:color=white")

    # --- normalise geometry (zoom_in produces w×h itself) ---
    if effect == "zoom_in":
        # upscale first so the punch-in doesn't get soft, then animate zoom
        parts.append(f"scale={w * 2}:{h * 2}")
        parts.append(
            f"zoompan=z='min(zoom+0.0016,1.4)':d=1"
            f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}")
    else:
        parts.append(f"scale={w}:{h}:force_original_aspect_ratio=disable")
    parts.append("setsar=1")

    # --- stutter: loop a short buffered snippet to fill the slot ---
    if effect == "stutter":
        snip = max(1, round(nframes / 2))
        parts.append(f"loop=loop=3:size={snip}:start=0")

    # --- freeze: hold a single frame for the whole slot (Cover Story) ---
    if effect == "freeze":
        parts.append("loop=loop=-1:size=1:start=0")

    # --- wobble: the "3am noir" look in ONE effect — a slow-shutter motion
    #     smear (tmix frame-averaging = woozy trails) plus a dark, crushed
    #     high-contrast black & white. Self-contained: ignores `grade`.
    #     Variants (soft/medium/heavy) vary the smear amount and darkness. ---
    if effect in WOBBLE:
        frames, look = WOBBLE[effect]
        parts.append(f"tmix=frames={frames}")                 # woozy trails
        parts.append(look)                                    # colour treatment

    # --- aesthetic one-filter looks ---
    if effect == "echo":
        parts.append("lagfun=decay=0.95")                    # luminous trails
    elif effect == "prism":
        sh = max(1, round(8 * s))
        parts.append(f"rgbashift=rh=-{sh}:bh={sh}")          # chromatic aberration
    elif effect == "thermal":
        parts.append("pseudocolor=preset=magma")             # false-colour heat
    elif effect == "neon":
        # white wireframe edges -> tint cyan -> soft glow (edges on black)
        parts.append("edgedetect=mode=wires:low=0.1:high=0.35")
        parts.append("format=gbrp")
        parts.append("lutrgb=r=0")
        parts.append(f"gblur=sigma={0.8 * s:.2f}")

    # --- colour grade (skipped for self-contained / self-coloured looks) ---
    g = GRADES.get(grade)
    if g and effect not in NO_GRADE:
        parts.append(g)

    # --- flicker: rapid "light switching off". A semi-transparent black box is
    #     toggled on/off so the picture dims to ~40% and snaps back — a dimming,
    #     not a cut to black. 'flicker' is beat-locked; 'flicker_wild' is an
    #     irregular, hand-switched faulty-light rhythm. ---
    if effect in ("flicker", "flicker_wild"):
        parts.append(_flicker_box(nframes, wild=(effect == "flicker_wild")))

    # --- editorial caption (Cover Story): drawn after the grade so the type
    #     stays clean white over the graded image ---
    if text:
        parts.append(_drawtext(text, h))

    # --- output normalisation + exact-frame guard ---
    parts.append("format=yuv420p")
    parts.append(f"fps={fps}")
    parts.append("tpad=stop=6:stop_mode=clone")
    return ",".join(parts)


def input_args(effect, src_start, src_len, source):
    """ffmpeg input args. Bound buffering effects with -t; leave others open
    so -frames:v can cap them exactly (no cumulative drift)."""
    if is_bounded(effect):
        return ["-ss", f"{src_start:.4f}", "-t", f"{src_len:.4f}", "-i", source]
    return ["-ss", f"{src_start:.4f}", "-i", source]


def _sine_maps(amp, w, h, fps, s=1.0):
    """Two traveling-wave displacement maps (grey 128 = no shift). Amplitude and
    wavelength both scale with s so the ripple looks the same at any res."""
    A, a2 = round(amp * s), round(amp * s * 0.4)
    xm = f"128+{A}*sin((Y/{16*s:.2f})+T*2.6)+{a2}*sin((X/{7*s:.2f})-T*3.3)"
    ym = f"128+{A}*sin((X/{18*s:.2f})-T*2.2)+{a2}*sin((Y/{9*s:.2f})+T*2.9)"
    base = f"color=c=gray:s={w}x{h}:r={fps},format=rgb24"
    return (f"{base},geq=r='{xm}':g='{xm}':b='{xm}'[xm];"
            f"{base},geq=r='{ym}':g='{ym}':b='{ym}'[ym];")


def _perlin_maps(contrast, w, h, fps, s=1.0):
    """Two animated Perlin-noise displacement maps (organic liquid warp).
    contrast (=displacement amplitude) scales with s; xscale inversely so the
    liquid feature size stays proportional to the frame."""
    xs = 2.5 / s
    p = (f"perlin=size={w}x{h}:rate={fps}:octaves=4:persistence=0.6"
         f":xscale={xs:.3f}:yscale={xs:.3f}:tscale=0.9")
    c = contrast * s
    return (f"{p}:seed=7,format=rgb24,eq=contrast={c:.3f}[xm];"
            f"{p}:seed=31,format=rgb24,eq=contrast={c:.3f}[ym];")


def _complex_tail(grade, fps, text, h):
    """The shared grade/caption + format/fps/tpad frame-exact tail."""
    tail = []
    g = GRADES.get(grade)
    if g:
        tail.append(g)
    if text:
        tail.append(_drawtext(text, h))
    tail += ["format=yuv420p", f"fps={fps}", "tpad=stop=6:stop_mode=clone"]
    return ",".join(tail)


def complex_filtergraph(effect, grade, nframes, fps, w=W, h=H, text=None):
    """Full -filter_complex producing [out] for effects that need extra inputs
    or a split/merge graph. Shares the same frame-exact tail as the -vf path."""
    s = h / REF_H
    base = (f"[0:v]scale={w}:{h}:force_original_aspect_ratio=disable,setsar=1,"
            f"format=rgb24")
    tail = _complex_tail(grade, fps, text, h)

    if effect in RIPPLE:  # water distortion: displace source by two generated maps
        spec = RIPPLE[effect]
        maps = (_sine_maps(spec["amp"], w, h, fps, s) if spec["type"] == "sine"
                else _perlin_maps(spec["contrast"], w, h, fps, s))
        return f"{base}[base];{maps}[base][xm][ym]displace=edge=mirror,{tail}[out]"

    if effect == "mirror":  # 4-fold kaleidoscope symmetry (resolution-independent)
        return (f"{base},crop=iw/2:ih:0:0,split[l][r];[r]hflip[rf];"
                f"[l][rf]hstack=2,crop=iw:ih/2:0:0,split[t][b];[b]vflip[bf];"
                f"[t][bf]vstack=2,{tail}[out]")

    if effect == "bloom":  # dreamy glow: screen-blend blurred highlights over
        #   base. Planar gbrp — packed rgb24 through `blend` has a channel bug.
        return (f"{base},format=gbrp,split[base][hi];"
                f"[hi]curves=all='0/0 0.5/0 0.85/0.75 1/1',gblur=sigma={16*s:.1f}[glow];"
                f"[base][glow]blend=all_mode=screen:all_opacity=0.7,{tail}[out]")

    raise ValueError(f"no complex graph for effect {effect!r}")
