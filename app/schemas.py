from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Budget = Annotated[int, Field(gt=0, le=1_000_000)]
Mood = Literal["any", "comfort", "quick", "adventurous", "special"]


class RecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] | None = None
    city: Label | None = None
    dish: Label | None = None
    mood: Mood = "any"
    surprise_me: bool = False
    vegetarian: bool | None = None
    max_price_inr: Budget | None = None
    open_now: bool | None = None
    prefer_lesser_known: bool | None = None
    limit: int = Field(default=5, ge=1, le=10)


class SearchFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    city: Label | None
    dish: Label | None
    vegetarian: bool | None
    max_price_inr: Budget | None
    open_now: bool | None
    prefer_lesser_known: bool | None


class SubmissionRequest(BaseModel):
    city: Label
    venue: Label
    dish: Label
    source_url: HttpUrl


class ReviewRequest(BaseModel):
    status: Literal["approved", "rejected"]
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    vegetarian: bool | None = None
    branch_name: Label | None = None
    price_inr: Budget | None = None
    lesser_known: bool | None = None


class Source(BaseModel):
    name: str
    url: str | None
    detail: str
    reviewer_checked: bool
    web: bool = False


class GoogleReview(BaseModel):
    text: str
    author_name: str
    author_url: str | None = None
    author_photo_url: str | None = None
    rating: float | None = None
    relative_time: str | None = None
    maps_url: str


class GoogleDetails(BaseModel):
    rating: float | None
    rating_count: int | None
    open_now: bool | None
    maps_url: str | None
    name: str
    address: str | None = None
    place_id: str | None = None
    attribution: str
    third_party_attributions: list[dict] = Field(default_factory=list)
    reviews: list[GoogleReview] = Field(default_factory=list)


class Recommendation(BaseModel):
    id: int
    name: str
    city: str
    dish: str
    vegetarian: bool | None
    price_inr: int | None
    lesser_known: bool | None
    sources: list[Source]
    reason: str
    discovery_source: Literal["catalog", "google", "web"] = "catalog"
    menu_status: Literal["unverified"] = "unverified"
    google: GoogleDetails | None = None
    profile_id: str | None = None


class RecommendationResponse(BaseModel):
    status: Literal["ok", "needs_input", "no_matches"]
    filters: SearchFilters
    interpretation: Literal["ollama", "openai", "catalog", "explicit"]
    explanation_mode: Literal["ollama", "openai", "catalog"]
    message: str
    recommendations: list[Recommendation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Submission(BaseModel):
    id: int
    city: str
    venue: str
    dish: str
    source_url: HttpUrl
    status: Literal["pending", "approved", "rejected"]
    review_note: str | None
    created_at: str
