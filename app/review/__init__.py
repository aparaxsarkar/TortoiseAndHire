"""The review page - laptop only (roadmap 2.7).

A small web page served on 127.0.0.1 by `scripts/review.py` (`make review`):
the daily digest, the ranked queue, my drafted answers to edit and approve, and
"applied" / "skip". It shows the applicant's own data, so it is never part of
the deployed app: `app/main.py` and `app/api/` must not import it
(import-linter), and it binds to the loopback address only.
"""
