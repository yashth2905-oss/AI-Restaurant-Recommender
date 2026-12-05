import re
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
from random import choice

from app import catalog, config, discovery, providers
from app.schemas import RecommendationRequest, RecommendationResponse, SearchFilters

CITY_ALIASES = {
    "Bombay": "Mumbai", "Poona": "Pune", "Panaji": "Panjim",
    "Calcutta": "Kolkata", "Madras": "Chennai",
}

MOOD_DISHES = {
    "comfort": ("biryani", "thali", "dal", "khichdi", "paratha", "rajma", "idli"),
    "quick": ("chaat", "vada pav", "pav bhaji", "pavbhaji", "samosa", "roll", "momos", "sandwich"),
    "adventurous": ("kheema", "momos", "fish", "seafood", "kebab", "kebabs"),
    "special": ("biryani", "kebab", "kebabs", "sizzlers", "thali", "seafood"),
}


def match_label(query, labels):
    matches = [label for label in labels if catalog.mentions(label, query)]
    specific = [
        label for label in matches
        if not any(label != other and catalog.mentions(label, other) for other in matches)
    ]
    return specific[0] if len(specific) == 1 else None


def local_filters(query, city_names, city_override=None):
    city = city_override or match_label(query, city_names)
    if not city:
        alias = match_label(query, CITY_ALIASES)
        city = CITY_ALIASES.get(alias)
    text = catalog.key(query)
    # Recognize a simple "dish in town" request even outside the workbook.
    phrase = re.sub(r"[.!?]+$", "", query.strip())
    phrase = re.sub(r"\s+(?:that (?:is|are) )?open now$", "", phrase, flags=re.I)
    phrase = re.sub(r"^(?:find (?:places for )?|where can i (?:get|eat|find) )", "", phrase, flags=re.I)
    parts = re.split(r"\s+in\s+", phrase, maxsplit=1, flags=re.I)
    suggested_city = re.split(r"\s+(?:under|within|below|up to|at most|less than)\s+", parts[1], flags=re.I)[0] if len(parts) == 2 else ""
    if not city and 0 < len(suggested_city) <= 150:
        city = suggested_city
    dish = match_label(query, catalog.dishes(city)) if city else None
    if not dish and suggested_city and city:
        suggested_dish = re.sub(r"^(?:non[ -]?)?veg(?:etarian)?\s+", "", parts[0], flags=re.I)
        if 0 < len(suggested_dish) <= 150:
            dish = suggested_dish
    budget = re.search(
        r"(?:under|within|up to|budget(?: of)?|less than|below|at most)\s*(?:₹\s*|rs\.?\s*|inr\s*)?([\d,]+)",
        text,
    )
    amount = int(budget[1].replace(",", "")) if budget and budget[1].replace(",", "").isdigit() else None
    vegetarian = None
    if re.search(r"\bnon[ -]?veg(?:etarian)?\b", text):
        vegetarian = False
    elif re.search(r"\bveg(?:etarian)?\b", text):
        vegetarian = True
    return SearchFilters(
        city=city, dish=dish, vegetarian=vegetarian,
        max_price_inr=amount if amount and 0 < amount <= 1_000_000 else None,
        open_now=True if "open now" in text else None,
        prefer_lesser_known=True if re.search(r"hidden gems?|lesser[ -]known", text) else None,
    )


def merge_web_matches(matches, spots, filters):
    catalog_by_name = {catalog.mention_key(row["name"]): row for row in matches}
    web_matches = {}
    for name, sources in spots:
        name_key = catalog.mention_key(name)
        if not name_key or name_key in web_matches:
            continue
        row = catalog_by_name.get(name_key)
        if row is None:
            identity = sha256(f"{filters.city}\n{name_key}".encode()).hexdigest()
            row = {
                "id": -1 - int(identity[:12], 16),
                "name": name, "city": filters.city, "dish": filters.dish,
                "vegetarian": None, "price_inr": None, "lesser_known": None, "sources": [],
            }
        attributes = {key: sources[0][key] for key in ("price_inr", "vegetarian")
                      if sources[0].get(key) is not None}
        web_matches[name_key] = {**row, **attributes, "sources": sources + row["sources"]}
    return list(web_matches.values()) + [
        row for row in matches if catalog.mention_key(row["name"]) not in web_matches
    ]


def merge_google_matches(matches, spots, filters):
    google_rows = []
    google_names = [catalog.mention_key(details["name"]) for _, details in spots]
    existing_by_name = {catalog.mention_key(row["name"]): row for row in matches}
    for (place_id, details), name in zip(spots, google_names):
        row = existing_by_name.get(name) if google_names.count(name) == 1 else None
        if row is None:
            identity = sha256(f"google:{place_id}".encode()).hexdigest()
            row = {
                "id": -1 - int(identity[:12], 16),
                "name": details["name"], "city": filters.city, "dish": filters.dish,
                "vegetarian": None, "price_inr": None, "lesser_known": None, "sources": [],
                "reason": "Found on Google Maps. Check the menu for this dish.",
            }
        google_rows.append({**row, "google": details, "discovery_source": "google"})
    return google_rows + [
        row for row in matches if catalog.mention_key(row["name"]) not in google_names
    ]


def recommend(request: RecommendationRequest, *, include_reviews=False, discover_web=False):
    use_ollama = bool(discover_web and config.OLLAMA_MODEL)
    city_names = catalog.cities()
    warnings = []
    interpretation = "explicit"
    parsed = None
    local = local_filters(request.query or "", city_names, request.city)
    if request.query:
        if use_ollama or config.OPENAI_API_KEY:
            parsed = providers.interpret(request.query, local=True) if use_ollama else providers.interpret(request.query)
            if parsed is None:
                warnings.append("AI interpretation was unavailable. Used catalog matching.")
        interpretation = ("ollama" if use_ollama else "openai") if parsed is not None else "catalog"
    options = local.model_dump()
    if parsed is not None:
        options.update({field: value for field, value in parsed.model_dump().items() if value is not None})
    options.update(request.model_dump(exclude={"query", "limit", "mood", "surprise_me"}, exclude_none=True))
    filters = SearchFilters.model_validate(options)
    if filters.city:
        aliases = {catalog.key(name): target for name, target in CITY_ALIASES.items()}
        filters.city = aliases.get(catalog.key(filters.city), filters.city)
        if request.surprise_me and not filters.dish:
            dishes = catalog.dishes(filters.city)
            suitable = [
                dish for dish in dishes
                if any(catalog.mentions(hint, dish) for hint in MOOD_DISHES.get(request.mood, ()))
            ]
            if dishes:
                filters.dish = choice(suitable or dishes)
    if request.mood == "adventurous" and filters.prefer_lesser_known is None:
        filters.prefer_lesser_known = True
    common = {
        "filters": filters, "interpretation": interpretation,
        "explanation_mode": "catalog", "warnings": warnings,
    }
    if not filters.city or not filters.dish:
        return RecommendationResponse(
            **common, status="needs_input", message="Provide the city and dish you want to search for."
        )
    # Resolve online candidates before consulting the catalog for matches or fallback.
    spots = None
    if discover_web and config.OPENAI_API_KEY:
        spots = discovery.find_spots(
            filters.city, filters.dish, request.mood, min(10, request.limit * 2), filters=filters
        )
    matches = catalog.candidates(
        filters.city, filters.dish, filters.vegetarian,
        filters.max_price_inr, filters.prefer_lesser_known,
    )
    unrestricted = filters.vegetarian is None and filters.max_price_inr is None
    google_spots = None
    if not spots and config.GOOGLE_PLACES_API_KEY and unrestricted and (
        discover_web or len(matches) < min(request.limit, 3)
    ):
        google_spots = providers.google_food_spots(
            filters.city, filters.dish, limit=request.limit,
            include_reviews=include_reviews, open_now=bool(filters.open_now),
        )
        if google_spots is None:
            warnings.append("Google Maps discovery is temporarily unavailable.")
        elif not google_spots:
            warnings.append("Google Maps found no matching food spots in the requested location.")
    if spots:
        matches = merge_web_matches(matches, spots, filters)
        matches = [row for row in matches if any(source.get("web") for source in row["sources"])]
    elif google_spots:
        matches = merge_google_matches(matches, google_spots, filters)
        if discover_web:
            matches = [row for row in matches if row.get("discovery_source") == "google"]
    elif discover_web:
        warnings.append("Online discovery is unavailable. Results are limited to the local catalog."
                        if spots is None else
                        "No supported online matches were found. Results are limited to the local catalog.")
    rows = matches[:10 if filters.open_now or use_ollama else request.limit]
    if rows and config.GOOGLE_PLACES_API_KEY:
        pending = [row for row in rows if "google" not in row]
        lookup = partial(providers.google_details, include_reviews=True) if include_reviews else providers.google_details
        if pending:
            with ThreadPoolExecutor(max_workers=min(5, len(pending))) as executor:
                for row, details in zip(pending, executor.map(lookup, pending)):
                    row["google"] = details
        if any(row["google"] is None for row in rows):
            warnings.append("Some venues had no unambiguous live Google Places match.")
    if filters.open_now:
        if not config.GOOGLE_PLACES_API_KEY:
            warnings.append("A Google Places key is required for the live open-now filter.")
        elif len(matches) > len(rows):
            warnings.append("Opening hours were checked for up to ten shortlisted venues.")
        rows = [row for row in rows if (row.get("google") or {}).get("open_now") is True]
    if not rows:
        return RecommendationResponse(
            **common, status="no_matches",
            message="No spots with enough evidence to meet these filters.",
        )
    local_rows = [
        row for row in rows if "reason" not in row and not any(source.get("web") for source in row["sources"])
    ]
    if use_ollama:
        reasons = providers.explain(rows, filters, rank=True, mood=request.mood)
        positions = {venue_id: index for index, venue_id in enumerate(reasons)}
        rows.sort(key=lambda row: positions.get(row["id"], len(positions)))
        if not reasons:
            warnings.append("Ollama ranking unavailable. Showing source results in retrieval order.")
    else:
        reasons = providers.explain(local_rows, filters) if config.OPENAI_API_KEY and local_rows else {}
    rows = rows[:request.limit]
    if not use_ollama and config.OPENAI_API_KEY and local_rows and not reasons:
        warnings.append("AI explanations were unavailable. Showing catalog-based explanations.")
    for row in rows:
        web_detail = next((source["detail"] for source in row["sources"] if source.get("web")), None)
        row["reason"] = (reasons.get(row["id"]) if use_ollama else None) or web_detail or row.get("reason") or reasons.get(row["id"]) or (
            f'The catalog links {row["name"]} in {row["city"]} to {row["dish"]}.'
        )
        if web_detail:
            row["discovery_source"] = "web"
        place_id = (row.get("google") or {}).get("place_id")
        if place_id:
            row["profile_id"] = f"google:{place_id}"
        elif row["id"] > 0:
            row["profile_id"] = f'catalog:{row["id"]}'
    common["explanation_mode"] = ("ollama" if use_ollama else "openai") if any(row["id"] in reasons for row in rows) else "catalog"
    return RecommendationResponse(
        **common, status="ok", message=f"Found {len(rows)} matching spots.", recommendations=rows
    )
