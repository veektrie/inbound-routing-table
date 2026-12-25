"""Tests for the synthetic inbound routing table, version 3.

Curated 36-lead fixture. Scale and commercial invariants live in
test_scale_commercial.py. Synthetic data only.
"""

import csv
import pathlib
import unittest
from datetime import datetime, timezone

from router import (
    EVALUATION_AT,
    MANAGER_QUEUE,
    POOLS,
    Router,
    add_business_hours,
    build_audit_trail,
    business_hours_between,
    effective_sla_hours,
    evaluate_escalations,
    load_leads,
    parse_submitted_at,
    priority_score,
    registrable_domain,
    segment_from_employee_count,
    summarise,
)

BASE_DIR = pathlib.Path(__file__).parent


def make_lead(**overrides):
    """A synthetic dummy lead, mid-market EMEA demo on a Monday morning."""
    lead = {
        "lead_id": "T01",
        "name": "Dummy Test",
        "company": "TestCo Demo",
        "domain": "testco.invalid",
        "email": "dummy@testco.invalid",
        "segment": "mid-market",
        "region": "EMEA",
        "country": "DE",
        "employee_count": "300",
        "source": "demo request",
        "submitted_at": "2026-12-14T10:00:00Z",
    }
    lead.update(overrides)
    return lead


def route_one(router=None, **overrides):
    router = router or Router()
    return router, router.route_lead(make_lead(**overrides))


class TestDummyData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.leads = load_leads()
        cls.router = Router()
        cls.rows = cls.router.route_all(cls.leads)
        cls.by_id = {row["lead_id"]: row for row in cls.rows}

    def test_loads_36_dummy_leads_with_expected_columns(self):
        self.assertEqual(len(self.leads), 36)
        with open(BASE_DIR / "dummy_leads.csv", newline="") as handle:
            header = next(csv.reader(handle))
        self.assertEqual(header, [
            "lead_id", "name", "company", "domain", "email", "segment",
            "region", "country", "employee_count", "source", "submitted_at",
        ])

    def test_names_dummy_and_domains_invalid_except_personal_and_disposable(self):
        for lead in self.leads:
            self.assertIn("Dummy", lead["name"])
            if lead["domain"] not in ("gmail.com", "mailinator.com"):
                self.assertTrue(
                    lead["domain"].endswith(".invalid"), lead["lead_id"]
                )

    def test_all_nine_segment_region_pools_are_covered(self):
        covered = {
            (row["segment"], row["region"])
            for row in self.rows
            if row["assignment_type"] in ("territory", "territory_fallback")
        }
        self.assertEqual(covered, set(POOLS.keys()))
        self.assertEqual(len(POOLS), 9)
        for pool in POOLS.values():
            self.assertEqual(len(pool), 2)

    def test_all_six_intent_sources_are_present(self):
        self.assertEqual(
            {lead["source"] for lead in self.leads},
            {"demo request", "pricing page", "partner referral", "webinar",
             "content download", "newsletter"},
        )

    def test_weekend_and_evening_submissions_are_present(self):
        submitted = [parse_submitted_at(lead["submitted_at"])
                     for lead in self.leads]
        self.assertTrue(any(moment.weekday() >= 5 for moment in submitted))
        # L14 lands at 20:30 on the EMEA owner clock (UTC+1).
        l14 = parse_submitted_at(self.by_id["L14"]["submitted_at"])
        self.assertEqual(l14.hour + 1, 20)

    def test_counts(self):
        summary = summarise(self.rows)
        self.assertEqual(summary["leads"], 36)
        self.assertEqual(summary["routed"], 29)
        self.assertEqual(summary["failed"], 7)
        self.assertEqual(summary["existing_account"], 3)
        self.assertEqual(summary["account_cohesion"], 1)
        self.assertEqual(summary["fallback"], 3)
        self.assertEqual(summary["manager_escalations"], 0)
        self.assertEqual(summary["suppression_fails"], 3)
        self.assertEqual(summary["review_fails"], 1)
        self.assertEqual(summary["duplicate_merges"], 1)
        self.assertEqual(summary["unrouted_fails"], 2)


class TestSuppressionAndDuplicates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = Router()
        cls.by_id = {
            row["lead_id"]: row
            for row in cls.router.route_all(load_leads())
        }

    def test_personal_high_intent_goes_to_manual_review(self):
        # L24 is a demo request from Gmail. Version 2 suppressed it;
        # version 3 sends hot personal leads to manual review instead
        # of throwing away the highest intent in the queue.
        row = self.by_id["L24"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Personal email with high intent", row["reason"])
        self.assertEqual(row["queue"], "Manual review queue (dummy)")

    def test_personal_low_intent_is_suppressed(self):
        _, row = route_one(email="dummy@gmail.com", domain="gmail.com",
                           source="newsletter")
        self.assertEqual(row["status"], "FAIL")
        self.assertEqual(row["queue"], "Suppression queue (dummy)")

    def test_disposable_domain_fails_closed(self):
        row = self.by_id["L25"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Disposable email domain", row["reason"])

    def test_competitor_domain_fails_closed(self):
        row = self.by_id["L26"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Competitor email domain", row["reason"])

    def test_invalid_email_fails_closed(self):
        row = self.by_id["L27"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Invalid email format", row["reason"])

    def test_suppression_runs_before_existing_account_match(self):
        # Domain column claims an existing account, but the email itself
        # is personal, so the personal rule wins and nothing is matched
        # through the domain column.
        _, row = route_one(
            domain="existingco.invalid", email="dummy@gmail.com",
        )
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Personal email with high intent", row["reason"])

    def test_exact_duplicate_email_merges_and_fails(self):
        row = self.by_id["L23"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Duplicate email already seen on L01", row["reason"])
        self.assertEqual(row["queue"], "Merge queue (dummy)")
        self.assertIn("do not create a second task", row["next_step"])

    def test_duplicate_check_is_case_insensitive(self):
        router = Router()
        router.route_lead(make_lead())
        row = router.route_lead(make_lead(
            lead_id="T02", email="DUMMY@testco.invalid",
        ))
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Duplicate email", row["reason"])


class TestEnrichment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = Router()
        cls.by_id = {
            row["lead_id"]: row
            for row in cls.router.route_all(load_leads())
        }

    def test_employee_count_bands(self):
        self.assertEqual(segment_from_employee_count(1), "smb")
        self.assertEqual(segment_from_employee_count(49), "smb")
        self.assertEqual(segment_from_employee_count(50), "mid-market")
        self.assertEqual(segment_from_employee_count(999), "mid-market")
        self.assertEqual(segment_from_employee_count(1000), "enterprise")
        self.assertIsNone(segment_from_employee_count(None))

    def test_missing_segment_filled_by_employee_count_in_data(self):
        self.assertEqual(self.by_id["L28"]["segment"], "smb")
        self.assertEqual(self.by_id["L29"]["segment"], "mid-market")
        self.assertEqual(self.by_id["L30"]["segment"], "enterprise")
        for lead_id in ("L28", "L29", "L30"):
            self.assertEqual(
                self.by_id[lead_id]["segment_origin"],
                "enriched_employee_count",
            )
            self.assertEqual(self.by_id[lead_id]["status"], "ROUTED")

    def test_missing_region_filled_by_country_map_in_data(self):
        self.assertEqual(self.by_id["L31"]["region"], "EMEA")
        self.assertEqual(self.by_id["L32"]["region"], "AMER")
        self.assertEqual(self.by_id["L33"]["region"], "APAC")
        for lead_id in ("L31", "L32", "L33"):
            self.assertEqual(
                self.by_id[lead_id]["region_origin"], "enriched_country"
            )
            self.assertEqual(self.by_id[lead_id]["status"], "ROUTED")

    def test_missing_both_unfillable_fails_closed(self):
        row = self.by_id["L34"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Missing segment and region after enrichment",
                      row["reason"])
        self.assertEqual(row["queue"], "Unrouted queue (dummy)")

    def test_unknown_country_cannot_fill_region(self):
        _, row = route_one(region="", country="XX")
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("Missing region", row["reason"])

    def test_unknown_territory_fails_closed_not_crash(self):
        row = self.by_id["L35"]
        self.assertEqual(row["status"], "FAIL")
        self.assertIn("No territory rule for mid-market plus LATAM",
                      row["reason"])


class TestExistingAccountAndCohesion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = Router()
        cls.by_id = {
            row["lead_id"]: row
            for row in cls.router.route_all(load_leads())
        }

    def test_registrable_domain_strips_subdomains(self):
        self.assertEqual(
            registrable_domain("eu.existingco.invalid"), "existingco.invalid"
        )
        self.assertEqual(
            registrable_domain("deep.eu.existingco.invalid"),
            "existingco.invalid",
        )
        self.assertEqual(registrable_domain("gmail.com"), "gmail.com")

    def test_existing_account_beats_territory(self):
        row = self.by_id["L19"]
        self.assertEqual(row["owner"], "Account Owner E (dummy)")
        self.assertEqual(row["assignment_type"], "existing_account")

    def test_existing_account_subdomain_match(self):
        row = self.by_id["L20"]
        self.assertEqual(row["owner"], "Account Owner E (dummy)")
        self.assertEqual(row["assignment_type"], "existing_account")
        self.assertEqual(row["priority_score"], 95)

    def test_second_existing_account_has_its_own_owner(self):
        row = self.by_id["L21"]
        self.assertEqual(row["owner"], "Account Owner F (dummy)")
        self.assertEqual(row["backup"], "Account Owner E (dummy)")

    def test_account_cohesion_second_contact_keeps_first_owner(self):
        first = self.by_id["L07"]
        second = self.by_id["L22"]
        self.assertEqual(second["assignment_type"], "account_cohesion")
        self.assertEqual(second["owner"], first["owner"])
        self.assertIn("keeps the first owner from L07", second["reason"])

    def test_cohesion_applies_to_subdomain_of_routed_domain(self):
        router = Router()
        first = router.route_lead(make_lead())
        second = router.route_lead(make_lead(
            lead_id="T02", domain="eu.testco.invalid",
            email="other@eu.testco.invalid",
        ))
        self.assertEqual(second["assignment_type"], "account_cohesion")
        self.assertEqual(second["owner"], first["owner"])


class TestPoolsFallbackCapacity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = Router()
        cls.rows = cls.router.route_all(load_leads())
        cls.by_id = {row["lead_id"]: row for row in cls.rows}

    def test_out_of_office_owner_falls_back_to_pool_partner(self):
        for lead_id in ("L01", "L02", "L36"):
            row = self.by_id[lead_id]
            self.assertEqual(row["owner"], "EMEA Enterprise Owner 2 (dummy)")
            self.assertEqual(row["assignment_type"], "territory_fallback")
            self.assertEqual(row["fallback_used"], "yes")
            self.assertIn("out of office", row["reason"])
        self.assertEqual(
            self.router.loads["EMEA Enterprise Owner 1 (dummy)"], 0
        )
        self.assertEqual(
            self.router.loads["EMEA Enterprise Owner 2 (dummy)"], 3
        )

    def test_round_robin_fairness_is_even_on_synthetic_pool(self):
        router = Router()
        for index in range(6):
            router.route_lead(make_lead(
                lead_id=f"T{index:02d}",
                domain=f"fair{index}.invalid",
                email=f"dummy{index}@fair{index}.invalid",
            ))
        pool = POOLS[("mid-market", "EMEA")]
        loads = [router.loads[name] for name in pool]
        self.assertEqual(loads, [3, 3])

    def test_main_run_fairness_spread_at_most_one_outside_fallback_pool(self):
        fairness = self.router.fairness_report()
        for pool_key, spread in fairness["pool_spread"].items():
            if pool_key == "enterprise|EMEA":
                self.assertEqual(spread, 3)
            elif pool_key == "mid-market|EMEA":
                # Account cohesion keeps L22 with the first owner, so
                # this pool carries a deliberate spread of 2.
                self.assertEqual(spread, 2)
            else:
                self.assertLessEqual(spread, 1, pool_key)

    def test_capacity_full_owner_falls_back_to_partner(self):
        router = Router()
        pool = POOLS[("mid-market", "EMEA")]
        router.owners[pool[0]].capacity = 0
        row = router.route_lead(make_lead())
        self.assertEqual(row["owner"], pool[1])
        self.assertEqual(row["assignment_type"], "territory_fallback")
        self.assertIn("at daily capacity", row["reason"])

    def test_whole_pool_at_capacity_escalates_to_manager_queue(self):
        router = Router()
        pool = POOLS[("mid-market", "EMEA")]
        for name in pool:
            router.owners[name].capacity = 1
        rows = [
            router.route_lead(make_lead(
                lead_id=f"T{index:02d}",
                domain=f"cap{index}.invalid",
                email=f"dummy{index}@cap{index}.invalid",
            ))
            for index in range(3)
        ]
        self.assertEqual(rows[2]["owner"], MANAGER_QUEUE)
        self.assertEqual(rows[2]["assignment_type"], "manager_escalation")
        self.assertEqual(rows[2]["status"], "ROUTED")
        self.assertIn("Whole mid-market plus EMEA pool unavailable",
                      rows[2]["reason"])

    def test_whole_pool_out_of_office_escalates_to_manager_queue(self):
        router = Router()
        for name in POOLS[("mid-market", "EMEA")]:
            router.owners[name].out_of_office = True
        row = router.route_lead(make_lead())
        self.assertEqual(row["owner"], MANAGER_QUEUE)
        self.assertEqual(row["assignment_type"], "manager_escalation")

    def test_every_owner_has_a_named_backup(self):
        for name, record in self.router.owners.items():
            self.assertTrue(record.backup, name)
            self.assertIn(record.backup, self.router.owners)
        for row in self.rows:
            if row["status"] == "ROUTED":
                self.assertEqual(
                    row["backup"], self.router.owners[row["owner"]].backup
                )


class TestOwnerClockSla(unittest.TestCase):
    def test_intent_hours_capped_by_segment(self):
        self.assertEqual(effective_sla_hours("demo request", "smb"), 2)
        self.assertEqual(effective_sla_hours("pricing page", "mid-market"), 4)
        self.assertEqual(effective_sla_hours("partner referral", "smb"), 4)
        self.assertEqual(effective_sla_hours("webinar", "mid-market"), 8)
        self.assertEqual(effective_sla_hours("webinar", "smb"), 24)
        self.assertEqual(effective_sla_hours("content download", "smb"), 48)
        self.assertEqual(effective_sla_hours("newsletter", "enterprise"), 72)
        self.assertEqual(effective_sla_hours("newsletter", "smb"), 72)

    def test_existing_account_cap_is_four_business_hours(self):
        self.assertEqual(
            effective_sla_hours("webinar", "smb", existing_account=True), 4
        )
        self.assertEqual(
            effective_sla_hours("demo request", "enterprise",
                                existing_account=True),
            2,
        )

    def test_existing_account_row_uses_the_cap(self):
        router = Router()
        by_id = {row["lead_id"]: row for row in router.route_all(load_leads())}
        self.assertEqual(by_id["L19"]["sla_hours"], 4)
        self.assertEqual(by_id["L19"]["sla_due_utc"], "2026-12-16 14:00 UTC")

    def test_business_hours_roll_over_the_weekend(self):
        # Saturday 10:00 UTC, owner at UTC+1, 2 business hours. The clock
        # starts Monday 09:00 local, which is 08:00 UTC, due 10:00 UTC.
        due = add_business_hours(
            parse_submitted_at("2026-12-19T10:00:00Z"), 2, tz=1
        )
        self.assertEqual(
            due, datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
        )

    def test_business_hours_roll_from_evening_to_next_morning(self):
        # Friday 16:30 local at UTC+0 plus 2 hours: 30 minutes Friday,
        # then 90 minutes from Monday 09:00, due Monday 10:30.
        due = add_business_hours(
            parse_submitted_at("2026-12-18T16:30:00Z"), 2, tz=0
        )
        self.assertEqual(
            due, datetime(2026, 12, 21, 10, 30, tzinfo=timezone.utc)
        )

    def test_business_hours_before_opening_start_at_nine(self):
        due = add_business_hours(
            parse_submitted_at("2026-12-14T06:00:00Z"), 1, tz=0
        )
        self.assertEqual(
            due, datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
        )

    def test_business_hours_between_counts_only_business_time(self):
        # Friday 16:00 to Monday 10:00 at UTC+0 is 1 hour plus 1 hour.
        hours = business_hours_between(
            parse_submitted_at("2026-12-18T16:00:00Z"),
            parse_submitted_at("2026-12-21T10:00:00Z"),
            tz=0,
        )
        self.assertEqual(hours, 2.0)

    def test_business_hours_between_is_zero_outside_business_time(self):
        hours = business_hours_between(
            parse_submitted_at("2026-12-19T10:00:00Z"),
            parse_submitted_at("2026-12-20T10:00:00Z"),
            tz=0,
        )
        self.assertEqual(hours, 0.0)
        self.assertEqual(
            business_hours_between(
                parse_submitted_at("2026-12-21T10:00:00Z"),
                parse_submitted_at("2026-12-21T09:00:00Z"),
                tz=0,
            ),
            0.0,
        )

    def test_weekend_lead_due_time_in_data(self):
        router = Router()
        by_id = {row["lead_id"]: row for row in router.route_all(load_leads())}
        self.assertEqual(by_id["L36"]["sla_due_utc"], "2026-12-21 10:00 UTC")


class TestPriorityAndEscalation(unittest.TestCase):
    def test_priority_score_combines_intent_segment_and_boosts(self):
        self.assertEqual(priority_score("demo request", "enterprise"), 80)
        self.assertEqual(
            priority_score("demo request", "enterprise",
                           existing_account=True),
            95,
        )
        self.assertEqual(
            priority_score("partner referral", "mid-market", cohesion=True),
            70,
        )
        self.assertEqual(priority_score("newsletter", "smb"), 15)
        self.assertGreater(
            priority_score("demo request", "enterprise"),
            priority_score("newsletter", "smb"),
        )

    def _routed_row(self):
        router = Router()
        row = router.route_lead(make_lead())
        return router, row

    def test_escalation_on_track_under_75_percent(self):
        router, row = self._routed_row()
        # Submitted Monday 10:00 UTC, owner UTC+1, 2 hour SLA due 12:00
        # UTC. At 10:30 UTC a quarter of the clock has elapsed.
        items = evaluate_escalations(
            [row], router, parse_submitted_at("2026-12-14T10:30:00Z")
        )
        self.assertEqual(items[0]["state"], "ON_TRACK")
        self.assertEqual(items[0]["pct_elapsed"], 25.0)
        self.assertFalse(items[0]["manager_escalated"])

    def test_escalation_at_risk_at_75_percent(self):
        router, row = self._routed_row()
        items = evaluate_escalations(
            [row], router, parse_submitted_at("2026-12-14T11:30:00Z")
        )
        self.assertEqual(items[0]["state"], "AT_RISK")
        self.assertEqual(items[0]["pct_elapsed"], 75.0)
        self.assertIn("Notify owner", items[0]["action"])

    def test_escalation_breached_escalates_and_reassigns_to_backup(self):
        router, row = self._routed_row()
        items = evaluate_escalations(
            [row], router, parse_submitted_at("2026-12-14T12:00:00Z")
        )
        item = items[0]
        self.assertEqual(item["state"], "BREACHED")
        self.assertTrue(item["manager_escalated"])
        self.assertEqual(item["reassigned_to"], row["backup"])
        self.assertIn("Escalate to manager queue", item["action"])

    def test_breached_with_backup_out_of_office_stays_with_manager(self):
        router = Router()
        by_id = {row["lead_id"]: row for row in router.route_all(load_leads())}
        items = evaluate_escalations(
            [by_id["L01"]], router,
            parse_submitted_at("2026-12-21T09:30:00Z"),
        )
        self.assertEqual(items[0]["state"], "BREACHED")
        self.assertEqual(items[0]["reassigned_to"], MANAGER_QUEUE)

    def test_escalation_snapshot_counts_in_main_run(self):
        router = Router()
        rows = router.route_all(load_leads())
        items = evaluate_escalations(rows, router, EVALUATION_AT)
        self.assertEqual(len(items), 29)
        counts = {}
        for item in items:
            counts[item["state"]] = counts.get(item["state"], 0) + 1
        self.assertEqual(
            counts, {"ON_TRACK": 6, "AT_RISK": 3, "BREACHED": 20}
        )


class TestAuditTrail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router = Router()
        cls.rows = cls.router.route_all(load_leads())
        cls.trail = build_audit_trail(cls.rows, cls.router)

    def test_every_lead_has_audit_entries_and_a_decision(self):
        lead_ids = {entry["lead_id"] for entry in self.trail["audit_entries"]}
        self.assertEqual(lead_ids, {row["lead_id"] for row in self.rows})
        decisions = [
            entry for entry in self.trail["audit_entries"]
            if entry["rule"] == "decision"
        ]
        self.assertEqual(len(decisions), 36)

    def test_rule_evaluations_are_logged_in_precedence_order(self):
        l01_rules = [
            entry["rule"] for entry in self.trail["audit_entries"]
            if entry["lead_id"] == "L01"
        ]
        self.assertEqual(l01_rules[0], "validation")
        self.assertEqual(l01_rules[1], "suppression_invalid_email")
        self.assertIn("duplicate_email", l01_rules)
        self.assertIn("existing_account", l01_rules)
        self.assertIn("owner_selection", l01_rules)
        self.assertIn("sla_clock", l01_rules)
        self.assertEqual(l01_rules[-1], "decision")

    def test_audit_id_is_deterministic_across_runs(self):
        first = {row["lead_id"]: row["audit_id"] for row in self.rows}
        second_router = Router()
        second = {
            row["lead_id"]: row["audit_id"]
            for row in second_router.route_all(load_leads())
        }
        self.assertEqual(first, second)
        for audit_id in first.values():
            self.assertTrue(audit_id.startswith("AUD-"))
            self.assertEqual(len(audit_id), 16)

    def test_audit_entries_carry_the_row_audit_id(self):
        by_id = {row["lead_id"]: row for row in self.rows}
        for entry in self.trail["audit_entries"]:
            self.assertEqual(
                entry["audit_id"], by_id[entry["lead_id"]]["audit_id"]
            )

    def test_audit_trail_structure(self):
        self.assertIn("synthetic", self.trail["synthetic_notice"])
        self.assertEqual(self.trail["summary"]["leads"], 36)
        self.assertEqual(
            set(self.trail["fairness_report"]["pools"].keys()),
            {f"{segment}|{region}" for segment, region in POOLS.keys()},
        )
        snapshot = self.trail["escalation_snapshot"]
        self.assertEqual(sum(snapshot["counts"].values()), 29)
        self.assertEqual(len(snapshot["items"]), 29)
        self.assertTrue(self.trail["audit_entries"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
