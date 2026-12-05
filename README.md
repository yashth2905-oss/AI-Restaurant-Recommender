# AI Food Spot Recommender

The local app and catalog were tested with a Hyderabad biryani search. The next step is to configure the API credentials you want to use and test the results.


## Run locally from VS Code

Open **Terminal > New Terminal** from the project folder and run:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Open [the app](http://127.0.0.1:8001/). Port 8000 was occupied during setup. Keep the terminal open while using the app and press **Ctrl+C** in that terminal to stop it.

## Run the local recommendation model

Install [Ollama for Windows](https://ollama.com/download/windows), start Ollama, and run `ollama pull qwen3:4b` in PowerShell. The browser search uses the local chat endpoint on port 11434 for question interpretation and ranking. Set `OLLAMA_MODEL` in `.env` to select another installed model. The app uses keyword parsing and source order when the model is unavailable.

## Configure internet results

Open the existing `.env` file in VS Code. Copy your keys directly into the corresponding lines, then save and restart the server.

- `GOOGLE_PLACES_API_KEY` adds Google Maps ratings, reviews, and open-now status to matched restaurants. Reuse your existing key if its Google Cloud project has billing enabled and the key can call Places API (New). [Google Places setup](https://developers.google.com/maps/documentation/places/web-service/get-api-key)
- `OPENAI_API_KEY` enables broader web discovery from sources such as restaurant menus and food guides. [OpenAI API keys](https://platform.openai.com/api-keys) · [API billing](https://platform.openai.com/settings/organization/billing/overview)

Use [the health check](http://127.0.0.1:8001/health) to confirm that `google_places` or `openai` is `true` under `provider_keys_configured`. That confirms the app loaded the corresponding key. To test web discovery, search for **Hyderabad** and **Biryani**, or ask for vegetarian biryani under ₹500. Filtered web results require a retrieved source supporting the requested constraints. Catalog results are labeled when online discovery has no matches.

## Restaurant profiles and recommendations

- In **Find a restaurant**, search for **Indian Accent** in **Mumbai** or **New Delhi**. Select a result by address to open its dedicated profile. Existing food-spot cards open a profile or take you to the branch selector. Google-only listings need a working Places API (New) key with Text Search and Place Details access.
- The evidence-based recommendations API applies locality, cuisine, dish, dietary and budget requirements using documented branch evidence. Occasion is a ranking preference, and Google ratings break ties. Test this API from Swagger or Postman.
- Swagger documents `GET /restaurants/search`, `GET /restaurants/profile/{branch_id}`, and `POST /restaurants/recommendations`. The Postman collection includes all three in **Restaurant profiles and evidence**. Clients should use the ID returned by search or recommendations. Prefixes identify reviewed branches, Google Place IDs, and workbook listings. A workbook listing may have several matching branches and carries only city-level dish suggestions.

### Maintain reviewed branch evidence

The bundled `data/restaurant_evidence.json` contains reviewed examples for four real branches, including San Gimignano for Italian pasta searches in New Delhi. Set `RESTAURANT_EVIDENCE_FILE` to use a different file. Validate edits from the project root:

```powershell
.\.venv\Scripts\python.exe -c "from app.restaurants import curated_branches; branches, warnings = curated_branches(); print(len(branches), warnings); raise SystemExit(bool(warnings))"
```

- Give each physical branch its own ID. Link a Google Place ID only after checking the branch address against an independent or official source. Use the branch's official pages for menus, dietary claims and price estimates. A price record specifies the basis, which dishes and diets it covers, and the documented upper estimate for two.
- Every claim references a source in the branch's `sources` object. Record a URL and `checked_on` date, and add the publication date when known. For comparing regular hours, supply structured `intervals` with Sunday numbered 0, 24-hour times, and the opening day for an overnight interval.
- Add independent observations from permitted publications or authorized first-person review exports. Give copied or syndicated material the same contributor or publisher group and label restaurant promotions and sponsored items explicitly. For Instagram or Facebook, use branch-specific material obtained through authorized access and record its provenance in this file. Google details and attributed reviews are fetched on demand and displayed with their source. The app does not download or republish Google reviews as a local analysis dataset.
- The repeat-visit section accepts a verified, anonymized branch cohort with a completed period, denominator and definitions, or uses explicit first-person repeat mentions in at least five deduplicated, authorized reviews with dates and text from the past 365 days. Supply short, authorized excerpts and pseudonymous contributor IDs. Google review excerpts shown in the profile are excluded from the repeat sample. No verified cohort or authorized review sample is bundled.
- Mark invented examples with `demonstration: true`. They are excluded from ordinary search and recommendations. Direct example profiles are labeled and do not query Google.

## Group dining

In the question box, select **Group dining** or ask about a group of people. Try “We have 8 people, 3 vegetarian and 5 non-vegetarian, in Pune with ₹500 per person.” Swagger exposes the same flow at `POST /group-recommendations` with a JSON `query` field. Local Ollama interprets the request and summarizes available evidence. Google Places supplies branch identities, ratings and attributed reviews. OpenAI web search can supply branch menus, independent reviews and public Instagram counts when retrievable. Unknown fields are labeled on each card. Estimates assume one main per diner before extras.
