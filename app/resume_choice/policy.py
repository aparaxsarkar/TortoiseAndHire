"""Which resume to use: the rules' pick, not the AI judge's (decided 2026-12-01, roadmap 2.8).

The judge (`judge.py`, `make judge`) was tested against 72 postings I labelled
by hand: Haiku agreed with me 55 % of the time, Sonnet 48 %, and the rules'
own pick 84 %. The judge scores keyword overlap and leans to whichever resume
covers a few more skills; I choose by the kind of role. So `USE_JUDGE` is off:
the review page and drafting use `application_packets.resume_key`, drafting no
longer waits for a judgement, and `make judge` needs `--force`. The code stays,
for a rewritten judge that beats the rules on the same labels.
"""

from __future__ import annotations

USE_JUDGE = False
