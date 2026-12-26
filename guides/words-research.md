# Words and research

Updated: 2026-12-25

## Who does what
- **What people say on X:** Grok. Measured here, one question to all four: only Grok searched X itself, in 83 seconds, and all 8 posts were real. The others took 197 to 487 seconds, through mirrors and newsletters.
- **Long reading, web research, public copy:** Gemini Neon first, then Claude.
- **Quick fact check:** Grok with web search on, or Gemini.
- **Facts from this week:** Codex searches a cache by default, unless it runs with full access. Set `web_search = "live"`.

## X
- **One post you have a link to:** open it by its id, no login, no Grok: `https://api.fxtwitter.com/<user>/status/<id>`. It returns the full text, UTC time, counts and which post it answers. It is an unofficial service. Fallback: `https://publish.x.com/oembed?url=<post link>`.
- **"What are people saying about...":** send the wide question to Grok with a date window, both sides, and "only posts you opened". Then open each id yourself.
- A keyword search returns at most 10 posts (measured here). Ask for one search per day, in parallel.
- `since:` and `until:` let a neighbouring day through here. `since_time:`, `until_time:` and `max_id:` held. In the API, `to_date` is not included.
- Before "nobody posted about it", run the same search for a phrase that you know exists.
- Results are a snapshot and no fair sample. Write "8 posts I read".

## Web research
- Brief: the decision it feeds, the date window, what would prove the favourite wrong, and when to stop. A stopping rule from OpenAI: one broad search, and another only if a needed fact is missing.
- Claude Opus 5.6 reads more than it needs (maker says). "Narrow search terms, print only the lines you need" cut cost by 10 to 33% in Anthropic's tests, with slightly lower web research scores.
- Search tools can return summaries and redirect links that die later. Ask for the publisher's own address, opened.
- Gemini's `url_context` takes 20 links a request. No paywalled pages, no YouTube, no Google Docs.
- **Quotes fail more than numbers.** Any model can invent a citation while its numbers are right. Fetch the page and search for the exact words before you pass on a quote.
- "Page not found", "Just a moment" or a 1 KB page is no result. Print size and title beside each match.
- Ask for the **primary source**. Ten articles on one press release are one source.

## Writing
- Give the writer the **reader**, what they know already, what they should do next, and a **facts list** with "if a line needs a fact that is not here, cut the line". Ask for placeholders where a name or number is missing.
- Say which notes are background only. Otherwise internal reasoning ends up in the text.
- **Hook:** why this reader should care, before the product's name. **Angle:** the one thing this piece says. Ask for two different angles, not two wordings of one.
- For voice, give one finished piece to match, instead of adjectives.
- Ban patterns by name: "X, not Y", "Question? Answer.", "delve", "leverage", "it's worth noting", "genuinely", "In short:", stacked hyphenated adjectives, a closing line that sums up.
- Strict length: tell Claude Opus 5.6 to aim for 70% of the limit (maker's advice).
- Changing one line of an approved text: send only that line, mark the rest "do not change", and compare the versions afterwards.

## Check
- A fact check does not catch clumsy writing. Read the text aloud as a stranger: one idea per sentence, a clear subject, no repeated word.
- Compare each quote's verb with the source: "can" became "must" here once.
- Find banned patterns by script, with one planted line that must be caught.
- Count X posts by script (`twitter-text` rules): limit 280 without Premium, link 23, emoji 2. The bullet, the arrow and the "…" character also count 2.
- Remove file paths, task numbers and process talk ("reviewed by three models") before release.
