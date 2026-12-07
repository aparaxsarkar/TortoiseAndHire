"""ORM models. Importing this package registers every table on `Base.metadata`
(Alembic's env.py relies on that).
"""

from __future__ import annotations

from app.db.base import Base
from app.models.answer_draft import AnswerDraft
from app.models.application import Application
from app.models.application_form import ApplicationForm
from app.models.application_import_run import ApplicationImportRun
from app.models.application_packet import ApplicationPacket
from app.models.apply_attempt import ApplyAttempt
from app.models.company import Company
from app.models.company_hold import CompanyHold
from app.models.cover import CompanyResearch, CoverLetter
from app.models.filtered_posting import FilteredPosting
from app.models.ingestion_error import IngestionError
from app.models.ingestion_run import IngestionRun
from app.models.job import Job
from app.models.judge_label import JudgeLabel
from app.models.llm_call import LlmCall
from app.models.queue_skip import QueueSkip
from app.models.source import Source
from app.models.source_posting import SourcePosting
from app.models.target_scan import TargetScan
from app.models.workday_account import WorkdayAccount

__all__ = [
    "AnswerDraft",
    "Application",
    "ApplyAttempt",
    "ApplicationForm",
    "ApplicationImportRun",
    "ApplicationPacket",
    "Base",
    "Company",
    "CompanyHold",
    "CompanyResearch",
    "CoverLetter",
    "FilteredPosting",
    "IngestionError",
    "IngestionRun",
    "Job",
    "JudgeLabel",
    "LlmCall",
    "QueueSkip",
    "Source",
    "SourcePosting",
    "TargetScan",
    "WorkdayAccount",
]
