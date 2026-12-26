# Video

Updated: 2026-12-25

Prices are Higgsfield credits for 8 seconds, quoted that day. Quote again first. "Measured here" is from our own runs. The rest is what makers and filmmakers say.

## Before the prompt
- Exact words, numbers or a real screen: build them in code (HTML, Remotion) and lay them over. Video models garble text.
- A real person's or a partner's likeness, logo or voice needs their written consent first.
- Get the still right first: about 1 credit against 56 to 224.

## Write the shot in this order
1. **References.** Number each, one job each: "Image 1 is the character: face and coat. Image 2 is the place, never its light."
2. **Scene** in two sentences.
3. **Camera.** Shot size, angle, lens (24mm wide, 85mm f/2 close), then one move in its own sentence that runs the whole shot.
4. **Light.** Source, direction, softness, colour: "low sun from camera left, long soft shadows".
5. **Beats** with no gaps: "0-3s she grips the handle. 3-6s she pulls the door open once and holds." One action each.
6. **Weight.** Mass, contact, force: "a heavy crate lands on sand, dust rises".
7. **Sound,** or "No music. Natural sound only."

Repeat the character's description and which way everyone faces, word for word, in every shot. Describe what is there: "no X" tends to bring X, except for subtitles, music and cuts.

## Which model
- **Try an idea:** Kling 4.5 Preview draft, 480p, 8; finish it at 1080p with `draft_job_id`. Seedance 2.6 Flash, 720p, 12: no drafts, ten reference pictures at most.
- **Draft, then the same shot finished:** Seedance 2.5 at 480p, 24. Finish it within seven days with `draft_job_id`; that is billed again.
- **Most shots:** Seedance 2.6. 720p 56, 1080p 128, 4K 224. Up to 30 reference pictures, 4 to 30 seconds.
- **An action that must go one way:** Kling 4.0 with `mode: image-to-video`, 1080p, 30. Up to ten pictures in order, first and last included: pin the door shut, half open and open. In other modes they are only loose references.
- **Camera, lens and placed lights as settings:** `cinematic_studio_video_4_0`, 1080p 128 (its top size). The prompt must not contradict them.
- **Cheap 1080p with sound:** MAGI-2, 20. It takes a start picture or references, not both.

Set `bitrate_mode: high` on Seedance and Cinema Studio, drafts too. The default, standard, looks softer.

One take of any changed prompt, then more. For a long shot, get a short piece right and extend it with `video_extension`.

## What goes wrong
- **Surprise cuts:** Kling 4.0 and Gemini Omni cut by default. Write "one uninterrupted shot, no cuts".
- **Things melt or appear:** a long shot that travels between places invents new geometry. Stay in one place.
- **Two different places as first and last picture:** Seedance 2.5 cuts in the middle, MAGI-2 morphs (measured here). Join separate shots instead: end A in a fast pan, start B in the same direction and speed, cut on the blur.
- **Laggy motion:** asking for "stop-motion" gives stepped movement, "slowly" and "gently" read as slow motion. Write "smooth real-time motion at natural speed" and size the clip to the action.
- **A face on the wrong person:** attach only the sheets of who is in the shot.
- **Jittery GIF:** image models redraw each frame. Animate one still with a video model, then convert.

## Check the finished file
- Read back the prompt and settings the job really ran with.
- Pauses: `ffmpeg -i f.mp4 -vf freezedetect=n=0.002:d=0.25 -f null -`. It found 11 freezes in a film that Gemini had passed.
- Cuts: `select='gt(scene,0.35)',showinfo`. This misses morphs. Step through every camera move and compare what should stay fixed.
- Words readable at 400 pixels wide. Loudness about -14 LUFS.
- Gemini watches the whole film against the brief.
- Films go in a folder outside the project, never in git. A film is not done until it has been watched to the end, with sound. Say what was not checked.
