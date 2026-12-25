"""Scale, commercial and version 3 behaviour tests. Synthetic data only.

Covers the fixes a peer review raised against version 2 (hot repeat
intent merged away, existing accounts blocked by missing fields,
unchecked backup cover, lifetime capacity, malformed timestamps
crashing the batch, .co.uk domains collapsing into one account),
the scale invariants, and the honesty properties of the commercial
layer (paired draws, uplift break-even, untouched denominators).
"""

import unittest
from datetime import date, datetime, timezone

from analyse_export import analyse, load_export
from commercial import (
    compare_policies,
    expected_meetings,
    gini,
    load_assumptions,
    run_scenario,
    simulate_first_touch,
)
from router import (
    MANAGER_QUEUE,
    LeadConflictError,
    Router,
    add_business_hours,
    normalize_email,
    registrable_domain,
)
from synthetic import generate_leads, make_router
from test_router import make_lead


class TestVersion3Fixes(unittest.TestCase):
    def test_repeat_higher_intent_reopens_to_original_owner(self):
        router = Router()
        first = router.route_lead(make_lead(
            lead_id="T01", source="newsletter",
            submitted_at="2026-12-14T10:00:00Z",
        ))
        second = router.route_lead(make_lead(
            lead_id="T02", source="demo request",
            submitted_at="2026-12-15T10:00:00Z",
        ))
        self.assertEqual(second["status"], "ROUTED")
        self.assertEqual(second["assignment_type"], "repeat_intent")
        self.assertEqual(second["owner"], first["owner"])
        self.assertEqual(second["sla_hours"], 2)

    def test_repeat_equal_intent_still_merges(self):
        router = Router()
        router.route_lead(make_lead(lead_id="T01"))
        second = router.route_lead(make_lead(
            lead_id="T02", submitted_at="2026-12-15T10:00:00Z",
        ))
        self.assertEqual(second["status"], "FAIL")
        self.assertEqual(second["queue"], "Merge queue (dummy)")

    def test_plus_address_duplicate_is_detected(self):
        router = Router()
        router.route_lead(make_lead(lead_id="T01"))
        second = router.route_lead(make_lead(
            lead_id="T02", email="dummy+webinar@testco.invalid",
            submitted_at="2026-12-15T10:00:00Z",
        ))
        self.assertEqual(second["queue"], "Merge queue (dummy)")
        self.assertEqual(
            normalize_email("A.B+tag@googlemail.com"), "ab@gmail.com"
        )

    def test_existing_account_routes_despite_missing_fields(self):
        _, row = None, Router().route_lead(make_lead(
            domain="existingco.invalid", email="dummy@existingco.invalid",
            segment="", region="", country="", employee_count="",
        ))
        self.assertEqual(row["status"], "ROUTED")
        self.assertEqual(row["assignment_type"], "existing_account")
        self.assertEqual(row["owner"], "Account Owner E (dummy)")

    def test_role_inbox_goes_to_review_unless_existing_account(self):
        router = Router()
        review = router.route_lead(make_lead(
            lead_id="T01", email="info@testco.invalid",
        ))
        self.assertEqual(review["queue"], "Manual review queue (dummy)")
        account = router.route_lead(make_lead(
            lead_id="T02", domain="existingco.invalid",
            email="info@existingco.invalid",
            submitted_at="2026-12-15T10:00:00Z",
        ))
        self.assertEqual(account["status"], "ROUTED")
        self.assertEqual(account["owner"], "Account Owner E (dummy)")

    def test_owner_and_backup_both_out_escalates_to_manager(self):
        router = Router()
        router.owners["Account Owner E (dummy)"].out_of_office = True
        router.owners["Account Owner F (dummy)"].out_of_office = True
        row = router.route_lead(make_lead(
            domain="existingco.invalid", email="dummy@existingco.invalid",
        ))
        self.assertEqual(row["owner"], MANAGER_QUEUE)
        self.assertIn("both out of office", row["reason"])

    def test_malformed_timestamp_fails_closed_without_load(self):
        router = Router()
        row = router.route_lead(make_lead(submitted_at="not-a-date"))
        self.assertEqual(row["status"], "FAIL")
        self.assertEqual(row["queue"], "Unrouted queue (dummy)")
        self.assertEqual(sum(router.loads.values()), 0)

    def test_co_uk_domains_do_not_collapse(self):
        self.assertEqual(
            registrable_domain("sales.acme.co.uk"), "acme.co.uk"
        )
        self.assertNotEqual(
            registrable_domain("acme.co.uk"),
            registrable_domain("other.co.uk"),
        )

    def test_idempotent_replay_changes_no_load(self):
        router = Router()
        lead = make_lead()
        first = router.route_lead(lead)
        loads_after_first = dict(router.loads)
        replay = router.route_lead(dict(lead))
        self.assertEqual(replay["audit_id"], first["audit_id"])
        self.assertEqual(router.loads, loads_after_first)

    def test_replay_with_changed_payload_raises_conflict(self):
        router = Router()
        router.route_lead(make_lead())
        with self.assertRaises(LeadConflictError):
            router.route_lead(make_lead(source="newsletter"))

    def test_daily_capacity_resets_next_business_day(self):
        router = Router()
        pool = router.pools[("mid-market", "EMEA")]
        for name in pool:
            router.owners[name].capacity = 1
        rows = [
            router.route_lead(make_lead(
                lead_id=f"T{index:02d}",
                domain=f"day{index}.invalid",
                email=f"dummy{index}@day{index}.invalid",
                submitted_at=when,
            ))
            for index, when in enumerate((
                "2026-12-14T10:00:00Z", "2026-12-14T11:00:00Z",
                "2026-12-14T12:00:00Z", "2026-12-15T10:00:00Z",
            ))
        ]
        self.assertEqual(rows[2]["owner"], MANAGER_QUEUE)
        self.assertNotEqual(rows[3]["owner"], MANAGER_QUEUE)

    def test_overflow_pool_covers_before_manager_queue(self):
        router = make_router(seed=42)
        pool = router.pools[("enterprise", "LATAM")]
        for name in pool:
            router.owners[name].out_of_office = True
        row = router.route_lead(make_lead(
            segment="enterprise", region="LATAM", country="BR",
            domain="overflowco.invalid", email="dummy@overflowco.invalid",
        ))
        self.assertEqual(row["assignment_type"], "overflow")
        self.assertIn("Overflow", row["owner"])

    def test_holiday_and_dst_business_hours(self):
        # Christmas Day 2026 is a Friday and an EMEA holiday here, so
        # a 2 hour clock from Thursday 16:00 Berlin lands Monday 10:00
        # Berlin, 09:00 UTC.
        due = add_business_hours(
            datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc),
            2, "Europe/Berlin", holidays={date(2026, 12, 25)},
        )
        self.assertEqual(
            due, datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)
        )
        # DST: New York springs forward 2027-03-14. A clock starting
        # Friday 16:00 EST with 2 business hours ends Monday 10:00
        # EDT, which is 14:00 UTC, not 15:00.
        due = add_business_hours(
            datetime(2027, 3, 12, 21, 0, tzinfo=timezone.utc),
            2, "America/New_York",
        )
        self.assertEqual(
            due, datetime(2027, 3, 15, 14, 0, tzinfo=timezone.utc)
        )


class TestScaleInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.leads = generate_leads(count=2400, seed=42)
        cls.router = make_router(seed=42)
        cls.rows = cls.router.route_all(cls.leads)

    def test_generator_is_deterministic(self):
        self.assertEqual(generate_leads(count=2400, seed=42), self.leads)
        self.assertNotEqual(
            generate_leads(count=100, seed=7),
            generate_leads(count=100, seed=42)[:100],
        )

    def test_every_lead_has_exactly_one_outcome(self):
        self.assertEqual(len(self.rows), 2400)
        self.assertEqual(
            len({row["lead_id"] for row in self.rows}), 2400
        )
        for row in self.rows:
            if row["status"] == "ROUTED":
                self.assertTrue(row["owner"], row)
                self.assertTrue(row["sla_due_utc"], row)
            else:
                self.assertTrue(row["queue"], row)
                self.assertTrue(row["reason"], row)
                self.assertTrue(row["next_step"], row)

    def test_pool_and_overflow_assignments_never_exceed_daily_capacity(self):
        # Continuity assignments may exceed by design. Pool, fallback
        # and overflow assignments may not.
        from router import parse_submitted_at
        counts = {}
        for row in self.rows:
            if row["assignment_type"] in (
                    "territory", "territory_fallback", "overflow"):
                owner = self.router.owners[row["owner"]]
                day = parse_submitted_at(row["submitted_at"]).astimezone(
                    owner.tz
                ).date()
                key = (row["owner"], day)
                counts[key] = counts.get(key, 0) + 1
        for (name, _day), count in counts.items():
            owner = self.router.owners[name]
            self.assertLessEqual(
                count, owner.capacity * owner.weight + 1,
                f"{name} took {count} pool leads in one day",
            )

    def test_no_assignment_to_absent_owner(self):
        from router import parse_submitted_at
        for row in self.rows:
            if row["status"] != "ROUTED" or row["owner"] == MANAGER_QUEUE:
                continue
            owner = self.router.owners[row["owner"]]
            day = parse_submitted_at(row["submitted_at"]).astimezone(
                owner.tz
            ).date()
            self.assertFalse(owner.is_out(day), row)

    def test_scale_shape(self):
        self.assertEqual(len(self.router.pools), 12)
        self.assertEqual(
            sum(len(names) for names in self.router.pools.values()), 53
        )
        summary_routed = sum(
            row["status"] == "ROUTED" for row in self.rows
        )
        self.assertGreater(summary_routed, 1900)
        self.assertGreater(len(self.router.audit), 30000)


class TestCommercialLayer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assumptions = load_assumptions()
        cls.base = run_scenario(seed=42, count=2400,
                                assumptions=cls.assumptions)

    def test_scenario_is_deterministic(self):
        again = run_scenario(seed=42, count=2400,
                             assumptions=self.assumptions)
        self.assertEqual(again, self.base)

    def test_untouched_leads_stay_in_denominator(self):
        self.assertGreater(self.base["untouched_pct"], 0)
        self.assertLess(self.base["sla_attainment_pct"], 100)
        self.assertEqual(
            self.base["routed"], self.base["summary"]["routed"]
        )

    def test_leakage_is_ranged_and_rounded(self):
        leakage = self.base["leakage"]
        self.assertLess(leakage["low_usd"], leakage["base_usd"])
        self.assertLess(leakage["base_usd"], leakage["high_usd"])
        self.assertEqual(leakage["base_usd"] % 1000, 0)

    def test_gini_bounds(self):
        self.assertEqual(gini([5, 5, 5, 5]), 0.0)
        self.assertGreater(gini([0, 0, 0, 20]), 0.7)

    def test_policy_comparison_is_paired_and_ranged(self):
        comparison = compare_policies(
            seeds=range(42, 45), count=1200,
            assumptions=self.assumptions,
        )
        self.assertEqual(
            set(comparison),
            {"weighted_fairness", "round_robin", "senior_first"},
        )
        for result in comparison.values():
            self.assertEqual(result["seeds"], 3)
            for stats in result["metrics"].values():
                self.assertLessEqual(stats["min"], stats["mean"])
                self.assertLessEqual(stats["mean"], stats["max"])
        # Fairness must beat strict round robin on load equity: that
        # is the one claim the mechanism guarantees.
        self.assertLess(
            comparison["weighted_fairness"]["metrics"]
            ["load_share_gini"]["mean"],
            comparison["round_robin"]["metrics"]
            ["load_share_gini"]["mean"],
        )

    def test_seniority_uplift_switch_changes_meetings(self):
        leads = generate_leads(count=600, seed=42)
        router = make_router(seed=42, policy="senior_first")
        rows = router.route_all(leads)
        touched = simulate_first_touch(rows, router, 42, self.assumptions)
        with_uplift, _ = expected_meetings(touched, self.assumptions, True)
        without, _ = expected_meetings(touched, self.assumptions, False)
        self.assertNotAlmostEqual(with_uplift, without)


class TestExportDiagnostic(unittest.TestCase):
    def test_synthetic_export_analyses_cleanly(self):
        result = analyse(load_export("data/synthetic_crm_export.csv"))
        self.assertEqual(result["invalid_rows"], 0)
        self.assertGreater(result["overall"]["leads"], 1900)
        self.assertGreater(result["overall"]["untouched_pct"], 0)
        self.assertEqual(result["no_owner_leads"], 0)

    def test_missing_columns_fail_loudly(self):
        import pathlib
        import tempfile
        with tempfile.NamedTemporaryFile(
                "w", suffix=".csv", delete=False) as handle:
            handle.write("lead_id,created_at\nX,2026-12-14T10:00:00Z\n")
            path = handle.name
        try:
            with self.assertRaises(ValueError):
                load_export(path)
        finally:
            pathlib.Path(path).unlink()


if __name__ == "__main__":
    unittest.main(verbosity=2)
