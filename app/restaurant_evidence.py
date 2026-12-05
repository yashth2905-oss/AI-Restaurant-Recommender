import re
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field, HttpUrl, model_validator

from app.catalog import mention_key
from app.schemas import Label

Occasion = Literal["family", "quick_lunch", "quiet_dinner", "group", "local_cuisine"]
Diet = Literal["vegetarian", "vegan", "jain", "gluten_free"]
FactKind = Literal["locality", "address", "landmark", "hours", "phone", "reservation",
                   "cuisine", "seating", "parking", "accessibility"]
Theme = Literal["food", "service", "ambience", "value", "waiting", "consistency"]
SourceKind = Literal["official", "publication", "diner_review", "promotion", "sponsored", "loyalty"]
Positive = Annotated[int, Field(gt=0)]
Year = Annotated[int, Field(ge=1600, le=2200)]
PlaceId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,255}$")]
BRANCH_ID = re.compile(r"(?:branch:[a-z0-9-]{1,100}|catalog:[1-9][0-9]{0,17}|google:[A-Za-z0-9_-]{1,255})")
INDIA = timezone(timedelta(hours=5, minutes=30))
RECENT_DAYS = 365
MIN_REVIEW_SAMPLE = 5


def today_in_india():
    return datetime.now(INDIA).date()


class Citation(BaseModel):
    name: Label
    url: HttpUrl
    kind: SourceKind
    checked_on: date
    published_on: date | None = None
    independent_group: Label | None = None

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.published_on and self.published_on > self.checked_on:
            raise ValueError("Publication date must precede the date checked.")
        return self


class Fact(BaseModel):
    value: str = Field(min_length=1, max_length=1000)
    source: Label
    # Optional weekly schedule for comparing with live hours. Days are 0 (Sunday) to 6.
    # Each interval is day, start HH:MM and end HH:MM (00:00 can end an overnight period).
    intervals: list[tuple[Literal[0, 1, 2, 3, 4, 5, 6], str, str]] = Field(default_factory=list)


class LinkedYear(BaseModel):
    year: Year
    source: Label


class MenuDish(BaseModel):
    name: Label
    description: str = Field(min_length=1, max_length=500)
    source: Label
    house_specialty: bool = False
    diets: set[Diet] = Field(default_factory=set)


class PriceForTwo(BaseModel):
    low_inr: Positive
    high_inr: Positive
    basis: str = Field(min_length=1, max_length=250)
    source: Label
    dishes: list[Label] = Field(default_factory=list)
    diets: set[Diet] = Field(default_factory=set)

    @model_validator(mode="after")
    def ordered_range(self):
        if self.low_inr > self.high_inr:
            raise ValueError("The low price must not exceed the high price.")
        return self


class Fit(BaseModel):
    occasion: Occasion
    text: str = Field(min_length=1, max_length=500)
    source: Label
    trade_off: bool = False


class Observation(BaseModel):
    topic: Theme
    theme: Label
    text: str = Field(min_length=1, max_length=500)
    positive: bool
    dish: Label | None = None


class Experience(BaseModel):
    source: Label
    # A pseudonymous ID shared across copies of the same contribution.
    contributor: Label | None = None
    excerpt: str | None = Field(default=None, max_length=750)
    observations: list[Observation] = Field(default_factory=list)


class RepeatMetric(BaseModel):
    source: Label
    period_start: date
    period_end: date
    repeat_customers: int = Field(ge=0)
    customers: Positive
    definition: str = Field(min_length=1, max_length=400)
    denominator_definition: str = Field(min_length=1, max_length=400)

    @model_validator(mode="after")
    def valid_cohort(self):
        if self.repeat_customers > self.customers or self.period_end < self.period_start:
            raise ValueError("Invalid repeat-customer cohort or period.")
        return self


class Branch(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9-]{1,100}$")
    name: Label
    city: Label
    identity_source: Label
    google_place_id: PlaceId | None = None
    sources: dict[str, Citation]
    facts: dict[FactKind, list[Fact]] = Field(default_factory=dict)
    price_for_two: PriceForTwo | None = None
    diets: dict[Diet, Label] = Field(default_factory=dict)
    branch_opened: LinkedYear | None = None
    brand_founded: LinkedYear | None = None
    menu: list[MenuDish] = Field(default_factory=list)
    experiences: list[Experience] = Field(default_factory=list)
    occasion_fit: list[Fit] = Field(default_factory=list)
    repeat_metric: RepeatMetric | None = None
    demonstration: bool = False

    @model_validator(mode="after")
    def linked_sources(self):
        def ensure(source, allowed=None):
            record = self.sources.get(source)
            if record is None or (allowed and record.kind not in allowed):
                raise ValueError(f"Missing or unsuitable source {source!r} for branch {self.id}.")

        ensure(self.identity_source, {"official", "publication"})
        for items in self.facts.values():
            for item in items:
                ensure(item.source)
                for _, start, end in item.intervals:
                    if any(not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) for value in (start, end)):
                        raise ValueError("Hour intervals must use 24-hour HH:MM values.")
        for item in self.menu:
            ensure(item.source, {"official"})
        for item in [self.branch_opened, self.brand_founded]:
            if item:
                ensure(item.source, {"official", "publication"})
        for source in [*self.diets.values(), *([self.price_for_two.source] if self.price_for_two else [])]:
            ensure(source, {"official"})
        if self.repeat_metric:
            ensure(self.repeat_metric.source, {"loyalty"})
            if self.repeat_metric.period_end > self.sources[self.repeat_metric.source].checked_on:
                raise ValueError("A loyalty metric must use an already completed period.")
        for item in [*self.experiences, *self.occasion_fit]:
            ensure(item.source)
        return self

    @property
    def profile_id(self):
        return f"branch:{self.id}"


class EvidenceFile(BaseModel):
    branches: list[Branch]

    @model_validator(mode="after")
    def distinct_branches(self):
        for values in ([b.id for b in self.branches],
                       [b.google_place_id for b in self.branches if b.google_place_id]):
            if len(set(values)) != len(values):
                raise ValueError("Branch IDs and linked Google Place IDs must each be unique.")
        return self


RETURN_VISIT = re.compile(
    r"\b(?:i|we)\s+(?:(?:come|eat|dine|visit)(?:\s+back)?\s+(?:here|at\s+this\s+restaurant)\s+"
    r"(?:every\b|regularly\b|often\b|weekly\b|monthly\b|once\s+a\b)|"
    r"(?:came|went|have\s+been|have\s+come)\s+(?:back\s+here\b|here\s+(?:again\b|(?:many|several|multiple|\d+)\s+times\b))|"
    r"(?:am|are)\s+(?:a\s+)?regulars?\b)", re.IGNORECASE,
)


def independent_experiences(branch, today):
    newest = sorted(branch.experiences, key=lambda item: branch.sources[item.source].published_on or date.min,
                    reverse=True)
    seen = set()
    for item in newest:
        source = branch.sources[item.source]
        if (source.kind not in {"diner_review", "publication"} or source.checked_on > today
                or (source.published_on and source.published_on > today)):
            continue
        url = urlsplit(str(source.url))
        query = urlencode(sorted((key, value) for key, value in parse_qsl(url.query, keep_blank_values=True)
                                 if not key.lower().startswith("utm_") and key not in {"fbclid", "gclid"}))
        fragment = url.fragment if source.kind == "diner_review" else ""
        identities = {f"url:{urlunsplit(url._replace(query=query, fragment=fragment))}"}
        if item.contributor:
            identities.add(f"contributor:{mention_key(item.contributor)}")
        if item.excerpt and mention_key(item.excerpt):
            identities.add(f"text:{mention_key(item.excerpt)}")
        if not identities.isdisjoint(seen):
            seen.update(identities)
            continue
        seen.update(identities)
        yield item, source
