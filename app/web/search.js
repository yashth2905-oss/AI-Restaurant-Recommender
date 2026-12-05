const form = document.querySelector("#search-form");
const askForm = document.querySelector("#ask-form");
const question = document.querySelector("#question");
const askButton = document.querySelector("#ask-button");
const city = document.querySelector("#city");
const cityOptions = document.querySelector("#cities");
const dish = document.querySelector("#dish");
const dishOptions = document.querySelector("#dishes");
const submit = document.querySelector("#search-button");
const formStatus = document.querySelector("#form-status");
const results = document.querySelector("#results");
const resultsTitle = document.querySelector("#results-title");
const resultsStatus = document.querySelector("#results-status");
const resultsList = document.querySelector("#results-list");
const interpretation = document.querySelector("#search-interpretation");
const appliedFilters = document.querySelector("#applied-filters");
const editQuestion = document.querySelector("#edit-question");

let dishRequest;

function showFormStatus(message) {
  formStatus.textContent = message;
  formStatus.hidden = !message;
}

async function loadCities() {
  try {
    const cities = await loadJson("/cities");
    cityOptions.replaceChildren(...cities.map(name => new Option(name)));
  } catch {
    // The city field also accepts manually entered towns.
  }
}

city.addEventListener("change", async () => {
  dishRequest?.abort();
  const request = new AbortController();
  dishRequest = request;
  dishOptions.replaceChildren(new Option("Surprise me"));
  const location = city.value.trim();
  if (!location) return;

  try {
    const dishes = await loadJson(`/food-items?city=${encodeURIComponent(location)}`, { signal: request.signal });
    if (request.signal.aborted) return;
    dishOptions.append(...dishes.map(name => new Option(name)));
  } catch {
    // Dish suggestions are optional.
  }
});

function resultCard(spot) {
  const card = element("article", "", "result");
  const webSources = spot.sources.filter(source => source.web);
  card.append(
    element("p", `${spot.dish} · ${spot.city} · ${webSources.length ? "Web result" : spot.discovery_source === "google" ? "Google Maps result" : "Catalog result"}`, "meta"),
    element("h3", spot.name),
  );
  if (webSources.length && !webSources.some(source => source.detail === spot.reason)) card.append(element("p", spot.reason));
  if (webSources.length) {
    const evidence = element("ul", "", "evidence");
    for (const source of webSources) {
      const item = element("li", source.detail + " ");
      item.append(externalLink(source.name, source.url));
      evidence.append(item);
    }
    card.append(evidence);
  } else {
    card.append(element("p", spot.reason));
  }
  if (spot.google) card.append(googlePanel(spot.google));
  else card.append(element("p", "Google reviews unavailable for this listing.", "hint"));
  if (spot.profile_id) {
    card.append(profileLink(spot.profile_id, "View restaurant profile"));
  } else {
    const params = new URLSearchParams({restaurant: spot.name, locality: spot.city});
    const link = element("a", "Find the right branch", "profile-link");
    link.href = `/?${params}#find-restaurant`;
    card.append(link);
  }
  return card;
}

function showInterpretation(data, fromQuestion) {
  interpretation.hidden = !fromQuestion;
  if (!fromQuestion) return;
  const filters = data.filters;
  const values = [
    filters.dish,
    filters.city,
    filters.vegetarian == null ? null : filters.vegetarian ? "Vegetarian" : "Non-vegetarian",
    filters.max_price_inr == null ? null : `Up to ₹${filters.max_price_inr.toLocaleString("en-IN")}`,
    filters.open_now ? "Open now" : null,
    filters.prefer_lesser_known ? "Prefer lesser-known places" : null,
  ].filter(Boolean);
  const method = ["ollama", "openai"].includes(data.interpretation) ? "AI search understood" : "Keyword search understood";
  appliedFilters.textContent = values.length ? `${method}: ${values.join(" · ")}` : "Include a dish and a city or town in your question.";
}

function groupCard(spot) {
  const card = element("article", "", "result");
  card.append(element("h3", spot.name), element("p", spot.address, "meta"));
  function field(title, text) {
    card.append(element("h4", title), element("p", text));
  }
  function evidence(kind) {
    const facts = spot.facts.filter(f => f.kind === kind);
    for (const fact of facts) card.append(externalLink(fact.detail, fact.url));
    return facts.length;
  }
  card.append(element("h4", "Specialty"));
  if (!evidence("specialty")) card.append(element("p", "Specialty unavailable"));
  field("Customer reviews", spot.customer_summary || "");
  if (!evidence("customer_review")) card.append(element("p", "Independent reviews unavailable"));
  card.append(element("h4", "Instagram followers"));
  const ig = spot.instagram;
  if (ig) card.append(externalLink(`@${new URL(ig.url).pathname.split("/")[1]} · ${ig.amount.toLocaleString()} followers · ${ig.scope} account · checked ${ig.checked}`, ig.url));
  else card.append(element("p", "Follower count unavailable"));
  field("Why this place fits", spot.reason);
  if (spot.reason !== spot.budget_reason) card.append(element("p", spot.budget_reason));
  evidence("veg_main");
  evidence("nonveg_main");
  card.append(element("small", "Confirm seating for your group with the restaurant."));
  field("Google reviews", spot.google_summary || (spot.reviews.length ? "Available reviews" : "Reviews unavailable"));
  for (const review of spot.reviews) card.append(reviewCard(review));
  field("Google rating", spot.rating == null ? "Rating unavailable" :
    `${spot.rating}/5 · ${spot.rating_count ?? "Unknown number of"} ratings`);
  if (spot.maps_url) card.append(externalLink("Google Maps", spot.maps_url));
  appendAttributions(card, spot.third_party_attributions);
  return card;
}

async function findFoodSpots(request, button) {
  askButton.disabled = true;
  submit.disabled = true;
  const buttonLabel = button.textContent;
  button.textContent = "Searching…";
  showFormStatus("Looking for food spots…");
  try {
    const group = request.query && (document.querySelector("#group-mode").checked ||
      /\b(group|diners|people|persons|party of|per person|per head)\b/i.test(request.query));
    if (group) {
      const data = await loadJson("/group-recommendations", {
        method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({query: request.query}),
      });
      resultsTitle.textContent = data.party ? `Group dining in ${data.party.city}` : "Group dining";
      interpretation.hidden = !data.party;
      if (data.party) appliedFilters.textContent = `${data.party.people} diners · ${data.party.veg} vegetarian · ${data.party.nonveg} non-vegetarian · ₹${data.party.per_person} each · ₹${data.total} total`;
      resultsStatus.textContent = data.message;
      resultsList.replaceChildren(...data.results.map(groupCard));
      results.hidden = false;
      resultsTitle.focus();
      showFormStatus("");
      return;
    }
    const data = await loadJson("/recommendations?include_reviews=true&discover_web=true", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    });
    resultsTitle.textContent = data.filters.dish && data.filters.city ?
      `${data.filters.dish} in ${data.filters.city}` : "Food spots";
    showInterpretation(data, Boolean(request.query));
    resultsStatus.textContent = [data.message, ...data.warnings].join(" ");
    resultsList.replaceChildren(...data.recommendations.map(resultCard));
    results.hidden = false;
    showFormStatus("");
    resultsTitle.focus();
  } catch {
    showFormStatus("Couldn’t load recommendations. Please try again.");
  } finally {
    askButton.disabled = false;
    submit.disabled = false;
    button.textContent = buttonLabel;
  }
}

form.addEventListener("submit", event => {
  event.preventDefault();
  if (submit.disabled) return;
  const location = city.value.trim();
  const craving = dish.value.trim();
  if (!location || !craving) {
    showFormStatus("Enter a dish and a city or town.");
    (location ? dish : city).focus();
    return;
  }
  const mood = new FormData(form).get("mood");
  const request = craving.toLowerCase() === "surprise me" ?
    { city: location, mood, surprise_me: true } : { city: location, dish: craving, mood };
  findFoodSpots(request, submit);
});

askForm.addEventListener("submit", event => {
  event.preventDefault();
  if (askButton.disabled) return;
  const query = question.value.trim();
  if (!query) {
    showFormStatus("Enter a question with a dish and a city or town.");
    question.focus();
    return;
  }
  findFoodSpots({ query }, askButton);
});

editQuestion.addEventListener("click", () => question.focus());
loadCities();
