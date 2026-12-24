# Landing-page background video: Google Flow prompts

Five connected 8-second clips (about 40 s) that loop seamlessly behind the landing-page hero.

## Prompt files

Each file below holds only the text to paste into Flow, with the style anchor already included:

| Stage | File | Start frame |
|---|---|---|
| 1 | `flow-prompts/stage-1-raw-data.txt` | none (text to video) |
| 2 | `flow-prompts/stage-2-structured.txt` | last frame of clip 1 |
| 3 | `flow-prompts/stage-3-analysis-forecast.txt` | last frame of clip 2 |
| 4 | `flow-prompts/stage-4-agents.txt` | last frame of clip 3 |
| 5 | `flow-prompts/stage-5-system-loop.txt` | last frame of clip 4 (end frame: first frame of clip 1) |

Clips and extracted frames go in `media/landing-video/` (not committed to git):
`clip-1.mp4` ... `clip-5.mp4`, `clip-N-last.png`, `clip-1-first.png`.

## How to generate

- Settings: 16:9, 1080p if available, the highest-quality Veo model on your plan.
- Stage 1: text to video.
- Stages 2-5: **Frames to Video**, with the **last frame of the previous clip as the start frame**.
- Stage 5: if your model accepts an end frame, set it to the **first frame of stage 1** for a seamless loop.
- Paste the style anchor, word for word, at the start of every prompt (in place of `[STYLE ANCHOR]`).
- The left third of the frame stays dark and empty for the headline and buttons.
- If a clip comes out wrong, add `slower motion, less clutter, keep the left third empty` and regenerate.

## Style anchor

```
Cinematic abstract 3D motion graphic, one continuous shot. Deep navy-black background (#070B14), luminous electric-cyan and soft-violet light, a single warm amber accent only where noted. Volumetric haze, subtle depth of field, very light digital grain, elegant and premium, calm pacing. Camera performs a slow, steady forward dolly at constant speed throughout. All motion and detail stay in the right two-thirds of the frame; the left third remains dark, soft and empty. No text, no letters, no numbers, no logos, no user interface, no people, no hard cuts. Full-bleed image edge to edge: no border, no frame, no rounded corners, no vignette edges.
```

## Stage 1 (0-8 s): raw data

```
[STYLE ANCHOR] Thousands of tiny glowing cyan and violet particles drift slowly through dark space like dust in a light beam, scattered and unorganised, some faint, some bright, gently twinkling. The camera glides forward through them. Toward the end, the particles begin to lean in one direction, as if pulled by an invisible current toward the centre-right of the frame. Ending frame: particles streaming in soft lines toward a point right of centre.
```

## Stage 2 (8-16 s): the data gets structured

Start frame: last frame of stage 1.

```
[STYLE ANCHOR] Continuing the same shot: the streaming particles flow into a vast floating grid of thin cyan light lines receding into the distance, and snap into neat rows and columns like cells of a luminous table. Each cell glows softly as a particle lands in it; waves of light ripple across the grid as it fills. The camera keeps its slow forward glide, skimming above the grid at a low angle. Ending frame: a fully lit, orderly grid stretching to the horizon on the right side of the frame.
```

## Stage 3 (16-24 s): analysis and forecast

Start frame: last frame of stage 2.

```
[STYLE ANCHOR] Continuing the same shot: sections of the glowing grid rise smoothly upward into translucent glass-like 3D bar columns of different heights, lit from within in cyan and violet. A single bright thread of light traces a flowing line across the tops of the bars and continues past the last bar into a softer, dashed, fading projection ahead, like a forecast. One bar pulses briefly with a warm amber glow, an anomaly, then settles. The camera glides forward alongside the bars. Ending frame: the line of light reaching ahead into the darkness on the right.
```

## Stage 4 (24-32 s): the agents collaborate

Start frame: last frame of stage 3.

```
[STYLE ANCHOR] Continuing the same shot: the dashed line of light gathers into a bright point at its far end and splits into three luminous orbs (one cyan, one violet, one pale white) that orbit around a brighter central core. Thin threads of light connect the orbs to the core and to each other, and small pulses of light travel back and forth along the threads, like messages being exchanged between collaborating minds. Fragments of glowing bar shapes and grid cells float between them. The camera slowly arcs around the group while still drifting forward. Ending frame: the core glowing brightly, the orbs and threads forming a small constellation.
```

## Stage 5 (32-40 s): the whole system, then back to the start

Start frame: last frame of stage 4. End frame (if supported): first frame of stage 1.

```
[STYLE ANCHOR] Continuing the same shot: the camera pulls back smoothly and reveals that the constellation is one part of a vast, softly glowing network of connected nodes shaped like the folds of a brain's cortex, pulsing gently with cyan and violet light. After a calm moment, the whole network collapses inward to a single bright point just right of centre, then bursts outward to the right as a fan-shaped spray of thousands of glowing cyan and violet particles around a soft warm beam of light pointing to the right edge of the frame. Ending frame: a cone of glowing particles and light rays fanning out from a bright point at the centre toward the right edge, the left half of the frame dark and empty.
```

## On the page (Phase 4)

- Export MP4 (H.264) and WebM, about 1080p, under about 8 MB, no audio track.
- `<video autoplay muted loop playsinline poster="...">`.
- Darken the left side with a gradient so the text stays readable.
- Visitors with "reduce motion" turned on see only the poster image.
