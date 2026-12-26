# Dashboard cards

<!-- crew-cards: generated -->

Each card shows a lane or the coordinator. Claude carries a checked shield,
Codex shows a code tag, Gemini frames a landscape and Grok has a speech bubble.
Chrono has two clocks for eyes. The board shows running workers. Chrono stays
in the coordinator window.

Edit the drawings and labels in `scripts/python/gen_crew_cards.py`. Run these
commands from the repository root to redraw the cards and check the result.

```sh
python3 scripts/python/gen_crew_cards.py
python3 scripts/python/gen_crew_cards.py --check
```

Keep each drawing to four rows of up to 11 printable ASCII characters. The
generator centers each row inside a 13 by 6 frame. Use a pair of strings for
a row that changes between idle and active. A small change such as a moving
clock hand keeps the outline steady.

The dashboard reads `name`, `motif` and `tagline` from the header. It uses
`short` in narrow panes and the status bar. The marker near the top of this
file lets the generator recognize the directory it may update.
