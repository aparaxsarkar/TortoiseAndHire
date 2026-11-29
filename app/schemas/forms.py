"""An application form's questions, as a source adapter reads them (roadmap 2.6).

Only Greenhouse publishes its form before it is opened (`?questions=true` on the
public job endpoint); the other ATSs' questions are read from the live form in
Phase 3. Either way they arrive in this shape, and `app.drafting` decides what
each one is.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class FormQuestion(BaseModel):
    key: str  # the form's own field name ("question_123", "cover_letter") - stable per form
    label: str
    required: bool = False
    field_types: tuple[str, ...] = ()  # "input_text", "textarea", "input_file", "multi_value_*"
    description: str | None = None  # the help text under the label, as plain text
    options: tuple[str, ...] = Field(default=())  # a select's choices
