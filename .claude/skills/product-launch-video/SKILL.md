---
name: product-launch-video
audience: specialist
description: "Use when producing or revising a product launch, promo, hype or announcement video from real software sessions, CLI/terminal recordings, MCP logs or on-chain transaction receipts. Owns the launch script shape, source-truth checks, beat-locked motion, audible SFX, the scored pre-send gate and the post copy. Defer general footage finishing to video-post-production."
---

# Product Launch Video

Make the product's breadth and composability obvious through real execution.
Aim for a strong first cut and one focused revision; this is a workflow target,
not a promise of acceptance. Operator words outrank reviewer taste or scores.
Use video-post-production for general finishing rather than duplicating it here.

## 1. Brief: lock the story and the reference

- Record the audience, product, duration, aspect ratio, CTA, output location,
  approved source pool, and operator's exact creative instructions in the brief.
  Do not extend duration or create extra variants without authorization.
- Select a reference the operator actually likes. Watch it and record timestamped
  observations of camera travel, rhythm, layout variety, sound, and ending.
- Default to a music-only cut: music, timed SFX, and on-screen copy, without VO.
  Preserve any existing voice recipe as an optional variant; optimise the primary
  music cut first. Do not generate voice or buy music without task authorization.
- Check actual tool availability. Use a virality predictor only after a current
  successful probe. If unavailable, record the gap and manually review hook
  clarity, repetition, dead time, and likely scroll-away moments by timestamp.
  Neither method proves future engagement or grants release approval.

## 2. Script: capability breadth, then composition

Write the script before building motion. Use this shape with verified facts:

> Meet X. [What it does, with measured breadth]. [Verbs… real examples flashing
> under them]. Then chain them together. [Real multi-step outcomes]. [CTA].

- Lead with what the product DOES. Show several distinct capabilities before
  dwelling on a chain. Never build the launch around one small step,
  a refusal, or a safety prompt unless the operator changes the brief.
- Create a shot table: time/beat, screen copy, real action, source locator,
  receipt, layout/camera, SFX, optional VO cue. Every line needs a visual answer.
- A chain must preserve recorded chronology, identity, and outcome. A recorded
  early step does not prove that a later one happened.
  Separate sessions may illustrate breadth; do not imply they were one run.
- Freeze a fact list shared by picture, optional narration, and post copy:
  claim ID, exact permitted wording, measured source/date, scope, and locator.
  Distinguish catalog counts from live-server counts; resolve disagreements
  before use. Remeasure every count for each film; an old number is not an
  evergreen claim, and an exact count never becomes “more than”.
- Fix the story while it is cheap. Escalate significant narrative changes to
  Chrono with concrete options instead of silently rewriting operator intent.

## 3. Source census: every visible result is traceable

- Inventory recorded sessions, terminal casts, MCP logs, source notes, receipts,
  approved marks/fonts, music and SFX. Record hashes and readable locators.
  Preserve raw inputs; never generate a transaction merely to fill a shot.
- For each selected action, save session ID, log line, timestamp, recording
  interval, exact tool/result, and transaction hash where applicable. Validate
  receipt status and distinguish action hashes from approval transactions.
- Reconstruct readable cards only from those sources. Label condensed sessions
  and graphic reenactments. Preserve result meaning and causal order; no invented
  amounts, APYs, counts, hashes, cursor approvals, UI outcomes, or AI motion that
  depicts a capability the script and recordings do not support.
- Redact credentials and unrelated private/wallet data. Use only approved public
  receipt details in the finished cut. An absent source is a blocker for its shot:
  replace it with a verified alternative or remove the claim from the proposed
  script. Never send “RECORDING SLOT / PENDING” as finished product footage.
- Group receipts under the correct on-screen verbs. Keep each card's literal
  action visible; a heading or voiced anchor must not relabel an unrelated action.
  Count distinct apps separately from multiple actions in one app.

## 4. Beat grid: measure the selected audio

- Choose a contiguous music interval and record its source hash, in/out points,
  measured tempo, first beat offset, downbeats, and any tempo changes. Verify the
  detected grid by listening. Do not inherit a reference's estimated BPM.
- For constant tempo, use `t = first_beat + beat_index * 60 / BPM` and round
  `t * fps` once to frames. Store frame positions with the edit; picture, SFX,
  and optional voice use this single clock. Variable tempo needs measured markers.
- Snap cuts, card entrances, node lights, pull-back impact, and end reveal to
  beats or half-beats. Record each event's beat index and frame-rounding error;
  default tolerance is half a frame. Faster catalog reveals need an explicit
  subdivision and legibility check, not a mislabeled half-beat schedule.
- Check fit arithmetically: N reveals spaced s beats apart span `(N-1)*s`
  beats plus the last reveal's reading time. Do not cram dozens of full-beat
  reveals into a few seconds. Shorten copy or revise the reveal schedule explicitly.
- If VO is requested, make a per-line timing table:
  text, source take, source in/out, beat, edit frame, word/visual anchor, and
  available duration. Use separate line takes or pause-bounded sentence trims,
  at natural speed. Never stretch one long take across the whole cut.
  Measure activity gaps and listen to consonant boundaries; unexplained gaps
  through the montage or climax fail sync. Preserve the reproducible recipe.

## 5. Build: motion carries the story

- Generated shots: read `guides/video.md` for the model, the form of the prompt and the film
  words. Films follow the art style of the product's own website.
- Use the product's approved palette, not the chain's brand by association.
  Give apps distinct editorial accents and typeset names; do not invent logos
  or present chosen accents as official brand colors.
- Alternate wide, tall, stacked receipts, and hash close-ups. Never use the same
  card layout or camera angle on two consecutive beats. A fixed container
  refreshing over and over does not communicate many capabilities.
- Card copy: at most 3 data points per receipt (app + verb, result, truncated
  hash), at least 28 px equivalent on a 1080-wide frame. Hold hero/chain cards
  at least 1.5 beats; montage flashes at least 0.5 beat with high-contrast verbs.
- Put cards in 3D space and keep the camera moving through each scene and cut,
  including the dense grid and end card. No 1.5-second frozen hold. Background
  shimmer alone does not count as camera choreography.
- Snap entrances and pull-backs with exponential easing, e.g. easeOutExpo:
  `p=0 -> 0; p=1 -> 1; otherwise 1-2**(-10*p)`. The SETTLE lands on the beat,
  not the start: begin the move 4–6 frames early so 90% of travel completes on
  the beat frame (about 0.25 beat), then keep a slow linear drift (+2–5% scale)
  through the hold. No constant-speed slides, no floaty settles.
- Build a dense grid from real receipts, pull back with a beat impact, then
  transition into an active end card: mark/name, verified install CTA, actual URL.
  Keep enough time to read without stopping the camera. Match every motion and
  interaction to the script's emotional and causal beat.
- Keep the music continuous unless the operator brief calls for a break. Do not
  copy a reference's silences or drama beats unless the brief asks for them.
- Place tactile clicks, pops, whooshes, riser and impacts on visible events.
  Every SFX must sit 3–6 dB above the music bed over the same window, with no SFX
  peak above −1 dBFS before the master. Duck the music −2.5 to −6 dB under each
  hit (about 10–20 ms attack, 70–120 ms release). A gain setting is not a
  measurement: measure the HOST render's premix stems with the same method the
  render gate uses. Sandbox measurements have disagreed with the host pipeline;
  only the host numbers count. Then listen after mastering and AAC encoding.
- State loudness/peak targets and measure decoded delivery audio. A working
  default is −14 LUFS ±0.2 LU and ≤−1 dBTP; these are not platform requirements.
  FFmpeg `afade` durations need a leading zero: `d=0.04`, never `d=.04`.

## 6. Host render: source checks are not a finished video

- Run the project's pinned dependency install (`npm ci` in the project before
  rendering), build, type checks, source checks, and frame checks. Do not install
  through a dependency symlink into somebody else's project.
- Render it yourself, with the turn command from your house rules. Only on Codex the
  sandbox blocks the swap guard and headless Chrome (Remotion): there plain ffmpeg
  works, and for the rest hand the recipe back for Chrono to render. Keep the guard
  enabled and fail closed on unknown readings.
  Use the project's serial job lock and resource limits; no parallel heavy jobs.
- Render the primary music cut to a fresh output directory. Preserve raw sources,
  picture master, edit data, stems, reports, and optional voice recipe. Render
  the voice variant only if requested. A draft flag never waives quality gates.
- Probe the actual MP4 for duration, dimensions, frame rate, codec/pixel format,
  audio format, size, loudness and decoded peak against the chosen delivery spec.
  Obtain current platform requirements when a publishing surface is selected.
- Extract a timestamped 2 fps contact sheet from the rendered MP4. Synthetic
  storyboards or React markup checks are useful beforehand but cannot pass this
  gate. A contact sheet cannot prove beat sync, camera continuity, or audibility:
  watch the complete exported file at speed and on a phone-sized viewport.

## 7. Gate: score the exact cut before operator preview

Have a reviewer watch the final encoded cut and chosen reference with sound.
Give them the operator's exact words, frozen fact list, and source/shot table.
If this lane cannot perceive the video, return the handoff to Chrono for viewing;
never certify a video from code or a contact sheet alone.

Score each dimension 0–10 with timestamps and reference comparisons:

| Dimension | Required evidence |
|---|---|
| Product story and breadth | What it does is clear before the chains |
| Source truth and verb sync | Copy, receipt, chronology, and optional VO agree |
| Beat timing and pacing | Frame deltas plus watched transitions; no dead climax |
| Spatial motion | Traveling camera, depth, snappy easing through the ending |
| Visual variety and reading | Four layout types, app distinction, phone legibility |
| Sound and ending | Audible SFX, clean final audio, dense pull-back and readable CTA |

Set the acceptance threshold in the brief; absent a specified threshold, use
8/10 mean with no dimension below 7 as a working internal bar. Source accuracy,
operator story fit, readable CTA, audible SFX, and continuous camera are hard
gates regardless of average. These thresholds are workflow defaults, not measured
engagement predictors. Record raw scores and reviewer identity without rounding up.

Document a manual hook and retention-risk review if a live predictor is absent.
List timestamped drag, repetitive cards, narrative mismatches, voice gaps and
unclear outcomes, with a concrete fix for each. A reviewer saying “postable”
cannot override the operator's own words.

Fix and rerender before operator preview. Recheck the encoded file after any
change to picture, mix, copy or timing. If a second cut still misses the brief,
return the failing evidence and pacing/narrative options to Chrono; do not grind
through cosmetic revisions or present an unpassed cut as ready.

## 8. Post handoff: final video first, exact text second

- A model must watch the FINAL cut and draft announcement text from the frozen
  fact list. No invented numbers, unsupported superlatives, or hashtags. Check
  the CTA and ensure the text describes what is actually visible.
- Launch announcements are standalone posts, not replies. Return a proposed
  standalone post with the exact video filename/hash and exact text.
- Route rights/likeness/voice clearance through rule6-rights-gate and factual
  claims through rule8-truth-gate before release. Internal editing permission
  is not public music licensing or voice consent.
- The operator approves the exact video + text pair. Any subsequent change
  invalidates that approval. Paid media and public release remain separately
  held; skill invocation grants neither. Posting requires explicit authorization.

## Pre-send checklist

- [ ] Operator's story words and reference are recorded; breadth precedes chains.
- [ ] Every claim/receipt has a measured source; counts and verbs agree everywhere.
- [ ] Primary music cut is optimised; optional per-line VO is naturally timed.
- [ ] Measured beat grid drives all events; no frozen camera or repeated layout run.
- [ ] Host render, decoded-file probes, three SFX windows, and listening pass exist.
- [ ] Contact sheet is extracted at 2 fps from that MP4; full playback is reviewed.
- [ ] Reference scores, timestamped fixes, and manual/live hook review pass.
- [ ] Handoff includes raw-source manifest, editable project/EDL, final MP4/hash,
      scene/timing notes, mix/technical reports, scores, and any unmeasured limits.
- [ ] Final-cut viewer drafted fact-bound standalone text; exact-pair operator
      approval, rights/truth checks, and release authorization remain explicit.

## Patterns to reject

- One narrow example as the hero hides the product's breadth. Open with what
  the product is and how much it can do, with verified counts.
- Voice by default: keep the music version primary; preserve the VO recipe
  instead of forcing narration into every launch.
- One long voice take stretched over the whole cut breaks the rhythm. Use
  beat-placed line takes when narration is requested.
- Unclear action, sudden zooms, dark words, a missing logo: each action reads
  one way from the first frame, materials such as water and light look real, a
  camera move runs through the whole shot, words are bright on a calm dark area
  and read at once at 400 pixels wide, and the logo is in the film. Fix a fault
  seen in the frames; do not explain it away.
- Generic AI motion, a fake outcome, or many identical receipt boxes cannot
  stand in for recorded multi-step execution.
