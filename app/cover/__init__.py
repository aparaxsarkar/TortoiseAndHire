"""Cover letters (roadmap 3.9): a short, specific letter for every application.

Pure: the letter's fixed shape (`letter.py`), the check that catches writing that sounds
machine-made (`style.py`), what the model is told and how its answers are read (`prompts.py`),
and what is known about a company with where it came from (`brief.py`). Nothing here reads a
database, calls a model or knows who the applicant is - the header and the sign-off are filled in
by the caller, on the laptop, and the model never sees them.
"""
