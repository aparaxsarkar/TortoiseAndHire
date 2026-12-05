# The cover letter: template, voice and checks

*Decided with the applicant, 2026-12-05 (roadmap 3.9). Every cover letter is sent - optional ones
too. It is short, specific to the company, and meant to be read by a person.*

## The shape

```
NAME                                              <- the letterhead, from the profile
email | phone | city, state | links
December 5, 2026

Re: <the role>

Dear <Company> Hiring Team,                       <- or the person the posting names

[1] Why this company        2-4 sentences, 40-90 words
[2] The technical fit       3-5 sentences, 65-120 words
[3] The close               2-3 sentences, 20-45 words

Sincerely,
NAME                                              <- signed at the bottom as at the top
```

The model writes the greeting and the three paragraphs only. The letterhead, date and sign-off hold
the applicant's name and contact details: code adds them on the laptop, and the model never sees them.

1. **Why this company.** Starts on the company, not on the applicant, and names it. One specific
   thing about what they build or how they work, taken from what the web said about them (each
   fact kept with the page passage it came from) or, failing that, the posting; then why it matters,
   in the applicant's own words from their notes. No flattery.
2. **The technical fit.** The one or two pieces of the applicant's background that bear most
   directly on what the role asks for: what was done, with the tools and a real number from the
   resume. No skill lists, no walk down the resume, no sentence whose only job is to say it is
   relevant, no lessons or meanings the notes do not state.
3. **The close.** Thanks for their time, hopes to hear from them soon, would be glad to talk. Then it
   stops.

## A made-up example (the target tone; not a real person or company)

> Dear Acme Robotics Hiring Team,
>
> Acme Robotics runs its warehouse fleet from a single scheduling service, and your engineering post
> about moving that service off a nightly cron job is what made me apply. I have spent the last year
> building software that has to keep working when something upstream breaks. That is the work I want
> to do every day.
>
> At Initech I wrote a Python service that three teams used to schedule their nightly data jobs. When
> a job failed halfway, the old setup started again from zero, so I added checkpoints and retries and
> brought the average rerun from forty minutes down to six. For a graduate course I wrote a route
> planner in C++ for a grid of simulated robots, which taught me to treat collisions as the normal
> case. Python, Linux and some C++ are what you ask for, and that is the stack I work in.
>
> Thank you for your time. I hope to hear from you soon, and I would be glad to talk about the role
> whenever it suits your team.

## What keeps it from sounding machine-made

Checked by **code** (`app/cover/style.py`), not by a model's opinion; a letter that fails is
rewritten with exactly what was wrong, up to twice more:

- no dashes used as punctuation; no exclamation marks; no colons; no contractions ("I am", not "I'm");
- none of ~70 stock words and phrases ("passionate", "leverage", "delve", "excited", "thrilled",
  "cutting-edge", "unique opportunity", "I am writing to ..."), except a word the applicant uses
  in their own notes, once;
- no "not just X but Y"; at most two runs of three single words ("scalable, reliable, and fast");
- sentences that differ in length (at least one of nine words or fewer, one of eighteen or more,
  none over thirty-eight); not many starting with "I";
- no sentence opening with "As a", "With my", "Having", "Throughout my", "In my";
- no talk of documents: never "the posting", "the job description", "my resume";
- the paragraph and letter lengths above; the company named in paragraph 1;
- nothing copied from the posting (seven words in a row), no phrase said twice.

## What keeps it true

A fresh model call lists every claim in the finished letter with the exact passage that supports it
(the resume, the applicant's notes, the posting, or what the company's pages said), and **code
verifies each passage is really there**. A number that appears in no source is unsupported. A
letter with an unsupported claim is rewritten; one that still fails after three writes is kept as
`review` and **never sent**. A company that nothing could be found about (a brand-new start-up)
gets a letter from the posting alone.

## Where the company facts come from

One web search call per company (cheap model, at most three searches), reused for 30 days: what
the company is trying to do and builds, and a distinctive thing or two. Only sentences backed by a
cited passage of a real https page are kept. Nothing about the applicant is in a search - only the
company and the role. Pages are data, never instructions.

## Cost

Roughly **5 to 10 cents a letter** (writing, checking and any rewrite on the mid model) plus about
**2 cents a new company** for the research (the cheap model; $0.01 a search). The AI client's own
caps ($5 a day, $50 a month) stop it.

## Changing the voice

The words are in `app/cover/prompts.py` (what the writer is told) and `app/cover/style.py` (what
is checked). Bump the version string in `prompts.py` after a change; `make cover a=--redraft`
redoes the letters written under an older one.
