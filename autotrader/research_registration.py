"""Phase 2A registration bound into the existing research journal metadata."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from autotrader.acquisition_policy import Scope, encoded, guard, sha


class Registration(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    version: Literal[1]
    hypothesis_id: str = Field(min_length=1)
    economic_thesis: str = Field(min_length=1)
    estimand: str = Field(min_length=1)
    null: str = Field(min_length=1)
    alternative: str = Field(min_length=1)
    meaningful_effect: float = Field(gt=0, allow_inf_nan=False)
    dataset_identity: str = Field(min_length=1)
    window: Scope
    feature_availability: str = Field(min_length=1)
    model: str = Field(min_length=1)
    parameter_space: str = Field(min_length=1)
    horizon: str = Field(min_length=1)
    max_evaluations: int = Field(gt=0, strict=True)
    multiplicity_family: str = Field(min_length=1)
    statistical_method: str = Field(min_length=1)
    power_analysis: str = Field(min_length=1)
    benchmark: str = Field(min_length=1)
    cost_assumptions: str = Field(min_length=1)
    validation: str = Field(min_length=1)
    invalidation: str = Field(min_length=1)
    qualification: Literal["diagnostic_only"]


def register_plan(value) -> dict:
    registration = Registration.model_validate(value)
    guard(registration.window)
    document = registration.model_dump(mode="json")
    return {"registration": document, "sha256": sha(encoded(document))}


def verify_registration(envelope) -> Registration:
    if not isinstance(envelope, dict) or "registration" not in envelope:
        raise ValueError("Phase 2 requires a research registration")
    if register_plan(envelope["registration"]) != envelope:
        raise ValueError("Registration digest or normalized content mismatch")
    return Registration.model_validate(envelope["registration"])


def managed_registration(metadata) -> Registration | None:
    # Legacy journals remain readable and have no Phase 2 eligibility.
    if metadata.get("research_phase") != "2A" and not {"phase2_registration", "phase2_dataset"} & metadata.keys():
        return None
    registration = verify_registration(metadata.get("phase2_registration"))
    if metadata.get("phase2_dataset") != registration.dataset_identity:
        raise ValueError("Experiment dataset disagrees with registration")
    return registration
