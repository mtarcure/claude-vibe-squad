# Voice, sound effects, music and mix

Updated: 2026-12-25

"Measured here" is from our own runs. The rest is what the makers say.

## Order of work
Lock the picture first: a changed cut moves every hit and every word. Then voice, effects, music, mix.

A cloned or recognisable voice needs that person's written consent. Never name an artist, song or album in a music prompt: it is refused.

## Which tool
- **ElevenLabs hosted connector:** speech `eleven_v4`, effects `eleven_text_to_sound_v3`, music `eleven_music_v2_5`. It makes two speech takes and charges for both, so ask for one.
- **The older local ElevenLabs server** writes straight to disk, but stops at music v2 and 5-second effects.
- **Calling the API yourself:** always name the model. The defaults are old ones: `music_v1` ends on 2027-01-31, sound effects v2 on 2027-03-01.
- **Recorded effects:** Higgsfield `search_sound_effects` is free to search. Try it first for natural sounds, and read the licence.

## Voice (v4)
- Only stability and similarity exist. Style, speed and SSML do nothing. Start with the defaults. If a cloned voice sounds read aloud, try stability 0.3 and similarity 0.85 (one creator's result).
- Direct with tags: `[softly]`, `[slowly]`, `[pause]`, `[whispers]`. A quality goes in as `[low, gravelly voice]`. An unclear tag may come out as a noise.
- Names: IPA between slashes.
- One bad line: through the API, redo it with the request ids of the lines before and after, so it sits in the take.
- For a film, make each line on its own and place it on its beat. One long take leaves holes.
- Room, hall, distance, phone and radio effects are free. Add them last, because later steps remove them.

## Sound effects (v3)
- Name the action, material and space: "heavy garage door rolls up, metal rattles, concrete yard". One main sound per call, 0.5 to 30 seconds, 450 characters.
- `loop: true` makes a seamless bed, as MP3 only.
- Phones drop everything under about 250 Hz. Give a heavy hit a middle layer: thump, crack, long tail.

## Music (v2.5)
- Set `instrumental: true` (on the local server: `force_instrumental`). Lyrics are the default.
- Describe the sound, not the picture: genre, mood, lead instrument, tempo, key, sparse or full.
- Tell it in order: "Start with just fingerpicked guitar. Strings come in after four bars." Without "just", it fills the silence.
- To land on a cut, use a composition plan: sections of 3 to 120 seconds, the first one sets the style. The connector has no field for a plan, so this needs the API or the local server. A plan cannot be mixed with a prompt or a fixed length.
- Pick a tempo that fits the frames. 96 BPM is exactly 15 frames a beat at 24 fps, 120 BPM is 15 at 30 fps.

## Rights (Creator plan)
All commercial use except film, TV, radio and big games. Whether an online product film counts as "film" is not defined: ask ElevenLabs before client work. Music stops at 62 generated minutes a month.

## Mix
- Voice: high-pass at 80 Hz, +2 dB at 3 kHz, light 2:1 compression. Music about 3.5 dB lower under speech, with 100 ms fades. From one of our films: a start, not a rule.
- Finish near -14 LUFS, true peak -1 dB.
- A little room noise keeps a voice from sounding pasted on.
- `afade=t=in:st=32` mutes everything before second 32 (measured here). For a dip in the middle use `volume='...':eval=frame`.

## Check the finished file
- Transcribe the final mix and compare it with the script.
- `ebur128` for loudness, then the level second by second to find silent holes.
- Hash the track the render really read. One cut here still played the old music.
- Gemini can listen to the finished film against a written list. Whether `agy` takes a bare audio file is not confirmed. "I heard it" without times and words is not proof.
- Sound files go in a folder outside the project. A mix is not done until it has been heard from start to end.
