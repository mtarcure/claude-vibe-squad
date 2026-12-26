# Pictures

Updated: 2026-12-25

Websites have their own guide. "Measured here" is from our own runs. The rest is what the makers say.

## Before the prompt
- One to five words in the picture at most. Longer text, small words and numbers are set in code over the art.
- A real person's or a partner's likeness or logo needs their written consent first.

## Write it in this order
Scene, subject, key details, limits, use. Then the parts that change the result:

- **Light:** source, direction, softness, colour ("window light from the right, a desk lamp in frame, thin warm rim").
- **Lens:** 35mm or 85mm, eye level or low. Deep focus makes a small set look big, shallow focus makes it look small.
- **Materials:** brushed steel, worn leather, frosted glass.
- **Count and place:** "exactly 3 cups on the left".
- **Words** in quotes, once, plus "no extra text".
- **Colour:** tie a hex code to one object: "only the front door in #3F6B3A". It steers, it is not exact.
- **Empty space** where a title will go: say which side and how much.
- **References:** number each, give it one job, and say what not to copy.

Say what is there, not what is missing. "Stunning", "masterpiece" and "8K" add nothing.

## Which tool
- **First choice:** Gemini workers. They make pictures themselves with Nano Banana 3, on the Google plan.
  - The picture limit is separate from the normal one, and `agy usage` does not show it. On the one day we counted, it ran out after roughly 50 pictures, with under five hours to wait.
  - Error 429 means the limit: stop, and say when it resets. Error 503 means the server is busy: try again.
  - Run two or three at once. Make the ones that matter most first.
- **Free tries by hand:** Google Flow, 0 credits a picture, 150 a day at 1K on the Pro plan.
- **Small words or diagrams that must be in the picture:** GPT Image 2.6 at high quality.
- **One look across a set:** Recraft V4 Styles, from one to ten reference pictures.
- **On Higgsfield,** `auto` picks the model from `use_case`: stories, edits and characters go to Seedream 5.5, places and social to Nano Banana 3. Set it on purpose.

## Jobs with a trap
- **Change one part:** end with "change nothing else". If it must not move at all, use a mask. White is the part that changes on Nano Banana 3 and FLUX 3.1, black on Ideogram. Cover the object's shadow and glow too.
- **Day and night pair:** never make the second from scratch. Edit the approved first one and change only the light. Work from the master each time: every edit of an edit drifts.
- **See-through background:** ask a Gemini worker for "a PNG with a transparent background"; on Higgsfield or GPT Image set `background: transparent` with PNG or WebP. Never write "checkerboard" or "white background", which get painted in. Then read the alpha channel: a file can look right and be solid.
- **Layers for movement:** `nano_banana_3_layer_separation`, 2 to 9 layers. Set thinking to high, or the pieces come back enlarged and centred. Name each layer. Leave the background setting alone, or the back layer turns see-through too.
- **Character in many pictures:** make one sheet first: front, side, back and hands on plain grey. Attach it every time. Anything on the sheet can leak into the picture, so keep jewellery and props off it.
- **Bigger size:** last, after approval.

## Check the file itself
- Open it at full size, then at 400 pixels wide. Look for stray letters, bad hands and wrong counts.
- Gemini or Claude looks. Codex rarely opens a picture by itself, so ask it to.
- Pairs: lay one over the other at half strength. Edges that double have moved.
- A model's count of small things is rough. Count again on a crop.
- Pictures go in a folder outside the project, with the prompt beside them. Only the compressed finals a site needs go into the project. A picture is done once looked at.
