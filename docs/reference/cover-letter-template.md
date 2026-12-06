# The cover letter: a letter with blanks

*Redesigned 2026-12-05 after the applicant read the first (free-writing) letters: they sounded
forced and used the wrong projects. Now the letter is written once, in the applicant's own words,
with blanks; the model fills only the blanks. Every application gets one - optional ones too.
Everything below is a fictional applicant ("Ada", "Initech"); the real sentences are in the
applicant's private folder.*

## Where the sentences live

The sentences say where the applicant has worked and what they did, so they are **personal data and
are not in this repository**. They are in `cover-letter.yml` next to `profile.yml` in the private
folder (mode 600), read and validated at run time. `make cover a=--init-template` writes a fictional
example there to start from; the engine refuses a file with an unknown `{blank}` or a variant that
lacks a required one, and says which. `app/cover/templates.py` holds only the engine and that
example.

## How it works

Most of every letter is the applicant's approved text. The model never writes a sentence of it. It
fills a few short blanks, and code checks each before the letter is assembled:

| blank | what it is | how it is checked |
|---|---|---|
| `family` | `domain` (a field where mistakes are costly: space, finance, energy, health, defense ...), `everyday` (things people use daily: consumer products, retail, food, travel) or `tech` (technology is the product) | must be one of the three |
| `respect` | **one concrete thing the company has done**, as a short noun phrase ("reusable rockets"), or empty when the sources say nothing clear. The letter never says what the company *does*: the reader works there | at most 8 words, a noun phrase (not "building ..."), not the company's name; its quote must be **really in** a cited company page or the job text; the passage around the quote must contain most of its content words |
| `sector` | the field, 1-3 words ("space", "finance", "education"), **for every kind of company**: energy and education are recognised by it | short, not the company's name |
| `product` | a named product or platform (`tech` only) | at most 4 words; must appear in the evidence |
| tools | the tools both the resume and the job text name | **chosen by code**, never by the model |

The model **never sees the applicant's resume, notes, name or contact details**: it gets the
company's name, the job text and what the web said about the company. Paragraph 2 follows the kind
of role (the resume the job was given): a software role and a machine learning / research role each
have their own sentences about the internship and projects to mention.

## The file (fictional example)

```yaml
version: "example.1"            # change it after editing; `make cover a=--redraft` redoes old letters
past_sectors:                   # fields already worked in: the letter says so instead of "new challenge"
  - {name: energy, pattern: '\b(energy|oil|gas|power)\b', where: at Initech}
  - {name: education, pattern: '\b(educat\w+|school\w*)\b', where: as a lecturer at Springfield College,
     matters: "Work in {sector} is crucial, and it has to be done well."}  # its own line; default: "... is critical ..."
curious_sectors: '\b(educat\w+|edtech|school\w*|learning|teaching)\b'   # these get curious_line
respect_line: "What {employer} has done with {respect} is the kind of work I want to be part of."
stress_line: "I love stress testing ideas and working on things that actually matter, and that is what interests me about working at {employer}."
curious_line: "I am curious to learn and I love coming up with creative solutions, and that is what interests me about working at {employer}."
innovate_line: "I love to brainstorm new ideas and challenge the way things are done, and that is what interests me about working at {employer}."
domain_new:                     # a field where mistakes are costly (space, finance ...)
  - >-
    {respect_line} Work in {sector} is critical, and it has to be done right the first time.
    {personal}                # {personal}: stress_line (a field where mistakes are costly),
                               # curious_line (education, consumer products), innovate_line (tech)
domain_same:                    # a company in a field already worked in - any kind of company
  - >-
    {respect_line} I have already worked in {past}, {where}, and I want to keep working in it.
    {matters} {personal}
everyday:                       # things people use every day
  - "{respect_line} I love working on things that people actually use. {personal}"
tech:                           # a technology company
  - "{respect_line} {personal}"
fit:                            # paragraph 2, by kind of role
  sde: [ "At Initech I built a Java API that made report retrieval five times faster ...{skills_sentence}" ]
  ml:  [ "At Fixture Labs I worked on parameter-efficient fine-tuning ...{skills_sentence}" ]
skills:                         # named only when the resume and the job text share tools
  - " I have worked extensively with {skills}, so I can take ownership of projects quickly."
close:
  - "Thank you for your time. I hope to hear from you soon, and I would be glad to discuss this role at {employer} further."
```

Each list may take several variants (a job always gets the same one); the applicant keeps one of
each, because two letters from the same person should read like it. The letterhead (name, contact line, date), the "Re:" line and the sign-off are
added by code from the profile.

## An example letter (fictional)

> Dear Muon Space Hiring Team,
>
> What Muon Space has done with reusable rockets is the kind of work I want to be part of. Work in
> space is critical, and it has to be done right the first time. I love stress testing ideas and
> working on things that actually matter, and that is what interests me about working at Muon
> Space.
>
> At Initech I built a Java API that made report retrieval five times faster, and my entry in the
> company hackathon won third place. Since then I have won two more hackathons, which taught me to
> work in a team and ship something that works under pressure and tight time constraints. I have worked
> extensively with Python, TypeScript and PostgreSQL, so I can take ownership of projects quickly.
>
> Thank you for your time. I hope to hear from you soon, and I would be glad to discuss this role at
> Muon Space further.

## What keeps it from sounding machine-made

The sentences are the applicant's. What the blanks can break is checked by **code**
(`app/cover/style.py`, run on the finished letter): no dashes used as punctuation, exclamation
marks, colons or contractions; none of ~70 stock words ("passionate", "leverage", "excited",
"unique opportunity", "cutting-edge" ... - except a word the applicant uses in their own notes,
once); no "not just X but Y"; no "the posting", "the job description", "my resume"; nothing copied
from the job text; no phrase said twice; the company named in paragraph 1; 80 to 260 words. A letter
whose blanks fail is asked for again with exactly what was wrong (up to three tries); one that still
fails is kept as `review` and **never sent**.

## What keeps it true

The only claims about the company are the `respect` phrase (and `product`), and they must be backed by a
passage of a cited https page - or of the job text - that code finds. The claims about the applicant
are in the fixed sentences, which the applicant wrote and approved. The sentence about the
field ("Work in {sector} is critical ...") is fixed text with only the sector filled in. One web search call per company (cheap model, at most three
searches), kept 30 days; a company nothing was found about gets its phrase from the job text, or none: then the letter
simply leaves that sentence out (the company is named in the next one).

## One answer per company

The blanks (`family`, `respect`, `sector`, `product`) are about the **company**, so when the research
found facts the model is asked about the company only - not about one job - and every job there
sends the identical request and is answered from the cache. Two things follow: all of a company's
letters open the same way, and it costs one small call per company, not per job. What differs
between jobs is built by code at no cost: the tools sentence (those the resume and that job's text
share), the project paragraph (the kind of role: software or machine learning) and the closing. A
company nothing was found about is the exception: its request carries the job text, so it is
decided per job.

## Cost

About **2-3 cents a letter** (one small call, plus about 2 cents the first time a company is looked
up). 120 letters a day is about $3, inside the $5 daily cap.
