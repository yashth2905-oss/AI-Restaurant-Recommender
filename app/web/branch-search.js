(() => {
  const branchForm = document.querySelector("#branch-search-form");
  const status = document.querySelector("#branch-search-status");
  const results = document.querySelector("#branch-search-results");
  const button = branchForm.querySelector('button[type="submit"]');

  function branchCard(branch) {
    const card = element("article", "", "result");
    card.append(
      element("h3", branch.name),
      element("p", branch.locality || branch.city || "Locality unavailable", "meta"),
      element("p", branch.address || "Branch address unavailable"),
    );
    if (branch.catalog_only) card.append(element("p", "Workbook listing. Branch identity needs confirmation.", "hint"));
    if (branch.demonstration) card.append(element("p", "Demonstration data", "result-tag"));
    if (branch.source || branch.google_source) card.append(sourcesList([branch.source, branch.google_source]));
    appendAttributions(card, branch.attributions);
    card.append(profileLink(branch.id));
    return card;
  }

  branchForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (button.disabled) return;
    const name = branchForm.elements.name.value.trim();
    const locality = branchForm.elements.locality.value.trim();
    if (!name || !locality) {
      status.hidden = false;
      status.textContent = "Enter a restaurant name and locality.";
      return;
    }
    button.disabled = true;
    status.hidden = false;
    status.textContent = "Searching…";
    results.replaceChildren();
    try {
      const data = await loadJson(`/restaurants/search?${new URLSearchParams({name, locality})}`);
      const count = data.restaurants.length;
      const message = count ? `Found ${count} ${count === 1 ? "result" : "results"}.` : "No results for this search.";
      status.textContent = [message, ...data.warnings].join(" ");
      results.replaceChildren(...data.restaurants.map(branchCard));
    } catch {
      status.textContent = "Search is temporarily unavailable. Please try again.";
    } finally {
      button.disabled = false;
    }
  });

  const params = new URLSearchParams(location.search);
  if (params.has("restaurant") && params.has("locality")) {
    branchForm.elements.name.value = params.get("restaurant").slice(0, 150);
    branchForm.elements.locality.value = params.get("locality").slice(0, 150);
    branchForm.requestSubmit();
  }
})();
