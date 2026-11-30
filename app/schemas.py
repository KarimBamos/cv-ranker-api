from typing import Any
from pydantic import BaseModel, EmailStr, Field


class ProjectCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    code: str = Field(default="", max_length=40)
    description: str = Field(default="", max_length=400)


class CriterionInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    weight: float = Field(..., gt=0.0, le=100.0)
    description: str = Field(default="", max_length=400)


class JobProfileCreateRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=140)
    project_key: str = Field(..., min_length=1, max_length=80)
    department: str = Field(default="Général", max_length=100)
    description: str = Field(default="", max_length=500)
    criteria: list[CriterionInput] = Field(..., min_length=2)


class ApplicationSubmitResponse(BaseModel):
    application_id: str
    status: str
    role_title: str
    weighted_score: float | None = None
    extraction_warning: str | None = None
    report: dict[str, Any] | None = None


class RankedCandidateItem(BaseModel):
    rank: int
    application_id: str
    candidate_name: str
    weighted_score: float
    raw_criteria_mean: float | None = None
    weighted_vs_raw_delta: float | None = None
    confidence_level: str = "MODÉRÉE"
    recommended_next_step: str = "REVIEW_MANUALLY"
    submitted_at_utc: str