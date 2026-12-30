"""Входные данные редактора и очереди экспертной сверки."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..hypotheses.import_guidelines import EvidenceLevel, Guideline


class PdfIssue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(strict=True, gt=0, le=1000)
    reason: Literal["missing", "source", "boundary", "metadata", "unreadable"]
    quote: str | None = Field(default=None, max_length=550, pattern=r"^[^\x00]*$")


class Basis(BaseModel):
    model_config = ConfigDict(extra="forbid")
    previous: str | None = Field(max_length=32)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    document: Guideline
    source_edition: str | None = Field(default=None, max_length=32)
    reason: str = Field(default="", max_length=500)
    pdf_issues: list[PdfIssue] = Field(default_factory=list, max_length=10000)


class Draft(Basis):
    kind: Literal["edit", "import"]
    id: UUID | None = None
    version: int | None = Field(default=None, strict=True, ge=1)
    original: Guideline
    reviewed_ids: list[str] = Field(default_factory=list, max_length=10000)


class Import(Basis):
    verified: StrictBool
    confirm_incomplete_check: StrictBool = False
    confirm_not_stated: StrictBool = False
    confirm_pdf_issues: StrictBool = False
    kind: Literal["edit", "import", "restore"] = "import"
    draft_id: UUID | None = None
    draft_version: int | None = Field(default=None, strict=True, ge=1)


class Discard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(strict=True, ge=1)


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    edition_id: str | None = Field(default=None, min_length=1, max_length=32)
    draft_id: UUID | None = None
    draft_version: int | None = Field(default=None, strict=True, ge=1)
    route_revision: str = Field(max_length=64)
    confirmed: StrictBool


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume"]
    route_revision: str | None = None
    confirmed: StrictBool = False


class Details(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    section: str = Field(min_length=1, max_length=1024)
    section_no: str = Field(min_length=1, max_length=48)
    uur: Literal["A", "B", "C", "А", "В", "С"]
    udd: EvidenceLevel


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[0-9]{1,4}-[0-9]{1,5}(?:-K[0-9]{1,10})?$")
    action: Literal["apply", "reject", "reviewed", "undo"]
    draft_version: int | None = Field(default=None, strict=True, ge=1)
    updated_at: datetime
    details: Details | None = None
