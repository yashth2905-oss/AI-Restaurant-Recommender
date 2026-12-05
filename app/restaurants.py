import logging
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field, ValidationError

from app import catalog, config, providers
from app.restaurant_evidence import (
    BRANCH_ID, MIN_REVIEW_SAMPLE, RECENT_DAYS, RETURN_VISIT, Diet, EvidenceFile,
    Occasion, independent_experiences, today_in_india,
)
from app.schemas import Budget, Label

router = APIRouter(prefix="/restaurants", tags=["Restaurant profiles"])
logger = logging.getLogger(__name__)
PROFILE_FIELDS = (
    "id", "displayName", "formattedAddress", "addressComponents", "addressDescriptor",
    "googleMapsUri", "googleMapsLinks", "nationalPhoneNumber", "websiteUri", "businessStatus",
    "regularOpeningHours", "currentOpeningHours.openNow", "primaryTypeDisplayName", "primaryType",
    "accessibilityOptions", "parkingOptions", "outdoorSeating", "servesVegetarianFood",
    "reservable", "rating", "userRatingCount", "reviews", "reviewSummary", "attributions",
)
OFFICIAL = {"official"}
INDEPENDENT = {"publication", "diner_review"}


class Needs(BaseModel, extra="forbid"):
    locality: Label
    cuisine: Label | None = None
    dish: Label | None = None
    diet: Diet | None = None
    budget_for_two_inr: Budget | None = None
    occasion: Occasion | None = None
    limit: int = Field(default=8, ge=1, le=10)


def curated_branches():
    try:
        return EvidenceFile.model_validate_json(config.RESTAURANT_EVIDENCE.read_bytes()).branches, []
    except (OSError, ValidationError) as exc:
        logger.warning("Restaurant evidence could not be loaded (%s).", type(exc).__name__)
        return [], ["Reviewed branch evidence is currently unavailable."]


def directions_link(name, address=None, place_id=None):
    params = {"api": 1, "destination": ", ".join(filter(None, (name, address)))}
    if place_id:
        params["destination_place_id"] = place_id
    return "https://www.google.com/maps/dir/?" + urlencode(params)


def linked_source(branch, source):
    return branch.sources[source].model_dump(mode="json", exclude_none=True)


def official_facts(branch, field, today):
    return [
        item for item in branch.facts.get(field, [])
        if branch.sources[item.source].kind in OFFICIAL and branch.sources[item.source].checked_on <= today
    ]


def first_fact(branch, field):
    items = branch.facts.get(field, [])
    items = sorted(items, key=lambda fact: branch.sources[fact.source].kind != "official")
    return items[0].value if items else None


def branch_summary(branch):
    return {
        "id": branch.profile_id, "name": branch.name, "locality": first_fact(branch, "locality") or branch.city,
        "city": branch.city, "address": first_fact(branch, "address"),
        "source": linked_source(branch, branch.identity_source), "demonstration": branch.demonstration,
    }


def google_link(place):
    return place.get("googleMapsUri") or "https://www.google.com/maps/search/?" + urlencode({
        "api": 1, "query": place.get("displayName", {}).get("text") or "Restaurant",
        "query_place_id": place["id"],
    })


def google_citation(place, today):
    return {"name": "Google Maps", "url": google_link(place), "kind": "google_places",
            "checked_on": today.isoformat()}


def google_locality(place):
    components = place.get("addressComponents") or []
    for label in ("neighborhood", "sublocality_level_1", "sublocality", "locality", "postal_town"):
        for component in components:
            if label in component.get("types", []) and component.get("longText"):
                return component["longText"]
    return None


def name_matches(query, name):
    return catalog.mentions(query, name) or catalog.mentions(name, query)


def location_matches(query, *values):
    parts = [part.strip() for part in query.split(",") if catalog.mention_key(part)]
    combined = ", ".join(filter(None, values))
    return bool(parts) and all(catalog.mentions(part, combined) for part in parts)


def google_branch_search(name, locality, limit):
    try:
        places = providers.google_text_search(
            f"{name}, {locality}, India", page_size=min(20, limit * 2),
            fields=("id", "displayName", "formattedAddress", "addressComponents", "googleMapsUri",
                    "attributions", "businessStatus"),
        )
        return [
            place for place in places
            if BRANCH_ID.fullmatch(f"google:{place.get('id', '')}")
            and place.get("id") and name_matches(name, (place.get("displayName") or {}).get("text", ""))
            and location_matches(locality, place.get("formattedAddress"), google_locality(place))
            and place.get("businessStatus") != "CLOSED_PERMANENTLY"
        ]
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return None


@router.get("/search")
def search_branches(response: Response, name: Annotated[Label, Query()], locality: Annotated[Label, Query()],
                    limit: Annotated[int, Query(ge=1, le=10)] = 8):
    response.headers["Cache-Control"] = "no-store"
    branches, warnings = curated_branches()
    curated = {
        branch.profile_id: branch_summary(branch) for branch in branches
        if not branch.demonstration and name_matches(name, branch.name)
        and location_matches(locality, branch.city, first_fact(branch, "locality"), first_fact(branch, "address"))
    }
    by_place_id = {branch.google_place_id: branch.profile_id for branch in branches
                   if branch.google_place_id and not branch.demonstration}
    live = google_branch_search(name, locality, limit) if config.GOOGLE_PLACES_API_KEY else None
    if live is None:
        warnings.append("Google Maps search is unavailable. Showing available reviewed branches and catalog listings.")
    for place in live or []:
        branch_id = by_place_id.get(place["id"], f'google:{place["id"]}')
        attribution = place.get("attributions") or []
        if branch_id in curated:
            curated[branch_id]["google_source"] = google_citation(place, today_in_india())
            curated[branch_id]["attributions"] = attribution
        else:
            curated[branch_id] = {
                "id": branch_id, "name": place["displayName"]["text"],
                "locality": google_locality(place), "address": place.get("formattedAddress"),
                "source": google_citation(place, today_in_india()), "attributions": attribution,
            }
    available = {(catalog.mention_key(row["name"]), catalog.mention_key(row.get("city") or locality))
                 for row in curated.values()}
    for item in catalog.restaurant_listings(name, locality, limit):
        # A legacy name/city row cannot identify which branch a diner means.
        if (catalog.mention_key(item["name"]), catalog.mention_key(item["city"])) in available:
            continue
        curated[f'catalog:{item["id"]}'] = {
            "id": f'catalog:{item["id"]}', "name": item["name"], "locality": item["city"],
            "address": None, "catalog_only": True,
        }
    return {"restaurants": list(curated.values())[:limit], "warnings": warnings}


def recent(source, today):
    return bool(source.published_on and 0 <= (today - source.published_on).days <= RECENT_DAYS)


def review_evidence(experiences, today, metric=None, metric_source=None):
    start = today - timedelta(days=RECENT_DAYS)
    if metric and metric.period_end <= today:
        return {
            "kind": "loyalty", **metric.model_dump(mode="json", exclude={"source"}),
            "percentage": round(100 * metric.repeat_customers / metric.customers, 1),
            "sources": [metric_source],
        }
    reviews = [(item, source) for item, source in experiences
               if source.kind == "diner_review" and recent(source, today) and item.excerpt]
    returns = [source.model_dump(mode="json", exclude_none=True) for item, source in reviews
               if RETURN_VISIT.search(item.excerpt)]
    return {
        "kind": "review_mentions" if len(reviews) >= MIN_REVIEW_SAMPLE else "insufficient",
        "examined": len(reviews), "mentions": len(returns),
        "period_start": start.isoformat(), "period_end": today.isoformat(),
        "sources": returns,
    }


def experience_themes(experiences, today):
    grouped = defaultdict(list)
    for experience, source in experiences:
        seen = set()
        for item in experience.observations:
            key = (item.topic, catalog.key(item.theme), item.positive, catalog.key(item.dish or ""))
            if key not in seen:
                grouped[key].append((item, source))
                seen.add(key)
    themes = []
    for entries in grouped.values():
        item = entries[0][0]
        themes.append({
            "topic": item.topic, "theme": item.theme, "dish": item.dish, "positive": item.positive,
            "text": item.text, "count": len(entries), "recent_count": sum(recent(s, today) for _, s in entries),
            "diner_count": sum(s.kind == "diner_review" for _, s in entries),
            "independent_groups": len({s.independent_group or urlsplit(str(s.url)).hostname for _, s in entries}),
            "sources": [s.model_dump(mode="json", exclude_none=True) for _, s in entries],
        })
    return sorted(themes, key=lambda theme: (-theme["count"], -theme["recent_count"], theme["topic"]))


def google_hours(hours):
    def time(point):
        return f"{point.get('hour', 0):02d}:{point.get('minute', 0):02d}"

    return sorted({(period["open"]["day"], time(period["open"]), time(period["close"]))
                   for period in hours.get("periods", []) if period.get("open") and period.get("close")})


def place_facts(place, today):
    citation = google_citation(place, today)
    hours = place.get("regularOpeningHours") or {}
    landmarks = (place.get("addressDescriptor") or {}).get("landmarks") or []
    primary_type = (place.get("primaryTypeDisplayName") or {}).get("text")
    values = {
        "address": place.get("formattedAddress"), "locality": google_locality(place),
        "landmark": (landmarks[0].get("displayName") or {}).get("text") if landmarks else None,
        "phone": place.get("nationalPhoneNumber"),
        "reservation": ("Reservations available" if place["reservable"] else "Reservations reported unavailable")
        if "reservable" in place else None,
        "cuisine": primary_type if place.get("primaryType") not in {None, "restaurant", "food"} else None,
        "seating": ("Outdoor seating available" if place["outdoorSeating"] else "Outdoor seating reported unavailable")
        if "outdoorSeating" in place else None,
        "hours": "\n".join(hours.get("weekdayDescriptions") or []),
        "parking": ", ".join(label for field, label in {
            "freeParkingLot": "Free lot", "paidParkingLot": "Paid lot", "freeStreetParking": "Free street parking",
            "paidStreetParking": "Paid street parking", "valetParking": "Valet",
            "freeGarageParking": "Free garage", "paidGarageParking": "Paid garage",
        }.items() if (place.get("parkingOptions") or {}).get(field) is True),
        "accessibility": ", ".join(
            f"{label}: {'yes' if options[field] else 'no'}" for options in [place.get("accessibilityOptions") or {}]
            for field, label in {
                "wheelchairAccessibleEntrance": "Wheelchair-accessible entrance",
                "wheelchairAccessibleSeating": "Wheelchair-accessible seating",
                "wheelchairAccessibleParking": "Wheelchair-accessible parking",
                "wheelchairAccessibleRestroom": "Wheelchair-accessible restroom",
            }.items() if field in options
        ),
    }
    facts = {kind: {"value": value, "source": citation} for kind, value in values.items() if value}
    if "hours" in facts:
        facts["hours"]["intervals"] = google_hours(hours)
    return facts


def conflicts_for(facts):
    conflicts = []
    for field, entries in facts.items():
        curated = [entry for entry in entries if entry["source"]["kind"] == "official"]
        live = [entry for entry in entries if entry["source"]["kind"] == "google_places"]
        schedules = {
            tuple(sorted(map(tuple, entry["intervals"]))) for entry in entries
            if field == "hours" and entry.get("intervals")
            and entry["source"]["kind"] in OFFICIAL | INDEPENDENT | {"google_places"}
        }
        if len(schedules) > 1:
            conflicts.append(field)
        elif len({catalog.mention_key(item["value"]) for item in curated}) > 1 and not schedules:
            conflicts.append(field)
        elif field == "address" and curated and live:
            postal = [re.findall(r"\b[1-9][0-9]{5}\b", items[0]["value"]) for items in (curated, live)]
            if all(postal) and postal[0] != postal[1]:
                conflicts.append(field)
        elif field == "phone" and curated and live:
            numbers = [{re.sub(r"\D", "", value)[-10:] for value in re.split(r"[,/;\n]", items[0]["value"])}
                       for items in (curated, live)]
            if all(numbers) and numbers[0].isdisjoint(numbers[1]):
                conflicts.append(field)
    return conflicts


def profile_data(branch, place, today):
    place_id = place["id"] if place else branch.google_place_id
    base = branch_summary(branch) if branch else {
        "id": f"google:{place_id}", "name": place["displayName"]["text"], "locality": google_locality(place),
        "address": place.get("formattedAddress"), "source": google_citation(place, today),
    }
    facts = {kind: [
        {**item.model_dump(exclude={"source"}), "source": linked_source(branch, item.source)}
        for item in sorted(records, key=lambda item: branch.sources[item.source].kind != "official")
    ] for kind, records in (branch.facts.items() if branch else [])}
    if place:
        for kind, entry in place_facts(place, today).items():
            facts.setdefault(kind, []).append(entry)
    if not base.get("address") and facts.get("address"):
        base["address"] = facts["address"][0]["value"]
    experiences = list(independent_experiences(branch, today)) if branch else []
    themes = experience_themes(experiences, today)
    menu = []
    if branch:
        for dish in branch.menu:
            menu.append({
                **dish.model_dump(mode="json", exclude={"source"}),
                "source": linked_source(branch, dish.source),
                "praise": [item for item in themes if item["positive"] and item["dish"]
                           and catalog.mention_key(item["dish"]) == catalog.mention_key(dish.name)],
            })

    def cited(item):
        return {**item.model_dump(mode="json", exclude={"source"}), "source": linked_source(branch, item.source)}

    price = cited(branch.price_for_two) if branch and branch.price_for_two else None
    opened = cited(branch.branch_opened) if branch and branch.branch_opened and branch.branch_opened.year <= today.year else None
    if opened:
        opened["approx_years"] = today.year - opened["year"]
    repeat = (branch.repeat_metric if branch and branch.repeat_metric
              and branch.sources[branch.repeat_metric.source].checked_on <= today else None)
    links = (place.get("googleMapsLinks") or {}) if place else {}
    summary = (place.get("reviewSummary") or {}) if place else {}
    return {
        **base, "facts": facts, "conflicts": conflicts_for(facts), "price_for_two": price, "menu": menu,
        "themes": themes, "branch_opened": opened,
        "praised_dishes": [item for item in themes if item["dish"] and item["positive"]
                           and not any(catalog.mention_key(dish["name"]) == catalog.mention_key(item["dish"])
                                       for dish in menu)],
        "brand_founded": cited(branch.brand_founded) if branch and branch.brand_founded else None,
        "diets": [{"name": name, "source": linked_source(branch, source)}
                  for name, source in branch.diets.items()] if branch else [],
        "occasion_fit": [cited(item) for item in branch.occasion_fit
                         if branch.sources[item.source].kind in OFFICIAL | INDEPENDENT] if branch else [],
        "return_visits": review_evidence(experiences, today, repeat, linked_source(branch, repeat.source) if repeat else None),
        "promotions": [record.model_dump(mode="json", exclude_none=True) for record in branch.sources.values()
                       if record.kind in {"promotion", "sponsored"}] if branch else [],
        "google": providers.google_place_details(place, True) if place else None,
        "google_source": google_citation(place, today) if place else None,
        "google_vegetarian": place.get("servesVegetarianFood") if place else None,
        "google_review_summary": summary or None,
        "directions_url": links.get("directionsUri") or directions_link(base["name"], base.get("address"), place_id),
        "website_url": place.get("websiteUri") if place else None,
        "google_business_status": place.get("businessStatus") if place else None,
    }


@router.get("/profile/{branch_id}")
def get_profile(branch_id: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not BRANCH_ID.fullmatch(branch_id):
        raise HTTPException(404, "Restaurant profile not found.")
    prefix, identifier = branch_id.split(":")
    today = today_in_india()
    if prefix == "catalog":
        result = catalog.restaurant_listing(int(identifier))
        if not result:
            raise HTTPException(404, "Restaurant profile not found.")
        listing, dishes = result
        return {
            "id": branch_id, "name": listing["name"], "locality": listing["city"], "catalog_only": True,
            "directions_url": None, "catalog_dishes": dishes, "warnings": [
                "This workbook listing has no confirmed branch address. Choose a branch before relying on visit details.",
            ],
            "return_visits": review_evidence([], today),
        }
    branches, warnings = curated_branches()
    branch = next((branch for branch in branches if branch.profile_id == branch_id
                   or (prefix == "google" and branch.google_place_id == identifier and not branch.demonstration)), None)
    if prefix == "branch" and branch is None:
        raise HTTPException(404, "Restaurant profile not found.")
    place_id = identifier if prefix == "google" else branch.google_place_id
    place = providers.google_place(place_id, PROFILE_FIELDS) if place_id and not (branch and branch.demonstration) else None
    if place and not (place.get("displayName") or {}).get("text"):
        place = None
    if place is None:
        if not branch:
            raise HTTPException(503, "Live branch details are unavailable. Try again or choose a reviewed branch.")
        if place_id and not branch.demonstration:
            warnings.append("Live Google Maps details are unavailable. Showing reviewed sources.")
    return {**profile_data(branch, place, today), "warnings": warnings}


def relevant_fit(branch, needs, today):
    return [
        item for item in branch.occasion_fit if (not needs.occasion or needs.occasion == item.occasion)
        and branch.sources[item.source].kind in OFFICIAL | INDEPENDENT
        and branch.sources[item.source].checked_on <= today
    ]


def unique_sources(sources):
    return list({source["url"]: source for source in sources}.values())


def rankable_branch(branch, needs, today):
    if branch.demonstration or not location_matches(
        needs.locality, branch.city, *(fact.value for field in ("locality", "address")
                                      for fact in official_facts(branch, field, today))
    ):
        return None
    cuisines = [fact for fact in official_facts(branch, "cuisine", today)
                if not needs.cuisine or catalog.mentions(needs.cuisine, fact.value)]
    if needs.cuisine and not cuisines:
        return None
    menu = [item for item in branch.menu if branch.sources[item.source].checked_on <= today
            and (not needs.dish or catalog.mentions(needs.dish, item.name))
            and (not needs.diet or needs.diet in item.diets)]
    if needs.dish and not menu:
        return None
    diet_source = branch.diets.get(needs.diet)
    if diet_source and branch.sources[diet_source].checked_on > today:
        diet_source = None
    if needs.diet and not (diet_source or menu):
        return None
    price = branch.price_for_two
    if price and branch.sources[price.source].checked_on > today:
        price = None
    if needs.budget_for_two_inr and (
        price is None or price.high_inr > needs.budget_for_two_inr
        or (needs.diet and needs.diet not in price.diets)
        or (needs.dish and not any(catalog.mentions(needs.dish, dish) for dish in price.dishes))
    ):
        return None

    themes = experience_themes(independent_experiences(branch, today), today)
    positives = [theme for theme in themes if theme["positive"] and (
        not needs.dish or not theme["dish"] or catalog.mentions(needs.dish, theme["dish"])
    )]
    praise = [theme for theme in positives if theme["dish"] and needs.dish
              and catalog.mentions(needs.dish, theme["dish"])]
    fits = relevant_fit(branch, needs, today)
    fit = next((item for item in fits if needs.occasion and not item.trade_off), None)
    trade_off = next((item for item in fits if item.trade_off), None)
    negative = next((item for item in themes if not item["positive"]
                     and (not item["dish"] or (needs.dish and catalog.mentions(needs.dish, item["dish"])))), None)
    best = next(iter(praise or positives), None)
    # Cap each signal so review volume and repeated themes cannot overwhelm fit.
    score = (5 if fit else 0) - (3 if trade_off and needs.occasion else 0)
    distinct_praise = {source["url"] for theme in praise for source in theme["sources"]
                       if source["kind"] == "diner_review"}
    score += 3 * min(len(distinct_praise), 3)
    if positives:
        score += min(max(item["independent_groups"] for item in positives), 3)
        score += min(max(item["recent_count"] for item in positives), 2)
        score += sum(any(item["topic"] == tag for item in positives) for tag in ("value", "consistency"))
    if negative and negative["recent_count"]:
        score -= min(negative["recent_count"], 2)

    reasons = []
    sources = [linked_source(branch, branch.identity_source)]
    if needs.dish and menu:
        reasons.append(f"{menu[0].name} appears on the branch menu.")
        sources.append(linked_source(branch, menu[0].source))
    elif needs.cuisine:
        reasons.append(f"The branch describes its cuisine as {cuisines[0].value}.")
        sources.append(linked_source(branch, cuisines[0].source))
    if needs.diet:
        evidence_id = menu[0].source if needs.dish else diet_source or menu[0].source
        if needs.dish:
            reasons.append(f"The menu identifies this dish as {needs.diet.replace('_', ' ')}.")
        else:
            reasons.append(f"The menu has a {needs.diet.replace('_', ' ')} option.")
        sources.append(linked_source(branch, evidence_id))
    if needs.budget_for_two_inr:
        reasons.append(f"The documented option costs up to INR {price.high_inr:,} for two. {price.basis}")
        sources.append(linked_source(branch, price.source))
    if fit:
        reasons.append(fit.text)
        sources.append(linked_source(branch, fit.source))
    elif needs.occasion and not trade_off:
        reasons.append("Branch-specific evidence for this occasion is limited.")
    if best:
        subject = "Diner and editorial reports" if best["diner_count"] and best["diner_count"] < best["count"] else (
            "Diner reports" if best["diner_count"] else "Editorial coverage"
        )
        reasons.append(f"{subject} ({best['count']}) highlight {best['theme'].lower()}.")
        sources.extend(best["sources"])
    if not reasons:
        reasons.append(f"The reviewed branch is in {first_fact(branch, 'locality') or branch.city}.")
    trade = trade_off.text if trade_off else (negative["text"] if negative else None)
    if trade_off:
        sources.append(linked_source(branch, trade_off.source))
    elif negative:
        sources.extend(negative["sources"])
    return {
        **branch_summary(branch), "why": " ".join(reasons), "trade_off": trade,
        "sources": unique_sources(sources), "score": score,
        "place_id": branch.google_place_id,
    }


def google_rank_signal(place_id):
    if not place_id:
        return None
    place = providers.google_place(place_id, ("id", "rating", "userRatingCount", "googleMapsUri", "attributions"))
    if not place or not isinstance(place.get("rating"), (int, float)):
        return None
    return {
        "rating": place["rating"], "rating_count": place.get("userRatingCount"),
        "source": google_citation(place, today_in_india()), "attributions": place.get("attributions") or [],
    }


@router.post("/recommendations")
def recommend_branches(needs: Needs, response: Response):
    response.headers["Cache-Control"] = "no-store"
    branches, warnings = curated_branches()
    today = today_in_india()
    candidates = [row for branch in branches if (row := rankable_branch(branch, needs, today))]
    candidates.sort(key=lambda row: (-row["score"], row["name"], row["id"]))
    # Only rows that can reach the requested cutoff need the rating tie-break.
    if candidates:
        cutoff = candidates[min(needs.limit, len(candidates)) - 1]["score"]
        shortlist = [row for row in candidates if row["score"] >= cutoff][:20]
    else:
        shortlist = []
    if shortlist and config.GOOGLE_PLACES_API_KEY:
        with ThreadPoolExecutor(max_workers=min(5, len(shortlist))) as executor:
            for row, rating in zip(shortlist, executor.map(google_rank_signal, (row["place_id"] for row in shortlist))):
                row["google_rating"] = rating
        shortlist.sort(key=lambda row: (-row["score"], -(row.get("google_rating") or {}).get("rating", 0),
                                        row["name"], row["id"]))
    records = [{key: value for key, value in row.items() if key not in {"score", "place_id"}}
               for row in shortlist[:needs.limit]]
    if any(row["place_id"] and not row.get("google_rating") for row in shortlist[:needs.limit]):
        warnings.append("Some Google ratings are unavailable. Those results use reviewed branch evidence.")
    if not records:
        warnings.append("No reviewed branch matches those requirements. Try another locality or adjust your filters.")
    return {"recommendations": records, "warnings": warnings}
