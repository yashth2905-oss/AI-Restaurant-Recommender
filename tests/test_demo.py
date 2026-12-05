import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import catalog, config
from app.main import app
from scripts.import_workbook import import_workbook


class ExamDemoTest(unittest.TestCase):
    def test_import_recommend_and_review(self):
        with TemporaryDirectory() as directory:
            with (
                patch.object(catalog, "DATABASE", Path(directory) / "test.sqlite3"),
                patch.multiple(config, OPENAI_API_KEY="", GOOGLE_PLACES_API_KEY="",
                               REVIEWER_API_KEY="test-reviewer-key"),
                TestClient(app) as client,
            ):
                self.assertEqual(client.get("/health").json()["venue_dish_records"], 1540)
                self.assertIsNone(import_workbook(config.WORKBOOK))
                self.assertEqual(len(client.get("/cities").json()), 16)
                self.assertIn("Pavbhaji", client.get("/food-items", params={"city": "Pune"}).json())
                self.assertEqual(client.get("/docs").status_code, 200)

                sample = client.post("/recommendations", json={
                    "query": "Find places for pav bhaji in Pune",
                }).json()
                self.assertEqual(sample["status"], "ok")
                self.assertEqual(sample["interpretation"], "catalog")
                self.assertEqual(sample["recommendations"][0]["menu_status"], "unverified")

                submission = client.post("/submissions", json={
                    "venue": "Test Venue", "city": "Pune", "dish": "Pav Bhaji",
                    "source_url": "https://example.org/venue",
                })
                self.assertEqual(submission.status_code, 201)
                endpoint = f'/admin/submissions/{submission.json()["id"]}'
                request = {"city": "Pune", "dish": "Pav Bhaji", "max_price_inr": 150}
                self.assertEqual(client.post("/recommendations", json=request).json()["status"],
                                 "no_matches")
                decision = {"status": "approved", "note": "Fixture menu and branch checked.",
                            "price_inr": 120}
                self.assertEqual(client.patch(endpoint, json=decision).status_code, 401)

                auth = {"X-Reviewer-Key": "test-reviewer-key"}
                pending = client.get("/admin/submissions", headers=auth).json()
                self.assertEqual([row["id"] for row in pending], [submission.json()["id"]])
                self.assertEqual(client.patch(endpoint, json=decision, headers=auth).status_code, 200)
                self.assertEqual(client.patch(endpoint, json=decision, headers=auth).status_code, 409)
                results = client.post("/recommendations", json=request).json()["recommendations"]
                self.assertEqual([result["name"] for result in results], ["Test Venue"])
                self.assertTrue(results[0]["sources"][0]["reviewer_checked"])
                self.assertEqual(results[0]["menu_status"], "unverified")
