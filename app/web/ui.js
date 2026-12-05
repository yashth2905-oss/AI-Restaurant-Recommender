async function loadJson(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = new Error(`Request failed with status ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function safeUrl(value) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

function externalLink(label, value) {
  const url = safeUrl(value);
  if (!url) return element("span", label);
  const link = element("a", label);
  link.href = url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function profileLink(id, label = "View branch profile") {
  const link = element("a", label, "profile-link");
  link.href = `/restaurant?${new URLSearchParams({branch: id})}`;
  return link;
}

const sourceKinds = {
  official: "Official",
  publication: "Publication",
  diner_review: "Diner review",
  promotion: "Restaurant promotion",
  sponsored: "Sponsored",
  google_places: "Google Maps",
  workbook: "Workbook source",
  loyalty: "Verified loyalty data",
};

function sourcesList(sources) {
  const list = element("ul", "", "source-links");
  const unique = new Map(sources.filter(Boolean).map(source => [source.url, source]));
  for (const source of unique.values()) {
    const item = element("li");
    item.append(externalLink(source.name, source.url));
    const kind = source.kind === "google_places" ? "" : ` · ${sourceKinds[source.kind] || source.kind}`;
    const published = source.published_on ? ` · Published ${source.published_on}` : "";
    const checked = source.checked_on ? `Checked ${source.checked_on}` : "Check date unavailable";
    item.append(element("small", `${kind} · ${checked}${published}`));
    list.append(item);
  }
  return list;
}

function appendAttributions(target, attributions) {
  for (const attribution of attributions ?? []) {
    if (attribution.provider) {
      const line = element("small");
      line.append(externalLink(attribution.provider, attribution.providerUri));
      target.append(line);
    }
  }
}

function reviewCard(review) {
  const card = element("div", "", "review");
  const head = element("div", "", "review-head");
  const author = element("div", "", "author");
  const photo = safeUrl(review.author_photo_url);
  if (photo) {
    const avatar = element("img");
    avatar.src = photo;
    avatar.alt = "";
    avatar.loading = "lazy";
    avatar.referrerPolicy = "no-referrer";
    avatar.addEventListener("error", () => avatar.remove(), { once: true });
    author.append(avatar);
  }
  author.append(externalLink(review.author_name, review.author_url));
  head.append(author);
  if (review.rating != null) head.append(element("span", `★ ${review.rating} / 5`, "rating"));
  card.append(head);
  if (review.relative_time) card.append(element("small", review.relative_time));
  card.append(element("p", review.text), externalLink("View review on Google Maps", review.maps_url));
  return card;
}

function googlePanel(google) {
  const section = element("div", "", "google");
  const head = element("div", "", "google-head");
  const credit = element("span", "Google Maps", "google-title");
  credit.translate = false;
  head.append(credit);
  if (google.rating != null) {
    const count = google.rating_count == null ? "" : ` (${google.rating_count.toLocaleString()} ratings)`;
    head.append(element("span", `★ ${google.rating.toFixed(1)} / 5${count}`, "rating"));
  }
  section.append(head);
  if (google.address) section.append(element("small", google.address));
  if (google.open_now != null) {
    section.append(element("small", google.open_now ? "Open now" : "Closed now"));
  }
  const [first, ...more] = google.reviews ?? [];
  if (first) section.append(reviewCard(first));
  else section.append(element("small", "No written reviews were returned for this listing."));
  if (more.length) {
    const details = element("details");
    details.append(element("summary", `Read ${more.length} more ${more.length === 1 ? "review" : "reviews"}`));
    details.append(...more.map(reviewCard));
    section.append(details);
  }
  const footer = element("div", "", "google-footer");
  if (safeUrl(google.maps_url)) footer.append(externalLink("Open place on Google Maps", google.maps_url));
  appendAttributions(footer, google.third_party_attributions);
  if (footer.childNodes.length) section.append(footer);
  return section;
}

