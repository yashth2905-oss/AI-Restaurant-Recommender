import json as codec
import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app import config
from app.main import app


class OnlineRecommendationTest(unittest.TestCase):
    def test_filtered_discovery_and_local_ranking(self):
        filters = dict(city="Pune", dish="Poha", vegetarian=True, max_price_inr=100,
                       open_now=None, prefer_lesser_known=None)
        calls = []

        def respond(url, *, json: dict, **kwargs):
            calls.append(url)
            if url.endswith("/api/chat"):
                if len(calls) == 1:
                    result = filters
                else:
                    venues = codec.loads(json["messages"][1]["content"])["venues"]
                    self.assertEqual(len(venues), 2)
                    result = {"reasons": [{"id": v["id"], "reason": v["sources"][0]}
                                          for v in reversed(venues)]}
                body = {"message": {"content": codec.dumps(result)}}
            else:
                spots = []
                urls = []
                for index, price in enumerate([90, 80, None, 150]):
                    link = f"https://example.org/menu/{index}"
                    urls.append({"url": link})
                    spots.append({"name": f"Cafe {index}", "sources": [
                        {"url": link, "detail": f"Vegetarian poha at Cafe {index}, price {price}.",
                         "vegetarian": True, "price_inr": price}]})
                body = {"output": [{"type": "web_search_call", "action": {"sources": urls}},
                                   {"type": "message", "content": [{"type": "output_text",
                                    "text": codec.dumps({"spots": spots})}]}]}
            return httpx.Response(200, json=body, request=httpx.Request("POST", url))

        with (
            patch.multiple(config, OPENAI_API_KEY="fixture", GOOGLE_PLACES_API_KEY="", OLLAMA_MODEL="fixture"),
            patch("httpx.post", side_effect=respond),
        ):
            response = TestClient(app).post("/recommendations?discover_web=true",
                json={"query": "Vegetarian poha in Pune under 100"})
        result = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result["interpretation"], "ollama")
        self.assertEqual(result["explanation_mode"], "ollama")
        self.assertEqual([r["name"] for r in result["recommendations"]], ["Cafe 1", "Cafe 0"])
