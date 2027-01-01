"""Pydantic data models for the Autonomous Lead Enrichment Agent."""

from typing import Literal, Optional
from pydantic import BaseModel, Field


class LeadershipMember(BaseModel):
    """Represents a key leadership or team member extracted from a company site."""

    name: str = Field(..., description="Full name of the person.")
    role: str = Field(..., description="Job title or role at the company.")
    linkedin_url: Optional[str] = Field(
        default=None,
        description="Public LinkedIn profile URL if explicitly found on the site.",
    )


class LLMExtractionResult(BaseModel):
    """Strict structured output schema returned by the LLM."""

    company_overview: str = Field(
        ...,
        description="Concise 2-sentence summary of what the company does.",
    )
    target_audience_icp: str = Field(
        ...,
        description="Target audience or Ideal Customer Profile (ICP) the product is built for.",
    )
    contact_points: list[str] = Field(
        default_factory=list,
        description="Generic or public email addresses found on the site (e.g., contact@, sales@, support@).",
    )
    leadership_team: list[LeadershipMember] = Field(
        default_factory=list,
        description="Key leadership or team members with roles and LinkedIn URLs if discoverable.",
    )
    confidence_score: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="Estimated score between 0.0 and 1.0 indicating quality/completeness of extracted data.",
    )


class TokenUsage(BaseModel):
    """Tracks LLM token consumption and estimated USD cost per domain."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0


class PageFetchResult(BaseModel):
    """Result of fetching a single URL with Playwright."""

    url: str
    status_code: Optional[int] = None
    title: str = ""
    html: str = ""
    error: Optional[str] = None


class CompanyEnrichment(BaseModel):
    """Final enriched intelligence record for a single target domain."""

    domain: str
    status: Literal["success", "partial", "failed"]
    company_overview: str = ""
    target_audience_icp: str = ""
    contact_points: list[str] = Field(default_factory=list)
    leadership_team: list[LeadershipMember] = Field(default_factory=list)
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    pages_crawled: list[str] = Field(default_factory=list)
    pages_failed: list[dict[str, str]] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)
    model_used: str = ""
    error: Optional[str] = None
