# Websites and app screens

Updated: 2026-12-23

If there is a live site, a design system or a page to match, it wins over everything below.

## Who builds
- Codex first, Gemini Neon second, Claude Opus third. Measured here: one person ranked eight pages for the same product blind, one page per model and round. Codex came first and third, Gemini second. Few pages, so a lead.
- Codex at high effort, as for other building: the page ranked first here ran at high. For a simple page try medium; OpenAI says low and medium often do better there (written for GPT-5.4).
- GPT-6.3 Astra: do not paste a long front-end rule list. OpenAI advises trying without broad design rules. Say the look, the typeface and the kind of pictures.
- Claude Opus: "avoid a generic AI look" swaps one default for another (maker says). Name the patterns to avoid, look at the result, extend the list.
- Give the design skill as a file path: a name does nothing where the skill is not installed. Anthropic's is `frontend-design`, OpenAI's `frontend-skill`.

## Order
1. **Sort it:** a page that sells, or a tool people work in. For a tool, the first screen is the working screen: quiet, dense, built for scanning, no hero.
2. **Real words first:** headline, one line, button, then one job per section.
3. **Plan before code, 200 words:** visual thesis, 4 to 6 named hex colours, type roles, layout in one sentence. Change what would fit another product just as well.
4. **Picture before layout:** approve the art or a reference image, then build around it. OpenAI: have the model make a reference with GPT Image, build, render, compare.

## Words that change the result
- **Visual thesis:** one sentence on mood, material and light, taken from the subject's own world. Use it instead of "modern" or "clean", which choose nothing.
- **One composition:** the first screen reads as one picture, not a stack of parts.
- **Full-bleed:** the art runs edge to edge. Add "no framed or inset picture".
- **Bands, not cards:** sections run full width. Cards only for repeated items or something to click.
- **Type scale with roles:** display, headline, body, caption. Two typefaces at most.
- **Tabular figures:** numbers line up and do not jump.
- **Interaction thesis:** the two or three movements that explain something. Without it, every section fades up.
- **States:** empty, loading, error, long text, keyboard focus. Ask by name, or you get the happy path.

## Defaults to name and ban
- Makers call these signs of a generated page, unless the subject asks for them: cream with a serif and terracotta, near-black with one neon accent, purple gradients, glowing blobs, stat strips, 01/02/03 on things that are not steps, small capitals above every heading, one coloured word in the headline.
- Stock pictures of the AI field: robots, brains, glowing networks.

## Check the real page
- Codex cannot start Chrome from its shell on a Mac (measured here: one launch in six worked). Give the job the Playwright or Chrome DevTools server with `default_tools_approval_mode = "approve"`; that worked here. It rarely opens a picture unasked, so tell it to, and let Gemini or Claude judge the look. After two blind repairs, hand the job to a model that can see the page.
- Builder: take pictures at 1440x900 and 390x844, open them, write down what was wrong, fix, repeat. At least two rounds. In our test all four models found real faults this way, such as cut-off figures and labels too small on a phone.
- Have the script also report sideways scroll in pixels, the button's position and script errors. One draft was 423 px too wide.
- Scroll through as well. A full-page picture shows a pinned background only once and can miss parts that appear on scroll.
- After changing a data or config file, load the page and read what it shows.
- Speed scores from different servers do not compare.
- Put new and live side by side, phone and desktop, before release. Ask the owner about anything the new page lost.
