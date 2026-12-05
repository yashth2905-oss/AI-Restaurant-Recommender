import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import config, restaurants
from app.main import app
from app.restaurant_evidence import Citation, Experience, RepeatMetric, independent_experiences


class RestaurantProfileTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.today = date(2026, 11, 27)
        self.branches, warnings = restaurants.curated_branches()
        self.assertFalse(warnings)

    def test_search_and_open_the_correct_branch_with_conflicting_hours(self):
        delhi, mumbai = self.branches[:2]
        places = [{
            "id": branch.google_place_id, "displayName": {"text": branch.name},
            "formattedAddress": restaurants.first_fact(branch, "address"),
        } for branch in (delhi, mumbai)]
        # Simulate two branches returned together as though a search covered both addresses.
        hours = {
            "weekdayDescriptions": ["Friday: 1:00–3:00 PM"],
            "periods": [{"open": {"day": 5, "hour": 13}, "close": {"day": 5, "hour": 15}}],
        }

        def place_details(place_id, fields):
            self.assertIn("reviews", fields)
            place = next(place for place in places if place["id"] == place_id)
            return {
                **place, "regularOpeningHours": hours,
                "reviews": [{"text": {"text": f"Review for {place_id}"},
                             "authorAttribution": {"displayName": "Example diner"},
                             "googleMapsUri": "https://maps.google.com/review"}],
            }

        with (
            patch.object(config, "GOOGLE_PLACES_API_KEY", "fixture-key"),
            patch.object(restaurants, "today_in_india", return_value=self.today),
            patch.object(restaurants.catalog, "restaurant_listings", return_value=[]),
            patch.object(restaurants.providers, "google_text_search", return_value=places) as lookup,
            patch.object(restaurants.providers, "google_place", side_effect=place_details),
        ):
            for branch, expected_year in ((delhi, 2017), (mumbai, 2023)):
                result = self.client.get("/restaurants/search", params={"name": "Indian Accent", "locality": branch.city})
                self.assertEqual(result.status_code, 200)
                found = result.json()["restaurants"]
                self.assertEqual([item["id"] for item in found], [branch.profile_id])
                self.assertIn(branch.city, found[0]["address"])
                self.assertEqual(result.headers["cache-control"], "no-store")
                page = self.client.get("/restaurant", params={"branch": found[0]["id"]})
                self.assertIn("branch-profile", page.text)
                profile = self.client.get(f'/restaurants/profile/{found[0]["id"]}').json()
                self.assertEqual(profile["branch_opened"]["year"], expected_year)
                self.assertEqual(profile["brand_founded"]["year"], 2009)
                self.assertIn("hours", profile["conflicts"])
                self.assertEqual(len(profile["facts"]["hours"]), 2)
                self.assertEqual(profile["google"]["reviews"][0]["text"], f"Review for {branch.google_place_id}")
                self.assertEqual(profile["return_visits"]["kind"], "insufficient")
            self.assertIn("addressComponents", lookup.call_args.kwargs["fields"])

    def test_recommendations_apply_requirements_and_link_explanations_to_sources(self):
        request = {
            "locality": "Lodhi Road", "cuisine": "Indian", "dish": "Dal Sultani",
            "diet": "vegetarian", "budget_for_two_inr": 9000, "occasion": "quick_lunch",
        }
        with (
            patch.object(config, "GOOGLE_PLACES_API_KEY", ""),
            patch.object(restaurants, "today_in_india", return_value=self.today),
        ):
            result = self.client.post("/restaurants/recommendations", json=request)
            self.assertEqual(result.status_code, 200)
            shown = result.json()["recommendations"]
            self.assertEqual([row["id"] for row in shown], ["branch:indian-accent-the-lodhi"])
            self.assertIn("Dal Sultani", shown[0]["why"])
            self.assertTrue(shown[0]["trade_off"])
            self.assertTrue(all(item["url"].startswith("https://") and item["checked_on"] for item in shown[0]["sources"]))
            for filters in ({"budget_for_two_inr": 7999}, {"diet": "vegan"}, {"locality": "Mumbai"}):
                empty = self.client.post("/restaurants/recommendations", json={**request, **filters}).json()
                self.assertEqual(empty["recommendations"], [])
                self.assertTrue(empty["warnings"])
            profile = self.client.get("/restaurants/profile/" + shown[0]["id"]).json()
            self.assertIn("Live Google Maps details are unavailable.", profile["warnings"][0])
            self.assertEqual({dish["name"] for dish in profile["menu"]}, {"Dal Sultani", "Baked paneer"})
            self.assertEqual(profile["praised_dishes"][0]["dish"], "Blue cheese naan")

    def test_repeat_visit_counts_use_only_unique_recent_first_person_review_evidence(self):
        branches = self.branches[0].model_copy(deep=True)
        rows = [
            ("r1", "A", "I come here every Sunday.", date(2026, 11, 1), "diner_review"),
            ("copy", "A", "I come here every Sunday! Nice restaurant.", date(2026, 10, 1), "diner_review"),
            ("r2", "B", "We have been here several times.", date(2026, 10, 5), "diner_review"),
            ("r3", "C", "I would come back next time.", date(2026, 9, 1), "diner_review"),
            ("r4", "D", "My food was hot on arrival.", date(2026, 9, 1), "diner_review"),
            ("r5", "E", "I came back from a holiday before dinner.", date(2026, 9, 1), "diner_review"),
            ("old", "F", "I come here weekly.", date(2025, 1, 1), "diner_review"),
            ("ad", "G", "I come here monthly.", date(2026, 10, 1), "sponsored"),
        ]
        for tag, person, text, published, kind in rows:
            branches.sources[tag] = Citation(
                name=tag, url=f"https://reviews.example/branch?review={tag}", kind=kind,
                checked_on=self.today, published_on=published,
            )
            branches.experiences.append(Experience(source=tag, contributor=person, excerpt=text))
        experiences = list(independent_experiences(branches, self.today))
        sample = restaurants.review_evidence(experiences, self.today)
        self.assertEqual((sample["kind"], sample["mentions"], sample["examined"]), ("review_mentions", 2, 5))
        self.assertEqual({source["name"] for source in sample["sources"]}, {"r1", "r2"})
        metric = RepeatMetric(source="cohort", period_start=date(2026, 1, 1), period_end=date(2026, 6, 30),
                              repeat_customers=5, customers=25, definition="At least two bookings attended",
                              denominator_definition="Unique anonymized booking customers")
        loyalty = restaurants.review_evidence(experiences, self.today, metric, {"name": "cohort"})
        self.assertEqual((loyalty["kind"], loyalty["percentage"], loyalty["customers"]), ("loyalty", 20, 25))

    def test_profile_lookup_returns_a_clear_error_for_unavailable_live_branch(self):
        with patch.object(restaurants.providers, "google_place", return_value=None):
            self.assertEqual(self.client.get("/restaurants/profile/google:test-id").status_code, 503)
        self.assertEqual(self.client.get("/restaurants/profile/invalid").status_code, 404)

    def test_occasion_fit_precedes_google_ratings(self):
        delhi, _, bukhara = self.branches[:3]
        branches = [branch.model_copy(deep=True) for branch in (delhi, bukhara)]
        for branch in branches:
            branch.experiences = []
        with (
            patch.object(config, "GOOGLE_PLACES_API_KEY", "fixture-key"),
            patch.object(restaurants, "today_in_india", return_value=self.today),
            patch.object(restaurants, "curated_branches", return_value=(branches, [])),
            patch.object(restaurants, "google_rank_signal", side_effect=lambda place_id: {
                "rating": 2.0 if place_id == delhi.google_place_id else 5.0,
            }),
        ):
            request = {"locality": "New Delhi", "cuisine": "Indian", "limit": 2}
            tied = self.client.post("/restaurants/recommendations", json=request).json()["recommendations"]
            self.assertEqual([item["id"] for item in tied], [bukhara.profile_id, delhi.profile_id])
            group = self.client.post("/restaurants/recommendations", json={**request, "occasion": "group"})
            self.assertEqual([item["id"] for item in group.json()["recommendations"]],
                             [delhi.profile_id, bukhara.profile_id])

    def test_italian_pasta_in_new_delhi_matches_documented_budget(self):
        with (
            patch.object(config, "GOOGLE_PLACES_API_KEY", ""),
            patch.object(restaurants, "today_in_india", return_value=self.today),
        ):
            needs = {"locality": "New Delhi", "cuisine": "Italian", "dish": "Pasta", "budget_for_two_inr": 9000}
            response = self.client.post("/restaurants/recommendations", json=needs)
            response.raise_for_status()
            match, = response.json()["recommendations"]
            self.assertEqual(match["id"], "branch:san-gimignano-the-imperial")
            self.assertIn("2,700", match["why"])
            profile = self.client.get("/restaurants/profile/" + match["id"]).json()
            self.assertEqual(profile["price_for_two"]["high_inr"], 2700)
            needs["budget_for_two_inr"] = 2699
            self.assertEqual(self.client.post("/restaurants/recommendations", json=needs).json()["recommendations"], [])
