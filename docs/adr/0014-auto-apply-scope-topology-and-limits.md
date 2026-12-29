# ADR-0014: Auto-apply — scope, where it runs, and the limits it never crosses

## Status
Accepted — 2026-11-26. Implemented step by step per [`docs/roadmap.md`](../roadmap.md).
Narrows the ADR-0006 addendum (personal ingestion becomes scheduled — still
laptop-only) and, from Phase 3, adds a third writer to ADR-0011 (an addendum lands
with that code).

## Context
TortoiseAndHire finds and tracks postings; applying is still entirely manual, at
roughly ten applications a day and two hours of my time. Commercial "AI computer"
agents (e.g. Perplexity Computer driving a logged-in browser) show the shape of a
fix but are slow, credit-priced per task with no published conversion, and opaque
when they fail. Open-source autofill projects cover Greenhouse and Lever
reasonably, Ashby partly, Workday poorly.

Employers increasingly guard forms against automation (reCAPTCHA, emailed
confirmation codes, disqualifying questions), and ATS vendors see one applicant's
email across every company using them — so a pattern flagged as a bot could hurt
every application, not just one.

## Decision

**1. Scope.** The *personal* instance gains three stages after discovery:
*prepare* (eligibility gate, resume choice, fit score, AI-drafted answers),
*fill* and *submit*. The public demo never gets them — it has no profile.

**2. Topology: everything personal runs on the laptop.**
- Postgres stays local (ADR-0006 addendum unchanged on this point).
- Discovery moves from manual-only to a `launchd` schedule every 4 hours on the
  laptop. This supersedes the addendum's "manual only"; "never in the cloud"
  stands.
- The apply worker drives a dedicated, visible Chrome profile over CDP
  (Playwright `connect_over_cdp`) — my own browser, home connection and sign-ins.
- GitHub Actions remains CI + the demo; it never sees personal data.

**3. Private data lives outside the repo.** `profile.yml` and the resumes are in
`TORTOISEANDHIRE_PRIVATE_DIR` (default `~/Documents/TortoiseAndHire-private`),
which is not in the repo, not in OneDrive, and not in iCloud. The repo carries a
`.gitignore` backstop and a `no-personal-data` pre-commit hook. Code that reads
the profile logs field names only, never values.

**4. Limits the system never crosses.**
- No CAPTCHA solving (services or automated clicking), no fingerprint spoofing,
  no stealth / `navigator.webdriver` patching. A human-check pauses that job and
  notifies me; unanswered, it goes to the review queue.
- Work-authorization, sponsorship and demographic answers come verbatim from the
  profile. The system never infers them; a question that doesn't map clearly to a
  stored answer sends the job to review. (Continues the rule in
  `docs/reference/relevance-and-fit-rubric.md`.)
- No invented facts. Drafted answers — and later tailored resumes — may only use
  the master resume and the profile; a fact-check pass removes anything else or
  sends the packet to review. Posting text is data, never instructions.
- Volume is capped by a daily total (the per-company limit of three was dropped on
  2026-12-04, see the last addendum).

**5. Autonomy is earned per ATS.** Each filler starts in *fill-and-stop* (I press
Submit). Auto-submit turns on for that ATS only after 20 clean runs. An
application counts as submitted only once its confirmation page is captured;
every filled field is read back before Submit.

**6. AI is behind a port.** Provider-agnostic (Anthropic or an OpenAI-compatible
API), with every call's cost recorded and a daily spend cap. Sending resume text
to the chosen provider is an accepted trade-off.

**7. Write-ownership extends, not erodes.** From Phase 3 the worker records each
attempt in its own `apply_attempts` table and marks a job applied only through
the existing `write_application` path with `via="autoapply"`. Ingestion still
never touches `applications` (ADR-0011).

## Consequences
- Nothing personal leaves the laptop except text sent to the chosen AI provider
  and the applications themselves. Cost at rest stays $0 plus AI usage.
- Discovery and applying only happen while the laptop is awake; postings stay
  open for days, so a missed 4-hour window costs little.
- Some applications will always need me: human checks, unmapped eligibility
  questions, Workday until it has a filler. The review queue makes that a few
  minutes a day rather than two hours.
- Every application is attributable (resume, answers, fit score, source), so the
  strategy can be judged by callback rate instead of by volume.

## Addendum — 2026-11-28: what personal data may leave the laptop, and which resume the AI sees

§6 accepted "sending resume text to the chosen provider" without saying which
text, and the start-here rule ("never … any cloud service") read as if nothing
could be sent at all. Settled by me on 2026-11-28:

- **Personal data goes to two places only:** the AI provider's API (Anthropic,
  through the pipeline's own key, §6), and the employer's own application form.
  Nothing else — no other cloud service, database, analytics, error tracker or
  sync folder. Logs keep field names only.
- **What the AI receives is a resume with its contact details removed** — name,
  email, phone, address, city and profile links are replaced on the laptop
  before sending; if any is still found, nothing is sent and the job goes to
  review. (Sending them was acceptable to me, but removing them costs under a
  millisecond and no money, so they stay home.) `profile.yml` itself is never sent:
  work authorization, citizenship, demographics, salary and the other form
  facts go only to the employer's form, verbatim (§4).
- **The resume chosen for that job, not the master resume.** The master is long
  and would fill every prompt; the chosen resume is the one that gets uploaded,
  so an answer grounded in it can't claim something the uploaded resume doesn't
  show. This replaces §4's "the master resume and the profile" as the fact source
  for drafted answers.
- **Two calls per job.** First the resume judge (roadmap 2.5b, Haiku — whether
  Haiku is good enough is measured in 2.8) compares
  the 2–3 shortlisted resumes against the posting excerpt — skipped when the
  shortlist has only one distinct file. Then drafting (2.6, Sonnet) answers the
  posting's short questions with the winning resume as context, and the
  fact-check checks against that same resume.
- **Per-application tailoring (roadmap 4.2) is deferred** as likely too
  expensive for the gain; one resume per area stands in for it. Revisit after
  outcome analytics (4.1) show whether it would pay.

## Addendum — 2026-11-30: my own notes go to the drafter too

The resume says what I did, not why I care about it, so drafted answers to
"Why us?", "Why did you become an engineer?" or "What do you want from this
internship?" filled the gap with motives the model made up ("I liked how
circuits connect to the physical world"). Settled by me on 2026-11-30:

- **A second thing may be sent to the AI: `about-me.md`**, my own notes in
  `~/Documents/TortoiseAndHire-private/` (next to `profile.yml`, outside the
  repo) — my portfolio intro, why I chose this field, what I want to build and
  learn, what I'm proudest of, how I use AI tools, research interests.
- **Only with drafting calls** (draft, fact-check, revision — roadmap 2.6), never
  with the resume judge, which needs nothing but the resumes.
- **It holds no contact details**; the same redaction and independent check as
  the resume run on it before sending, and a hit means nothing is sent.
- **It is a fact source like the chosen resume**: a motive, feeling or lesson in a
  drafted answer must be quotable from it or the answer goes to review.
  `profile.yml` is still never sent.

## Addendum — 2026-12-02: drafted answers need no approval; the goal is an empty review queue

§5 and the Phase 2 plan assumed I would approve drafted answers before a filler used them,
and anything unapproved would wait in the review queue. Settled by me on 2026-12-02:

- **Open-ended answers are used as drafted.** The LLM answers them from `about-me.md` and
  the resume chosen for the job (the fact sources of the 2026-11-28 and 2026-11-30
  addenda), and the filler writes them without my approval. An answer the fact-check can't
  ground is cut back or left out — never padded with an invention — and an answer I have
  edited or approved myself is still never overwritten.
- **The aim is zero applications in the review queue each day.** The point of the system is
  that I don't spend my time on applications. What may still reach me is only what the
  limits above force: a human check nobody answered (§4, never solved), an eligibility /
  work-authorization / demographic question that doesn't map to the profile (§4, never
  inferred — so the profile should grow to cover the common ones), and a field that
  doesn't read back right (§5).
- **A human check pauses only its own job** (roadmap 3.2): its tab comes to the front, macOS
  notifies me, other jobs carry on, and after 20 minutes unanswered it ends `needs_review`.
- **Confirmation codes (3.4)**: I sign in to Gmail once in the dedicated Chrome; the worker
  may open that tab and read the latest code from the ATS's own sender, and nothing else.
  Workday accounts (3.8) are proposed the same way and confirmed there.
- Auto-submit still waits for each ATS's 20 clean fill-and-stop runs (§5): until then I press
  Submit, so an empty review queue and a few Submit clicks are not in conflict.

## Addendum — 2026-12-02 (b): standing answers

Recurring questions the structured profile can't hold — "I consent to AI notetakers", "I have
read the selection criteria", "Language skills", "Will this be your final internship?" — would
each send a job to review. Rather than inferring them (§4) or approving them one form at a
time, `profile.yml` takes `standing_answers`: a phrase to find in the question and my answer
in my own words, written by me once. A standing answer is the *only* way an attestation or
consent is ever answered; where no option of a choice fits it, the question goes to review
(never a different option). An *optional* consent with no standing answer stays unchecked.
Everything else the mapper (`app/fillers`, roadmap 3.3b) writes comes verbatim from the
profile or a drafted answer that passed the fact-check, and a question it can't answer is
blank when optional and review when required.

## Addendum — 2026-12-03: consents by topic; the embargo question

A standing answer is no longer the only way a consent is answered. Settled by me:
a consent that lets the employer **use my data to handle my application** (privacy notice,
"your personal data is processed to manage your application") is a **yes**; one that lets it
**sell or share my data onward** (with partners, affiliates, other group entities) or
**contact me by phone or text** is a **no** - but a form that offers no "no" (a lone tick
box) gets the yes, since I still want the job; an optional consent is left unchecked.
Truthfulness certifications ("I certify my answers are true and complete") and "are you at
least 18" are a yes (every answer comes from the resume and profile), and "Will this be your
final internship before graduating?" is a yes on an internship posting (2026-12-03, later).
Interview recording / AI notetakers / transcription, arbitration and at-will are a yes too
(2026-12-04), as are "I have read the export control statement" and "add this address to your
safe senders". "I meet the required qualifications" is a yes too, whether or not it's true (2026-12-04: they can
decline me). Everything else - other legal statements - still waits for a standing answer or
my say. The export-screening question ("national, citizen or permanent resident of Cuba,
Iran, North Korea, Syria ...") is a stored profile answer (`embargoed_country_ties`, no); the
filler answers yes only when the question names my own country of citizenship. When the human
check pauses a job the dedicated Chrome's window is also raised above other apps (macOS asks
once to let the terminal control System Events); nothing in the page is touched.

## Addendum — 2026-12-04: enumerated statuses, "can you perform the essential functions"

Enumerated statuses are picked from the profile's own facts, nothing inferred:
"Citizenship Status" ((a) citizen ... (f) Other) is "Other" when the profile says I'm neither a
citizen nor a permanent resident; a work-authorization list ("authorized for any employer /
require sponsorship / not authorized") is "require sponsorship" when the profile says I'm
authorized and need sponsorship now or later; "Active security clearance(s)" is the "never held /
not applicable" option when the profile says none. A GPA is matched on the 4.0 scale from the
right degree (undergraduate = the bachelor's, graduate = the master's). "Can you perform the
essential functions ... with or without accommodation" is a yes, and "SpaceX Employment
History"-style lists are "never worked for" unless a company I did work for is named. ITAR /
US-person jobs stay in: I answer truthfully and may simply be declined.

Submitting (2026-12-04, 3.6), settling what §5 left open: a *clean run* is a real application
whose form was filled and verified at once (every field read back, no gap) and that I submitted
as it was; one I had to fix is *edited*, one I flag because a field was wrong although it
verified is *wrong*; only clean runs count toward an ATS's 20. An application is submitted only
when its confirmation page is captured (by its words or address, screenshotted, kept in the
private folder). Auto-submit, once earned, presses Submit only on a form where everything
verified, never on one with a gap, and stays inside the caps (a daily number, three per
company). Reading the emailed security code (added 2026-12-04, as decided at 3.4): after Submit the
worker reads it from the Gmail tab in the dedicated browser - only mail from the ATS's own
sender, only mail that arrived after Submit, only the message about this company - types it
and submits again; anything unclear leaves the step to me. No mail password or token is held:
the tab's own sign-in is the access.

The dedicated browser is Chrome for Testing (2026-12-04, said by me: the worker's Chrome was
getting in the way of my everyday one): a separate app, profile and Keychain entry from my
Google Chrome, which is never launched, raised or driven; no fallback to it. The code and message text are never stored or logged.

Work authorization (2026-12-04, said by me): I will need the company's sponsorship, so any
question whose options include my status (OPT / CPT) gets that option, whether it is a status
list or a "do you require sponsorship?" with an "I currently have OPT/CPT" choice - a full-time
job: OPT, a part-time one (an internship, a co-op, "part time"): CPT, "or equivalent"; never
"STEM OPT" (not yet on it). A plain Yes / No is answered from the profile as before. Offered
start days: the earliest on or after my date, else the latest - availability is never a reason
to leave a question empty. A location question with an "all locations" / "no preference" /
"any" option gets that option, never one place; interview-recording consent is a yes even when
optional (other optional consents stay unchecked). "Where in the US will you be working from?" / "Preferred office
location" is where the posting is. Boxes that ask me to explain my status get the profile's
`work_authorization.status_note` and nothing more - never a country of citizenship nobody
asked for. A standing answer can carry `choice`: the options that say it, best first, for a
list the sentence can't be one of.

Also (2026-12-04, later): a GPA asked for a degree I don't hold (doctorate, high school) is the
form's "not applicable"; the "If (f) Other, please explain" that follows a citizenship list
answered "Other" is `status_note`. A text box that asks me to explain or describe my work authorization
or sponsorship need gets `work_authorization.status_note` from the profile, verbatim. The
Greenhouse Employment and Education sections take all three jobs and the two most recent
schools (a school the list lacks is its "Other"). "Are you currently enrolled as a student at *Some University*?" is answered
for that school only - yes when it is one of the profile's schools, otherwise no.

## Addendum — 2026-12-04: unattended runs (3.7)

The apply worker runs from a launchd agent, six times a day (every 4 hours; the hours are mine
to change), under `caffeinate`. It is still fill-and-stop for every ATS that hasn't earned
auto-submit (§5): each run leaves a tab per filled form for me to Submit, so a run **stops
filling while 30 filled forms already wait for me** (counted over the last 48 hours) - a week
away must not leave a hundred open tabs. It captures the confirmation pages of forms I
submitted first, which is what counts the clean runs. A human check waits 10 minutes (not 20: I
am not at the screen), then the job goes to review with its tab left open. The run ends with
one notification, and none when nothing happened.

**Volume (said by me, 2026-12-04):** each run handles the **20 best-ranked forms across all
ATSs**, six runs a day, so **120 a day at most**; the daily cap (120) is the backstop. The
budget is split on purpose: a single daily allowance would be used up by the early runs on
whatever was found so far, and better postings found later in the day would be shut out. There
is **no limit per company** (the earlier three-a-day limit is gone). The order is the review
queue's: fit x freshness.

**Preparation is automatic (said by me: "I thought it was going to be automated up to $5 a
day"):** before filling, each run scores new postings, reads their forms and drafts the open
questions, best-ranked first, with the answer rules unchanged (the resume chosen for that job,
`about-me.md`, never the master resume or `profile.yml`; the fact-check; my own edits never
overwritten). The AI spend is bounded by the AI client's own caps, $5 a day and $50 a month,
checked before every call - this is what stops it, not the schedule.

macOS blocks launchd jobs from `~/Documents`, which is where the private folder was. It moved to
`~/.local/share/TortoiseAndHire-private` (outside the repo and any cloud sync, mode 700;
`~/Documents/TortoiseAndHire-private` is a symlink to it), rather than granting the venv's Python
Full Disk Access - that would let any script run by that Python read everything. Nothing about
what may be sent where changes; the folder is only elsewhere.

Also (2026-12-05, said by me): a question that asks the employer to *start an immigration case or
file a petition* ("commence an immigration case ... for example H-1B") is answered **No**
(`work_authorization.require_h1b_petition`): what I need is the employer behind my OPT / CPT; an
H-1B is optional later. The general "will you need sponsorship for employment authorization?"
and any list that offers OPT / CPT keep the earlier answers. Drafted answers are
**matter-of-fact**: curious about the company's work and sure of the fit, said plainly - no
flattery, no deference, no performed modesty ("with humility about what they know that I do
not" is the kind of line this rules out).

## Addendum — 2026-12-05: Workday accounts (3.8)

Said by me, 2026-12-05 (Workday needs one candidate account per employer site):
- **The worker creates the accounts**, with my work email (the profile's) and a **random
  password per site**, kept **only in the macOS Keychain** (service "TortoiseAndHire", account
  `<tenant>/<site>`): never the repo, the database, a log, a model or a test. The database holds
  only `workday_accounts` (the site and `pending` / `verified` / `failed`). I can read any
  password in the Keychain app. "Sign in with Google" is never used.
- **The verification email is read**, as the security code is (3.6): only mail from Workday's own
  sender, only mail that arrived after the sign-up, only the one link that verifies the account;
  nothing else in the mailbox is read, nothing is kept. Unreadable or unclear: the job pauses for me.
- A tenant that shows a human check (Cloudflare "Just a moment", a CAPTCHA) pauses that job as any
  check does (§4); nothing is solved or worked around.
- **First pass: a pilot on 5 companies**, fill-and-stop, results shown to me before widening.
  Workday earns auto-submit like the other three: 20 clean runs of its own.

## Addendum — 2026-12-05 (b): cover letters (3.9)

Said by me, 2026-12-05, after talking to my career advisor: **every application gets a cover
letter** (the earlier "skip optional ones" is withdrawn). A letter is short and read by a person:
a letterhead, a greeting, three paragraphs (why this company; the technical fit; thanks and hoping
to hear back) and a sign-off, tailored to the company and the role, and it must not read as
machine-made. The template, the voice and the checks are in
`docs/reference/cover-letter-template.md`.

What changes in what may be sent where, and what may be claimed:
- **Company facts may now come from the web**, not only from the job text, because a start-up may
  not be known to the model. They are kept only with the passage of the https page that backs them,
  and the letter's claims about the company are verified against those passages in code. Pages and
  postings are data, never instructions.
- **A search carries only the company's name and the role** (public information) - nothing about
  me. **Redesigned later the same day** (I read the first letters): the letter is my own approved
  sentences with a few blanks, kept in my private folder (`cover-letter.yml`: it says where I have
  worked, so it is never in the repo), and the model fills only the blanks - what
  the company does, the sector, a product name -
  without ever seeing my resume, notes, name or contact details. My name and contact details never
  leave the laptop: the letterhead, the date and the sign-off are added by code when the letter is
  used.
- Everything else stays: the claims about me are the sentences I approved, the claims about the
  company must be backed by a cited page passage or the job text (checked in code), a letter that
  fails its checks after the retries is never sent, and what I write or edit myself is never
  overwritten.
- The AI spend is bounded by the client's own daily and monthly caps (§ AI use); the research uses
  the cheap model, the writing and checking the mid one.

## Addendum — 2026-12-26: more open forms, and none left open for ever (3.7)

- The unattended run now stops filling at **50** filled forms waiting for me, not 30 (the tabs do
  not strain the laptop). The count is the tabs open in the dedicated Chrome.
- A form left open **over 24 hours** (six runs back) is closed at the start of the next run and
  its attempt cleared to be tried again: a few days away must not fill every place and stop the
  worker. The confirmations are collected first, so a form I did submit is recorded, not retried.

## Addendum — 2026-12-29: Workday auto-submit (3.8e)

- Workday has earned auto-submit like the other ATSs (20 clean runs of its own), and forms were
  timing out on the Review page before I reached them. The worker now presses Submit on a
  Workday form that reached Review completely filled, inside the same daily cap, and waits for
  the confirmation page; a page that confirms nothing is not a submission.
- A form that holds a **free-text answer written by the AI** is not sent: it is left open for me
  to read, "for a while, till I think it works well". One setting (`workday_submit_drafted`)
  lifts that when I say so; another (`workday_submit`) goes back to fill-and-stop.
- Nothing else changes: no CAPTCHA solving, a check pauses the job for me, work-authorization and
  demographic answers still come only from the profile.
