# Data model

The schema as of migration 0009 (`migrations/versions/`: 0001 initial schema, 0002
`target_scans`, 0003 `application_packets`, 0004 `llm_calls`, 0005 the resume judge's
columns on `application_packets`, 0006 `application_forms` + `answer_drafts`, 0007 the
review queue: my edits / approvals on `answer_drafts`, `queue_skips`, `updated_via`
`review`; 0008 `judge_labels`; 0009 `apply_attempts`, `updated_via` `autoapply`).
The ORM models are in `app/models/`; the enums and their `CHECK` helper are in
`app/models/enums.py`. Constraint names follow the convention in `app/db/base.py`, so
`alembic check` (models == migration) and the schema tests can rely on them.

## Entities

```mermaid
erDiagram
    COMPANIES ||--o{ JOBS : employs
    SOURCES ||--o{ SOURCE_POSTINGS : originates
    SOURCES ||--o{ FILTERED_POSTINGS : "screened out"
    SOURCES ||--o{ INGESTION_RUNS : "scanned by"
    SOURCES ||--o{ TARGET_SCANS : "boards of"
    JOBS ||--o{ SOURCE_POSTINGS : "seen as"
    JOBS ||--|| APPLICATIONS : "tracked by"
    JOBS ||--o| APPLICATION_PACKETS : "prepared as"
    JOBS ||--o| APPLICATION_FORMS : "form read ahead"
    JOBS ||--o{ ANSWER_DRAFTS : "drafted answers"
    JOBS ||--o| QUEUE_SKIPS : "skipped by me"
    JOBS ||--o| JUDGE_LABELS : "in the judge's test set"
    JOBS ||--o{ APPLY_ATTEMPTS : "tried"
    JOBS |o--o{ LLM_CALLS : "costs"
    INGESTION_RUNS ||--o{ INGESTION_ERRORS : records
    INGESTION_RUNS |o--o{ SOURCE_POSTINGS : "last touched"
    APPLICATION_IMPORT_RUNS

    COMPANIES {
        uuid id PK
        text normalized_name UK
        text name
        text domain "nullable"
    }
    SOURCES {
        smallint id PK
        text slug UK "greenhouse | lever | ashby | workday | simplify"
        text display_name
    }
    JOBS {
        uuid id PK
        uuid company_id FK "-> companies, RESTRICT"
        text title
        text normalized_title
        timestamptz posted_at "nullable"
        timestamptz first_seen_at
        timestamptz last_seen_at
        text status "CHECK open|closed|unknown"
    }
    SOURCE_POSTINGS {
        uuid id PK
        smallint source_id FK "-> sources, RESTRICT"
        uuid job_id FK "-> jobs, RESTRICT"
        text source_job_id "nullable"
        text canonical_url
        text dedup_key "= coalesce(source_job_id, canonical_url)"
        jsonb raw_payload
        text content_hash
        uuid last_run_id FK "-> ingestion_runs, SET NULL, nullable"
    }
    FILTERED_POSTINGS {
        uuid id PK
        smallint source_id FK "-> sources, RESTRICT"
        text dedup_key
        jsonb reasons
        text ruleset_version
        jsonb raw_payload "nullable"
    }
    APPLICATIONS {
        uuid id PK
        uuid job_id FK "-> jobs, RESTRICT, UNIQUE (1:1)"
        bool applied
        text networking "CHECK"
        text outcome "CHECK"
        text application_url "nullable, user override"
        int revision "bumped every write"
        text updated_via "CHECK api|admin_ui|excel_import|review|autoapply"
    }
    APPLICATION_PACKETS {
        uuid id PK
        uuid job_id FK "-> jobs, RESTRICT, UNIQUE (1:1)"
        text status "CHECK ready|review|blocked|skipped"
        text resume_key "sde|ml|cv|research - no CHECK, areas will grow"
        text_array shortlist
        smallint fit_score
        text fit_band
        text eligibility
        jsonb reasons "names profile skills - laptop DB only"
        text packet_rules
        text resume_rules
        text fit_rules
        text eligibility_rules
        timestamptz prepared_at
        text judge_status "NULL | CHECK judged|single|no_posting|not_sent|failed"
        text judged_resume "the judge's pick - used instead of resume_key when set"
        jsonb judge "labels, scores, one-line reasons, model, cost - laptop DB only"
        text judge_version "prompt version + digest of the resume texts"
        timestamptz judged_at
    }
    APPLICATION_FORMS {
        uuid id PK
        uuid job_id FK "-> jobs, RESTRICT, UNIQUE (1:1)"
        text ats "greenhouse"
        jsonb questions "FormQuestion + kind, max_words, max_chars - the employer's text"
        text classifier_version
        timestamptz fetched_at
    }
    ANSWER_DRAFTS {
        uuid id PK
        uuid job_id FK "-> jobs, RESTRICT"
        text question_key "UNIQUE with job_id"
        text label
        text kind "essay|cover_letter"
        bool required
        text answer "drafted from the resume - laptop DB only"
        text status "CHECK ok|review|failed"
        jsonb details "claims + quotes, unsupported, problems, first round, revised"
        text resume_key
        text draft_version
        text final_answer "nullable - my edit on the review page"
        timestamptz approved_at "nullable - when I approved it"
        timestamptz created_at
        timestamptz updated_at
    }
    APPLY_ATTEMPTS {
        uuid id PK
        uuid job_id FK "-> jobs, RESTRICT"
        text ats "greenhouse|lever|ashby|workday|fixture"
        text url
        text status "CHECK queued|filled|needs_review|submitted|failed|skipped"
        text resume_key "nullable"
        jsonb fields "per-field audit: key, kind, source, written, verified, length - never a value"
        jsonb screenshots "file names under the private folder"
        text error "nullable"
        timestamptz started_at
        timestamptz finished_at "nullable"
    }
    JUDGE_LABELS {
        uuid job_id PK "-> jobs, RESTRICT"
        text_array options "the distinct resumes compared, at sampling"
        text choice "nullable: mine - a resume, or either"
        timestamptz sampled_at
        timestamptz labelled_at "nullable"
    }
    QUEUE_SKIPS {
        uuid job_id PK "-> jobs, RESTRICT"
        text reason "nullable, mine"
        timestamptz skipped_at
    }
    LLM_CALLS {
        uuid id PK
        timestamptz created_at
        timestamptz settled_at "batch items"
        text purpose "judge|draft|factcheck|..."
        text provider
        text model
        text served_model "a fallback may differ"
        uuid job_id FK "-> jobs, SET NULL"
        text cache_key "hash of the whole request - the prompt itself is not stored"
        text prompt_version
        text status "CHECK pending|ok|refused|error"
        bool batch
        text batch_id
        text custom_id
        int input_tokens
        int cache_write_tokens
        int cache_read_tokens
        int output_tokens
        numeric cost_usd
        numeric reserved_usd "pending batch items"
        text response_text "laptop DB only"
    }
    INGESTION_RUNS {
        uuid id PK
        smallint source_id FK "-> sources, RESTRICT"
        text trigger "CHECK manual_api|cli|scheduled"
        text status "CHECK running|success|partial|failed|skipped"
        jsonb stats
        timestamptz started_at
        timestamptz finished_at "nullable"
    }
    INGESTION_ERRORS {
        uuid id PK
        uuid run_id FK "-> ingestion_runs, CASCADE"
        text stage "CHECK fetch|parse|validate|identity|relevance|persist"
        text error_type
        text message
    }
    TARGET_SCANS {
        smallint source_id PK "-> sources, RESTRICT"
        text target PK "a board: token / account / tenant:shard:site / list"
        timestamptz last_success_at "watermark; nullable"
        text ruleset_version "at that success"
        timestamptz last_full_at
        int consecutive_failures
        text last_error
    }
    APPLICATION_IMPORT_RUNS {
        uuid id PK
        text filename
        bool committed
        jsonb stats
        jsonb report
    }
```

## Load-bearing constraints

| Constraint | Table | Purpose |
|---|---|---|
| `uq_source_postings_source_id_dedup_key` | `source_postings` | ADR-0002 idempotency anchor |
| `uq_source_postings_source_job_id_partial` | `source_postings` | partial `UNIQUE (source_id, source_job_id) WHERE source_job_id IS NOT NULL` — backs up the anchor when the provider gives an id |
| `uq_filtered_postings_source_id_dedup_key` | `filtered_postings` | same dedup discipline for the reject ledger (ADR-0009) |
| `uq_applications_job_id` | `applications` | 1:1 with `jobs` |
| `fk_applications_job_id_jobs` (`ON DELETE RESTRICT`) | `applications` | ADR-0011 — a tracked job can't be deleted |
| `uq_application_packets_job_id` | `application_packets` | one packet per job — what makes `prepare` idempotent (`ON CONFLICT DO NOTHING`) |
| `fk_application_packets_job_id_jobs` (`ON DELETE RESTRICT`) | `application_packets` | a prepared job can't be deleted; only `PrepareService` writes the table, ingestion never does (ADR-0011's write-ownership, extended) |
| `ix_application_packets_status_fit_score` | `application_packets` | the review queue reads "ready, best first" (roadmap 2.7); the resume judge works best fit first too |
| `ck_application_packets_judge_status` | `application_packets` | the judge's outcomes (2.5b); NULL = not judged. Only `JudgeService` writes the `judge_*` columns; a rebuild by `PrepareService` clears them (the shortlist may have changed) |
| `uq_application_forms_job_id` · `fk_application_forms_job_id_jobs` (`RESTRICT`) | `application_forms` | one stored form per job; only `DraftService` writes it |
| `uq_answer_drafts_job_id_question_key` · `fk_answer_drafts_job_id_jobs` (`RESTRICT`) | `answer_drafts` | one draft per question — re-running never duplicates; only `DraftService` writes it |
| `ck_answer_drafts_draft_status` · `ix_answer_drafts_status` | `answer_drafts` | `ok` / `review` / `failed` (mirrors `app.drafting.answers.AnswerStatus`); the review queue reads by status (2.7) |
| `answer_drafts.final_answer` / `approved_at` | `answer_drafts` | mine (2.7): only `ReviewService` writes them, and `DraftService` never redrafts a question that has either (its upsert carries `WHERE final_answer IS NULL AND approved_at IS NULL`). The answer to send is `final_answer` when set |
| `ck_apply_attempts_attempt_status` · `fk_apply_attempts_job_id_jobs` (`RESTRICT`) · `ix_apply_attempts_job_id` / `_status` | `apply_attempts` | one row per try at a form (3.1); statuses mirror `app.applying.AttemptStatus`; only `ApplyService` writes it, and a job becomes applied only through `write_application(via="autoapply")` when an attempt reaches `submitted` |
| `pk_judge_labels` · `fk_judge_labels_job_id_jobs` (`RESTRICT`) | `judge_labels` | the resume judge's test set (2.8): drawn once so later judging can't shift it; `choice` is mine. Only `JudgeEvalService` writes it |
| `pk_queue_skips` · `fk_queue_skips_job_id_jobs` (`RESTRICT`) | `queue_skips` | a job I skipped on the review page; its own table so `prepare --refresh` (which rebuilds packets) can't undo it; only `ReviewService` writes it |
| `fk_llm_calls_job_id_jobs` (`ON DELETE SET NULL`) | `llm_calls` | what was spent stays on the books when a job goes; only `RepositoryLedger` writes the table |
| `uq_llm_calls_batch_id_custom_id` (partial, `batch_id IS NOT NULL`) | `llm_calls` | one ledger row per batch item — settling one can't touch another |
| `ix_llm_calls_created_at` · `ix_llm_calls_cache_key` | `llm_calls` | the spend-cap sums and the response-cache lookup |
| `fk_ingestion_errors_run_id_ingestion_runs` (`ON DELETE CASCADE`) | `ingestion_errors` | the one intentional cascade |
| every `ck_*` | various | enum values enforced in the DB, sourced from `app/models/enums.py` |
| *(none)* | — | **zero triggers** — asserted by a schema test (ADR-0011) |

## Conventions

- **UUID primary keys**, generated app-side (`default=uuid.uuid4`) so ORM objects have an
  id before flush. `sources` is the exception: a small `SMALLINT` identity, since it is a
  fixed 4-row lookup seeded by `scripts/seed_sources.py`.
- **`created_at` / `updated_at`** via `CreatedAtMixin` / `TimestampMixin`;
  `server_default now()`, and `updated_at` bumped by SQLAlchemy `onupdate` (not a trigger).
- **Timestamps** are `TIMESTAMP WITH TIME ZONE`.
- The **full-text (GIN) index** for job search is deliberately *not* here — it serves the
  `/jobs?q=` endpoint and lands with search (day 8).
