import unittest
from unittest.mock import patch

from app import group_dining as group


class GroupTest(unittest.TestCase):
    def setUp(self):
        self.party = group.Party(city="Pune", people=8, veg=3, nonveg=5, per_person=500)
        self.place = dict(place_id="p", name="Example", address="Pune", rating=4.8, reviews=[])

    def fact(self, kind, price):
        return group.Fact(kind=kind, detail="Menu item", url="https://example.org/menu", amount=price, scope="branch")

    def test_mixed_group_cost(self):
        facts = [self.fact("veg_main", 350), self.fact("nonveg_main", 450)]
        self.assertEqual(group.assess(self.party, self.place, facts)["estimate"], 3300)
        self.assertIsNone(group.assess(self.party, self.place, facts[:1])["estimate"])
        self.assertIsNone(group.assess(self.party, self.place, [self.fact("veg_only", None)]))
        self.assertIsNone(group.assess(self.party, self.place, [self.fact("nonveg_main", 700)]))

    def test_conflicting_counts(self):
        party = self.party.model_copy(update={"people": 9})
        with patch.object(group, "generate", return_value=party):
            result = group.group_recommendations(group.GroupRequest(query="group dinner"))
        self.assertIn("do not add up", result["message"])
