"""Tests for the inbound routing table. Dummy data only."""
import unittest

from router import LEADS, load_leads, route


def run_all():
    seen = set()
    return {row["lead_id"]: row for row in (route(lead, seen) for lead in LEADS)}


class TestRouter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = run_all()

    def test_sample_file_loads_ten_dummy_leads(self):
        self.assertEqual(len(load_leads()), 10)

    def test_territory_routing_and_sla(self):
        self.assertEqual(self.rows["L01"]["owner"], "Owner A (dummy)")
        self.assertEqual(self.rows["L01"]["sla_due_utc"], "2026-12-16 18:30 UTC")
        self.assertEqual(self.rows["L02"]["owner"], "Owner D (dummy)")
        self.assertEqual(self.rows["L02"]["sla_due_utc"], "2026-12-16 16:30 UTC")

    def test_existing_account_beats_territory(self):
        self.assertEqual(self.rows["L03"]["owner"], "Account owner E (dummy)")

    def test_smb_goes_to_pooled_queue_with_24h_sla(self):
        self.assertEqual(self.rows["L07"]["owner"], "Pooled queue (dummy)")
        self.assertEqual(self.rows["L07"]["sla_due_utc"], "2026-12-17 14:30 UTC")

    def test_duplicate_email_fails_closed(self):
        self.assertEqual(self.rows["L05"]["status"], "FAIL")
        self.assertIn("Duplicate", self.rows["L05"]["reason"])

    def test_missing_segment_or_region_fails_closed(self):
        self.assertEqual(self.rows["L04"]["status"], "FAIL")
        self.assertEqual(self.rows["L08"]["status"], "FAIL")

    def test_personal_domain_fails_closed(self):
        self.assertEqual(self.rows["L06"]["status"], "FAIL")
        self.assertIn("Personal email domain", self.rows["L06"]["reason"])

    def test_unknown_territory_fails_closed_not_crash(self):
        lead = ("L99", "Dummy", "Nowhere Demo", "nowhere.invalid",
                "x@nowhere.invalid", "mid-market", "APAC", "demo request")
        result = route(lead, set())
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("No territory rule", result["reason"])

    def test_counts(self):
        routed = sum(r["status"] == "ROUTED" for r in self.rows.values())
        self.assertEqual((routed, len(self.rows) - routed), (6, 4))


if __name__ == "__main__":
    unittest.main(verbosity=2)
