"""Change Impact & Risk Analyzer API.

Advisory-only endpoints. Both endpoints are read-only: they analyze scenarios
against the knowledge base and never modify policies, records, documents,
permissions, or systems. Every response carries ``human_approval_required``
so clients cannot treat the result as authorization to act.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.services.change_impact_service import (
    analyze_change_impact,
    compare_change_scenarios,
)
from backend.services.security_service import get_current_user

router = APIRouter(prefix="/impact", tags=["Change Impact"])


class ChangeImpactRequest(BaseModel):
    scenario: str | None = None
    current_document: str | None = None
    proposed_document: str | None = None
    collection_id: str = "enterprise"

    @field_validator("scenario", "current_document", "proposed_document")
    @classmethod
    def _not_blank_when_present(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


class ScenarioComparisonRequest(BaseModel):
    current_scenario: str
    alternatives: list[str] = Field(min_length=2)
    current_document: str | None = None
    proposed_documents: list[str] | None = None
    collection_id: str = "enterprise"

    @field_validator("current_scenario", "alternatives")
    @classmethod
    def _not_blank(cls, value):
        items = value if isinstance(value, list) else [value]
        if any(not item.strip() for item in items):
            raise ValueError("must not be blank")
        return value


@router.post("/analyze")
def analyze_impact(
    request: ChangeImpactRequest,
    user: dict = Depends(get_current_user),
) -> dict:
    if not (request.scenario and request.scenario.strip()) and not (
        request.current_document and request.proposed_document
    ):
        raise HTTPException(
            status_code=422,
            detail="Provide a scenario description, or both current and proposed document versions.",
        )
    try:
        return analyze_change_impact(
            request.scenario or "",
            current_document=request.current_document,
            proposed_document=request.proposed_document,
            collection_id=request.collection_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/compare")
def compare_impact_scenarios(
    request: ScenarioComparisonRequest,
    user: dict = Depends(get_current_user),
) -> dict:
    try:
        return compare_change_scenarios(
            request.current_scenario,
            request.alternatives,
            current_document=request.current_document,
            proposed_documents=request.proposed_documents,
            collection_id=request.collection_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
