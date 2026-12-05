import json
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import config, discovery, providers
from app.main import app


def openai_response(data):
    return httpx.Response(
        200, request=httpx.Request("POST", "https://api.openai.com/v1/responses"),
        json={"output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(data)},
        ]}]},
    )


def tool_result(data, *, legacy=False):
    envelope = {"success": True, "data": data}
    if legacy:
        return {"content": [{"type": "text", "text": json.dumps(envelope)}]}
    return {"structuredContent": envelope}


class ProviderTest(unittest.TestCase):
    def test_web_discovery_accepts_retrieved_post_and_rejects_unretrieved_url(self):
        video = "https://www.youtube.com/watch?v=fixtureVideo"
        missing = "https://www.instagram.com/reel/unretrieved/"
        result = openai_response({"spots": [
            {"name": "Test Cafe", "sources": [
                {"url": video, "detail": "The video shows Test Cafe serving poha in Pune."},
                {"url": missing, "detail": "This URL was never retrieved."},
            ]},
        ]}).json()
        result["output"].insert(0, {
            "type": "web_search_call",
            "action": {"type": "search", "sources": [{"type": "url", "url": video}]},
        })
        response = httpx.Response(200, request=httpx.Request(
            "POST", "https://api.openai.com/v1/responses"
        ), json=result)
        catalog_spot = {
            "id": 1, "name": "Catalog Cafe", "city": "Pune", "dish": "Poha",
            "vegetarian": None, "price_inr": None, "lesser_known": None, "sources": [],
        }
        client = TestClient(app)
        endpoint = "/recommendations?discover_web=true"
        request = {"city": "Pune", "dish": "Poha", "mood": "quick"}
        with (
            patch("app.catalog.cities", return_value=["Pune"]),
            patch("app.catalog.dishes", return_value=[]),
            patch("app.catalog.candidates", return_value=[catalog_spot]),
            patch.multiple(config, OPENAI_API_KEY="fixture-key", GOOGLE_PLACES_API_KEY=""),
            patch.object(providers, "explain", return_value={}),
            patch.object(discovery.httpx, "post", return_value=response) as post,
        ):
            result = client.post(endpoint, json=request)
            self.assertEqual(result.status_code, 200)
            matches = result.json()["recommendations"]
            self.assertEqual([spot["name"] for spot in matches], ["Test Cafe"])
            self.assertEqual([source["url"] for source in matches[0]["sources"]], [video])
            self.assertTrue(matches[0]["sources"][0]["web"])
            self.assertEqual(post.call_args.kwargs["json"]["tool_choice"], "required")

            with patch.object(config, "OPENAI_API_KEY", ""):
                fallback = client.post(endpoint, json=request).json()
            self.assertEqual([spot["name"] for spot in fallback["recommendations"]], ["Catalog Cafe"])
            self.assertIn("Online discovery is unavailable", fallback["warnings"][0])

    def test_homepage_recommendation_includes_attributed_google_reviews(self):
        client = TestClient(app)
        self.assertIn("Find your next bite", client.get("/").text)
        self.assertEqual(client.get("/assets/biryani.jpg").status_code, 200)
        place = {
            "displayName": {"text": "Test Cafe"}, "formattedAddress": "Pune, Maharashtra, India",
            "rating": 4.2, "googleMapsUri": "https://maps.google.com/place",
            "reviews": [{
                "text": {"text": "I enjoyed the Pavbhaji."}, "rating": 5,
                "authorAttribution": {"displayName": "Test Author", "uri": "https://maps.google.com/profile"},
                "googleMapsUri": "https://maps.google.com/review",
            }],
        }
        candidate = {
            "id": 1, "name": "Test Cafe", "city": "Pune", "dish": "Pavbhaji",
            "vegetarian": None, "price_inr": None, "lesser_known": None, "sources": [],
        }
        with (
            patch("app.catalog.cities", return_value=["Pune"]),
            patch("app.catalog.dishes", return_value=["Biryani", "Pavbhaji"]),
            patch("app.catalog.candidates", return_value=[candidate]) as candidates,
            patch.multiple(config, OPENAI_API_KEY="", GOOGLE_PLACES_API_KEY="fixture-key"),
            patch.object(providers.httpx, "post", return_value=httpx.Response(
                200, request=httpx.Request("POST", "https://places.googleapis.com/v1/places:searchText"),
                json={"places": [place]},
            )) as post,
        ):
            result = client.post("/recommendations?include_reviews=true", json={
                "city": "Pune", "mood": "quick", "surprise_me": True,
            })
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(candidates.call_args.args[:2], ("Pune", "Pavbhaji"))
            self.assertIn("places.reviews", post.call_args.kwargs["headers"]["X-Goog-FieldMask"])
            review = result.json()["recommendations"][0]["google"]["reviews"][0]
            self.assertEqual(review["text"], "I enjoyed the Pavbhaji.")
            self.assertEqual(review["author_name"], "Test Author")
            self.assertEqual(review["maps_url"], "https://maps.google.com/review")

    def test_openai_interpretation_and_google_outlet_matching(self):
        filters_payload = {
            "city": "Pune", "dish": "Pav Bhaji", "vegetarian": True,
            "max_price_inr": None, "open_now": None, "prefer_lesser_known": None,
        }
        with patch.object(config, "OPENAI_API_KEY", "test"), patch.object(
            providers.httpx, "post", return_value=openai_response(filters_payload),
        ) as post:
            self.assertEqual(providers.interpret("Vegetarian pav bhaji in Pune").model_dump(), filters_payload)
            self.assertTrue(post.call_args.kwargs["json"]["text"]["format"]["strict"])
            self.assertFalse(post.call_args.kwargs["json"]["store"])

        place = {
            "displayName": {"text": "Test Cafe"}, "formattedAddress": "Pune, Maharashtra, India",
            "rating": 4.2, "currentOpeningHours": {"openNow": True},
        }
        venue = {"city": "Pune", "name": "Test Cafe"}
        with patch.object(config, "GOOGLE_PLACES_API_KEY", "test"), patch.object(
            providers.httpx, "post",
        ) as post:
            for places, expected in (([place], 4.2), ([place, place], None)):
                post.return_value = httpx.Response(
                    200, request=httpx.Request("POST", "https://places.googleapis.com/v1/places:searchText"),
                    json={"places": places},
                )
                result = providers.google_details(venue)
                self.assertEqual(result["rating"] if result else None, expected)
            post.side_effect = httpx.ConnectError("offline")
            self.assertIsNone(providers.google_details(venue))

    def test_free_text_discovers_food_in_an_unlisted_town(self):
        place = {
            "id": "fixture-place", "displayName": {"text": "Mountain Momos"},
            "formattedAddress": "Tawang, Arunachal Pradesh, India", "types": ["restaurant"],
            "currentOpeningHours": {"openNow": True},
            "googleMapsUri": "https://maps.google.com/place",
        }
        response = httpx.Response(
            200, request=httpx.Request("POST", "https://places.googleapis.com/v1/places:searchText"),
            json={"places": [
                {**place, "id": "other-town", "formattedAddress": "Dirang, Arunachal Pradesh, India"},
                {**place, "id": "hotel", "types": ["lodging"]},
                {**place, "id": "closed", "currentOpeningHours": {"openNow": False}},
                place, place,
            ]},
        )
        with (
            patch("app.catalog.cities", return_value=["Pune"]),
            patch("app.catalog.dishes", return_value=[]),
            patch("app.catalog.candidates", return_value=[]),
            patch.multiple(config, GOOGLE_PLACES_API_KEY="fixture-key", OPENAI_API_KEY="", OLLAMA_MODEL=""),
            patch.object(providers.httpx, "post", return_value=response) as post,
        ):
            result = TestClient(app).post("/recommendations?discover_web=true", json={
                "query": "Find momos in Tawang that are open now",
            })
            self.assertEqual(result.status_code, 200)
            data = result.json()
            self.assertEqual((data["filters"]["city"], data["filters"]["dish"]), ("Tawang", "momos"))
            self.assertTrue(data["filters"]["open_now"])
            self.assertEqual([row["name"] for row in data["recommendations"]], ["Mountain Momos"])
            spot = data["recommendations"][0]
            self.assertEqual(spot["menu_status"], "unverified")
            self.assertEqual(spot["google"]["address"], place["formattedAddress"])
            self.assertIn("Found on Google Maps", spot["reason"])
            self.assertEqual(data["warnings"], [])
            post.assert_called_once()
            self.assertEqual(post.call_args.kwargs["json"]["textQuery"], "momos in Tawang, India")
            self.assertTrue(post.call_args.kwargs["json"]["openNow"])

    def test_sparse_places_search_keeps_catalog_fallback_and_exact_filters(self):
        candidate = {
            "id": 1, "name": "Catalog Cafe", "city": "Pune", "dish": "Pavbhaji",
            "vegetarian": True, "price_inr": 100, "lesser_known": None, "sources": [],
        }
        with (
            patch("app.catalog.cities", return_value=["Pune"]),
            patch("app.catalog.dishes", return_value=["Pavbhaji"]),
            patch("app.catalog.candidates", return_value=[candidate]),
            patch.multiple(config, GOOGLE_PLACES_API_KEY="fixture-key", OPENAI_API_KEY="", OLLAMA_MODEL=""),
            patch.object(providers, "google_food_spots", return_value=None) as discovery,
            patch.object(providers, "google_details", return_value=None),
        ):
            client = TestClient(app)
            request = {"city": "Pune", "dish": "Pavbhaji"}
            fallback = client.post("/recommendations", json=request).json()
            self.assertEqual(fallback["recommendations"][0]["id"], 1)
            self.assertIn("Google Maps discovery is temporarily unavailable.", fallback["warnings"])
            filtered = client.post("/recommendations", json={**request, "max_price_inr": 120}).json()
            self.assertEqual(filtered["recommendations"][0]["price_inr"], 100)
            discovery.assert_called_once()

    def test_swiggy_selection_scopes_menu_and_handles_provider_failures(self):
        def handle(request):
            self.assertEqual(request.url, httpx.URL("https://mcp.swiggy.com/food"))
            self.assertEqual(request.headers["authorization"], "Bearer fixture-token")
            payload = json.loads(request.content)
            method = payload["method"]
            if method == "initialize":
                return httpx.Response(200, json={"result": {"protocolVersion": "2025-06-18"}})
            self.assertEqual(request.headers["mcp-protocol-version"], "2025-06-18")
            if method == "notifications/initialized":
                return httpx.Response(202)
            self.assertEqual(method, "tools/call")
            arguments = payload["params"]["arguments"]
            self.assertEqual(arguments["latitude"], 18.52)
            if payload["params"]["name"] == "search_restaurants":
                result = tool_result({"restaurants": [
                    {"id": "42", "name": "Test Cafe", "areaName": "Pune", "availabilityStatus": "OPEN"},
                    {"id": "43", "name": "Other Cafe", "availabilityStatus": "CLOSED"},
                ]})
            else:
                self.assertEqual(payload["params"]["name"], "search_menu")
                self.assertEqual(arguments["restaurantIdOfAddedItem"], "42")
                result = tool_result({"items": [
                    {"restaurant_id": "42", "name": "Pavbhaji", "inStock": 0},
                    {"restaurant_id": "43", "name": "Pav Bhaji", "inStock": 1},
                ]}, legacy=True)
            return httpx.Response(200, json={"result": result})

        api = TestClient(app)
        location = {"latitude": 18.52, "longitude": 73.86}
        headers = {"Authorization": "Bearer fixture-token"}
        menu = {"restaurant_id": "42", "dish": "Pav Bhaji", **location}
        self.assertEqual(api.post("/swiggy/menu-check", json=menu).status_code, 401)

        http_client = httpx.Client(transport=httpx.MockTransport(handle))
        # Preserve the supplied Authorization headers on the simulated provider connection.
        def client_with_transport(**kwargs):
            http_client.headers.update(kwargs["headers"])
            return http_client

        with patch("app.swiggy.httpx.Client", side_effect=client_with_transport):
            result = api.post("/swiggy/outlets", headers=headers, json={"venue": "Test Cafe", **location})
            self.assertEqual(result.status_code, 200)
            self.assertEqual([outlet["id"] for outlet in result.json()], ["42"])

        http_client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch("app.swiggy.httpx.Client", side_effect=client_with_transport):
            result = api.post("/swiggy/menu-check", headers=headers, json=menu)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            self.assertEqual(result.json()["status"], "listed")
            self.assertEqual(result.json()["items"], [{"name": "Pavbhaji", "in_stock": False}])

        for upstream_status, expected_status in ((401, 401), (429, 503), (500, 502)):
            client = httpx.Client(transport=httpx.MockTransport(
                lambda _request: httpx.Response(upstream_status)
            ))
            with patch("app.swiggy.httpx.Client", return_value=client):
                self.assertEqual(api.post("/swiggy/menu-check", headers=headers, json=menu).status_code,
                                 expected_status)
