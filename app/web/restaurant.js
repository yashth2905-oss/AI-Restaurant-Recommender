(() => {
  const status = document.querySelector("#profile-status");
  const profile = document.querySelector("#branch-profile");
  const sections = document.querySelector("#profile-sections");
  const topics = {
    food: "Food", service: "Service", ambience: "Ambience", value: "Value",
    waiting: "Waiting time", consistency: "Consistency",
  };
  const occasions = {
    family: "Family meal", quick_lunch: "Quick lunch", quiet_dinner: "Quiet dinner",
    group: "Group outing", local_cuisine: "Exploring local cuisine",
  };
  const labels = {
    locality: "Locality", landmark: "Nearby landmark", address: "Address", hours: "Opening hours",
    cuisine: "Cuisine", phone: "Phone", reservation: "Reservations", seating: "Seating",
    parking: "Parking", accessibility: "Accessibility",
  };

  function section(title) {
    const node = element("section", "", "feature-card profile-section");
    node.append(element("h2", title));
    sections.append(node);
    return node;
  }

  function field(grid, name) {
    const item = element("div", "", "profile-fact");
    grid.append(item);
    item.append(element("dt", name));
    const value = element("dd");
    item.append(value);
    return value;
  }

  function addFacts(grid, branch, keys) {
    for (const key of keys) {
      const item = field(grid, labels[key]);
      const values = branch.facts?.[key] ?? [];
      if (branch.conflicts?.includes(key)) {
        item.append(element("p", "Sources disagree. Confirm with the restaurant before visiting.", "discrepancy"));
      }
      if (!values.length) {
        item.append(element("p", "Information unavailable.", "hint"));
        continue;
      }
      for (const [index, fact] of values.entries()) {
        if (index && !branch.conflicts?.includes(key) && fact.value === values[0].value) continue;
        if (index && key === "hours" && !branch.conflicts?.includes(key)) {
          const extraHours = element("details");
          extraHours.append(element("summary", "See additional hours"), element("p", fact.value),
            sourcesList([fact.source]));
          item.append(extraHours);
        } else {
          item.append(element("p", fact.value), sourcesList([fact.source]));
        }
      }
    }
  }

  function visitPlan(branch) {
    const node = section("Plan your visit");
    const grid = element("dl", "", "visit-grid");
    node.append(grid);
    addFacts(grid, branch, ["locality", "landmark", "address", "hours", "cuisine", "phone", "reservation"]);
    const price = field(grid, "Approximate price for two");
    if (branch.price_for_two) {
      const {low_inr, high_inr, basis, source} = branch.price_for_two;
      const rupees = amount => amount.toLocaleString("en-IN", {style: "currency", currency: "INR", maximumFractionDigits: 0});
      const amount = low_inr === high_inr ? rupees(low_inr) : `${rupees(low_inr)}–${rupees(high_inr)}`;
      price.append(element("p", amount), element("p", basis, "hint"), sourcesList([source]));
    } else {
      price.append(element("p", "A sourced price for two is unavailable.", "hint"));
    }
  }

  function reputation(branch) {
    const node = section("What it is known for");
    if (!branch.menu?.length && !branch.praised_dishes?.length) {
      node.append(element("p", "Branch-specific dishes are unavailable.", "hint"));
    }
    for (const dish of branch.menu ?? []) {
      const row = element("div", "", "profile-entry");
      row.append(element("h3", dish.name),
        element("p", dish.house_specialty ? "House specialty" : "Listed on the menu", "result-tag"),
        element("p", dish.description), sourcesList([dish.source]));
      for (const item of dish.praise) row.append(report(item));
      if (!dish.praise.length) row.append(element("p", "Independent dish-specific reports are limited.", "hint"));
      node.append(row);
    }
    for (const item of branch.praised_dishes ?? []) {
      const row = element("div", "", "profile-entry");
      row.append(element("h3", item.dish), element("p", "Current menu listing unverified", "result-tag"), report(item));
      node.append(row);
    }
  }

  function history(branch) {
    const node = section("History in this locality");
    if (branch.branch_opened) {
      const {year, approx_years, source} = branch.branch_opened;
      const duration = approx_years === 0 ? "Opened this year" :
        `About ${approx_years} ${approx_years === 1 ? "year" : "years"} at this location`;
      node.append(element("p", `Opened in ${year}. ${duration}, based on the opening year.`), sourcesList([source]));
    } else {
      node.append(element("p", "The branch opening year is unverified.", "hint"));
    }
    if (branch.brand_founded) {
      node.append(element("h3", "Brand history"),
        element("p", `The original restaurant opened in ${branch.brand_founded.year}.`),
        sourcesList([branch.brand_founded.source]));
    }
  }

  function report(item) {
    const row = element("div", "", "profile-report");
    const diners = item.diner_count;
    let summary = `${item.count} independent ${item.count === 1 ? "account" : "accounts"} · ${diners} from diners · ${item.recent_count} in the past 12 months`;
    if (item.count === 1) summary = `Single account · ${diners ? "Diner review" : "Editorial coverage"}`;
    row.append(element("p", item.text), element("p", summary, "hint"), sourcesList(item.sources));
    return row;
  }

  function experience(branch) {
    const node = section("What the experience is like");
    const grid = element("dl", "", "visit-grid");
    node.append(grid);
    for (const [topic, label] of Object.entries(topics)) {
      const entry = field(grid, label);
      const themes = (branch.themes ?? []).filter(item => item.topic === topic);
      if (!themes.length) entry.append(element("p", "Independent evidence is limited.", "hint"));
      for (const item of themes) entry.append(report(item));
    }
    const diet = field(grid, "Dietary options");
    const diets = branch.diets ?? [];
    if (diets.length) {
      diet.append(element("p", diets.map(item => item.name.replace("_", " ")).join(", ")),
        sourcesList(diets.map(item => item.source)));
    } else if (branch.google_vegetarian != null) {
      diet.append(element("p", branch.google_vegetarian ? "Vegetarian food reported." : "Vegetarian food reported unavailable."),
        sourcesList([branch.google_source]));
    } else {
      diet.append(element("p", "Dietary details are unavailable.", "hint"));
    }
    addFacts(grid, branch, ["seating", "parking", "accessibility"]);
    const summary = branch.google_review_summary;
    if (summary?.text?.text && summary.disclosureText?.text && summary.reviewsUri && summary.flagContentUri) {
      const google = element("div", "", "google profile-report");
      google.append(element("h3", "Google Maps review summary"), element("p", summary.text.text),
        element("p", summary.disclosureText.text, "hint"),
        externalLink("Read the reviews", summary.reviewsUri), document.createTextNode(" · "),
        externalLink("Report this summary", summary.flagContentUri), sourcesList([branch.google_source]));
      node.append(google);
    }
    if (branch.google) {
      node.append(element("h3", "Google Maps reviews"), googlePanel(branch.google), sourcesList([branch.google_source]));
    }
  }

  function suitability(branch) {
    const node = section("Who it suits");
    const grid = element("dl", "", "visit-grid");
    for (const [key, label] of Object.entries(occasions)) {
      const entry = field(grid, label);
      const matches = (branch.occasion_fit ?? []).filter(item => item.occasion === key);
      if (!matches.length) entry.append(element("p", "Evidence is limited for this occasion.", "hint"));
      for (const item of matches) {
        if (item.trade_off) entry.append(element("p", "Trade-off", "result-tag"));
        entry.append(element("p", item.text), sourcesList([item.source]));
      }
    }
    node.append(grid);
  }

  function repeatVisits(branch) {
    const node = section("Do people come back?");
    const data = branch.return_visits;
    if (data.kind === "loyalty") {
      node.append(element("p", `${data.repeat_customers} of ${data.customers} customers (${data.percentage}%) met the repeat-visit definition.`),
        element("p", `Period ${data.period_start} to ${data.period_end}. ${data.definition}`),
        element("p", `Customers counted: ${data.denominator_definition}`));
    } else if (data.kind === "review_mentions") {
      node.append(element("p", `${data.mentions} of ${data.examined} recent reviews examined explicitly mentioned a return visit or repeat habit.`),
        element("p", `Review period ${data.period_start} to ${data.period_end}. This counts mentions in the reviews examined. It cannot establish the share of all customers who return.`));
    } else {
      node.append(element("p", `Too little evidence to assess repeat visits. ${data.examined} eligible dated reviews with text were available for this branch.`));
    }
    if (data.sources.length) node.append(sourcesList(data.sources));
  }

  function render(branch) {
    document.title = `${branch.name} | Crave & Co.`;
    document.querySelector("#profile-title").textContent = branch.name;
    document.querySelector("#profile-locality").textContent = branch.locality || branch.city || "Restaurant profile";
    document.querySelector("#profile-address").textContent = branch.address || "Branch address unavailable";
    const actions = document.querySelector("#profile-actions");
    if (branch.directions_url) actions.append(externalLink("Get directions", branch.directions_url));
    if (branch.website_url) actions.append(externalLink("Website shown by Google Maps", branch.website_url));
    if (branch.catalog_only) {
      const link = element("a", "Find a confirmed branch", "profile-link");
      link.href = `/?${new URLSearchParams({restaurant: branch.name, locality: branch.locality})}#find-restaurant`;
      actions.append(link);
    }
    const notices = document.querySelector("#profile-notices");
    if (branch.demonstration) notices.append(element("p", "Demonstration data", "result-tag"));
    if (branch.google_business_status === "CLOSED_TEMPORARILY" || branch.google_business_status === "CLOSED_PERMANENTLY") {
      const closed = branch.google_business_status === "CLOSED_TEMPORARILY" ? "temporarily" : "permanently";
      notices.append(element("p", `Google Maps reports this branch is ${closed} closed.`, "discrepancy"),
        sourcesList([branch.google_source]));
    }
    for (const message of branch.warnings) notices.append(element("p", message, "status"));
    if (branch.source || branch.google_source) notices.append(sourcesList([branch.source, branch.google_source]));
    if (branch.catalog_only) {
      const catalogSection = section("Workbook dish suggestions");
      if (!branch.catalog_dishes.length) catalogSection.append(element("p", "Dish evidence unavailable."));
      for (const dish of branch.catalog_dishes) {
        catalogSection.append(element("h3", dish.name));
        if (dish.sources.length) catalogSection.append(sourcesList(dish.sources));
      }
    } else {
      visitPlan(branch);
      reputation(branch);
      history(branch);
      experience(branch);
      suitability(branch);
    }
    repeatVisits(branch);
    if (branch.promotions?.length) section("Promotions and sponsored coverage").append(sourcesList(branch.promotions));
    profile.hidden = false;
    status.hidden = true;
  }

  const id = new URLSearchParams(location.search).get("branch");
  if (!id) {
    status.textContent = "Choose a branch from the restaurant search.";
    return;
  }
  loadJson(`/restaurants/profile/${encodeURIComponent(id)}`).then(render).catch(error => {
    status.textContent = error.status === 404 ? "This branch profile was not found." :
      "Branch details are temporarily unavailable. Try again or return to search.";
  });
})();
