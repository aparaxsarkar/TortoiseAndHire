# Reference: which AI model gives the best return for the auto-apply pipeline (2026-11-27)

**Decided 2026-11-27:** Claude Sonnet 5.5 for drafting and fact-checking,
Claude Haiku 5.5 for the resume judge, a $50 a month cap (roadmap 2.5).

Input to the open decision *"AI provider + monthly budget"* (roadmap 2.5). Prices
were read from each provider's own pricing page on 2026-11-27 (sources at the
end); they change often, so re-check before relying on a figure. Written by
Claude (an Anthropic model), which is one of the options compared - see
*Bias* below.

## What the model will do, per application

| Call | Roadmap | Cached prefix (same every call) | Fresh input | Output (incl. thinking) |
|---|---|---|---|---|
| Resume judge: score the shortlisted resumes against the posting | 2.5b | instructions + resumes ≈ 5,000 tokens | posting ≈ 1,850 | ≈ 750 |
| Draft the free-text answers | 2.6 | instructions + master resume + profile facts ≈ 3,800 | posting + questions ≈ 2,050 | ≈ 1,500 |
| Fact-check the draft against the sources | 2.6 | ≈ 3,400 | draft ≈ 600 | ≈ 600 |
| *Later:* tailor the resume + fresh-context review | 4.2 | ≈ 5,600 | ≈ 6,850 | ≈ 3,300 |

Posting size is measured: ready postings have a median description of 5,273
characters (≈ 1,750 tokens), p90 8,049. Resume sizes are typical one-page /
two-page figures (the PDFs weren't parsed). The table assumes every
application drafts answers - an upper bound.

Two discounts apply to every provider compared except DeepSeek: **Batch** (−50 %,
results within hours - fine, since `prepare` runs between applying sessions)
and **prompt caching** (the fixed prefix costs 5–10 % of the input price on a
cache hit). The figures below take the cheaper of live + cache and batch + cache.

## Cost

| Model | $ / application (judge + draft + check) | $ / month at 60 a day | + tailoring later, $ / month |
|---|---|---|---|
| Claude Haiku 5.5 · OpenAI gpt-6-luna | 0.001 | ≈ 2 | ≈ 2 |
| DeepSeek flash (peak rate, no batch discount) | 0.005 | ≈ 9 | ≈ 11 |
| OpenAI gpt-6.1-terra | 0.010 | ≈ 17 | ≈ 21 |
| Gemini 4 Hydrogen | 0.015 | ≈ 26 | ≈ 32 |
| Gemini 3.8 Flash (price from 2027-01-01) | 0.015 | ≈ 27 | ≈ 32 |
| DeepSeek V4 Pro (peak rate, no batch discount) | 0.018 | ≈ 32 | ≈ 40 |
| **Claude Sonnet 5.5 · OpenAI gpt-6.2-sol** | **0.019** | **≈ 35** | ≈ 43 |
| Claude Opus 5.5 · Gemini 4 Carbon (price from 2026-12-01) | 0.039 | ≈ 70 | ≈ 85 |
| Claude Fable 5.2 · OpenAI gpt-6.2-astra | 0.077 | ≈ 140 | ≈ 170 |

Mixing models per task is cheaper than one model for everything: the judge is a
small, constrained choice, the drafting is what a recruiter reads. **Haiku 5.5
for the judge + Sonnet 5.5 for drafting and fact-checking ≈ $0.014 per
application, ≈ $25 a month at 60 a day.**

## Quality

- Public leaderboards don't settle it. In November 2026 they disagree on the
  order and mix index versions, and their "hallucination" scores measure
  answering knowledge questions without inventing - not writing from facts
  handed over in the prompt, which is this pipeline's job (and the fact-check
  pass plus "no invented facts" exist for exactly that).
- What does matter here: instruction following, staying inside the given
  facts, and plain, specific prose. The cheapest tier is the weakest on all
  three. The step from small to mid tier is the large one; mid to top costs
  2× for a smaller gain on short, grounded answers. Tailoring a whole resume
  (4.2) is the one task where the top tier may earn its price - measure it then.
- Cost of a bad answer vs. a good one: a mid-tier model costs ≈ $0.02 per
  application. One extra interview a month from better answers pays for a year
  of it.

## Privacy (resume text and profile facts go into the prompts)

| Provider | Trains on API / paid-tier data? | Where |
|---|---|---|
| Anthropic | No, by default (commercial terms) | US / global |
| OpenAI | No, by default for the API | US / global |
| Google (paid tier) | No - "Paid-tier prompts and responses are not used to improve Google products" | global |
| DeepSeek | Policy (updated 2026-02-10) says user input may be used to "train and improve our technology" and does not explain the opt-out for API customers | "stored in People's Republic of China" |

DeepSeek is ruled out for this data.

## Recommendation

- **Mid tier, mixed per task:** a strong mid-tier model for drafting and
  fact-checking, a small model for the resume judge, always through the Batch
  API with the fixed prefix cached. Default pick: Claude Sonnet 5.5 + Claude
  Haiku 5.5, ≈ $25 a month. Equal or near-equal alternatives: OpenAI
  gpt-6.2-sol (same price), Gemini 4 Hydrogen (≈ 25 % cheaper).
- **Budget:** a hard cap of $50 a month ($1.70 a day) in the `llm_calls`
  ledger (roadmap 2.5) - twice the estimate, for long postings and retries.
  Revisit at 4.2, when tailoring roughly doubles the spend.
- **Decide between the mid-tier candidates by measurement, not by
  leaderboard:** a small bake-off on this pipeline's own task - a made-up
  resume, ~20 real public postings, each candidate drafts and fact-checks,
  outputs graded blind. Under $2 in API calls; needs a key for each provider
  tried.
- Only judge the postings you'll actually apply to (best ~1,000 first, roadmap
  2.7), not the whole backlog - and the judge has nothing to choose between
  until the `sde` and `ml` resumes differ (today they are the same file).

## Bias

This note was written by a Claude model and recommends Claude by default.
The prices are the providers' own; the quality judgment is not measured here.
That is why the bake-off above is the deciding step, and why the AI port is
provider-agnostic (ADR-0014 §6): switching later is a configuration change.

## Sources (read 2026-11-27)

- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
- OpenAI: https://developers.openai.com/api/docs/pricing
- Google: https://aistudio.google.com/docs/pricing
- DeepSeek pricing: https://api-docs.deepseek.com/quick_start/pricing
- DeepSeek privacy policy: https://cdn.deepseek.com/policies/en-US/deepseek-privacy-policy.html
- Leaderboard disagreement (secondary sources): https://officechai.com/ai/gpt-6-2-astra-artificial-analysis-intelligence-index/ ·
  https://benchlm.ai/benchmarks/omnisciencehallucinationrate · https://suprmind.ai/hub/ai-hallucination-rates-and-benchmarks/
