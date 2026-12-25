"""Commercial layer for the synthetic inbound routing artefact.

Simulated first touch, SLA attainment, speed to lead, expected
meetings and modelled pipeline leakage, plus a paired comparison of
assignment policies. Every input assumption lives in assumptions.json
and is labelled an assumption. Nothing here is measured client data:
the outputs show what the routing decisions would be worth IF the
assumptions held, and the sensitivity tables show where the decision
flips when they do not.

Paired comparison: each lead draws the same underlying response
randomness under every policy (seeded per lead), so policy deltas
come from assignment, not from luck of the draw. Results are reported
across multiple seeds as mean and range, never as a single run.
"""

import json
import math
import pathlib
import random
import statistics
from datetime import timedelta

from router import (
    MANAGER_QUEUE,
    add_business_hours,
    parse_submitted_at,
    parse_utc_text,
    summarise,
)
from synthetic import generate_leads, make_router

BASE_DIR = pathlib.Path(__file__).parent


def load_assumptions(path=None):
    path = pathlib.Path(path) if path else BASE_DIR / "assumptions.json"
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _median_response_hours(priority, assumptions):
    table = assumptions["response_simulation"][
        "median_business_hours_by_priority"
    ]
    if priority >= 70:
        return table["high_70_plus"]
    if priority >= 40:
        return table["medium_40_to_69"]
    return table["low_under_40"]


def simulate_first_touch(rows, router, seed, assumptions):
    """Attach a simulated first touch to every routed row.

    Response time in business hours is lognormal around a priority
    median, slowed by the owner's load that day, sped or slowed by
    seniority, and penalised in the manager queue. A stated share is
    never touched inside the window. The per-lead draw is seeded by
    seed plus lead_id, identical across policies.
    """
    sim = assumptions["response_simulation"]
    touched = []
    for row in rows:
        if row["status"] != "ROUTED":
            continue
        rng = random.Random(f"touch:{seed}:{row['lead_id']}")
        owner = router.owners[row["owner"]]
        submitted = parse_submitted_at(row["submitted_at"])
        untouched = rng.random() < sim["untouched_share"]
        median = _median_response_hours(row["priority_score"], assumptions)
        draw = math.exp(rng.gauss(math.log(median), sim["log_spread_sigma"]))
        daily = router.daily_loads.get(
            (row["owner"], submitted.astimezone(owner.tz).date().isoformat()),
            0,
        )
        load_ratio = daily / max(owner.capacity * owner.weight, 0.0001)
        factor = 1 + sim["load_penalty_per_full_capacity_day"] * load_ratio
        factor *= sim["seniority_speed_factor"][str(owner.seniority)]
        if row["owner"] == MANAGER_QUEUE:
            factor *= sim["manager_queue_factor"]
        elif row["assignment_type"] == "overflow":
            factor *= sim["overflow_factor"]
        response_business = draw * factor
        holidays = router.holidays.get(owner.region, frozenset())
        first_touch = add_business_hours(
            submitted, response_business, owner.timezone_name, holidays
        )
        wall_hours = (first_touch - submitted).total_seconds() / 3600
        due = parse_utc_text(row["sla_due_utc"])
        touched.append({
            "lead_id": row["lead_id"],
            "owner": row["owner"],
            "segment": row["segment"],
            "region": row["region"],
            "source": row["source"],
            "priority_score": row["priority_score"],
            "assignment_type": row["assignment_type"],
            "seniority": owner.seniority,
            "untouched": untouched,
            "response_business_hours": round(response_business, 3),
            "response_wall_hours": round(wall_hours, 3),
            "sla_hours": row["sla_hours"],
            "sla_met": (not untouched) and first_touch <= due,
        })
    return touched


def expected_meetings(touched, assumptions, seniority_uplift=True):
    """Expected meetings under the stated decay model.

    Base meeting rate by source, decaying per wall-clock hour to
    first touch, with a seniority uplift that can be switched off to
    find the break-even. Untouched leads decay to the stated horizon.
    """
    model = assumptions["meeting_model"]
    decay = model["decay_per_wall_clock_hour"]
    untouched_hours = assumptions["response_simulation"][
        "untouched_decay_hours"
    ]
    total = 0.0
    instant = 0.0
    for item in touched:
        base = model["base_meeting_rate_by_source"].get(item["source"], 0.05)
        uplift = model["seniority_meeting_uplift"][str(item["seniority"])] \
            if seniority_uplift else 1.0
        hours = untouched_hours if item["untouched"] \
            else item["response_wall_hours"]
        total += base * uplift * math.exp(-decay * hours)
        instant += base * uplift
    return total, instant


def modelled_leakage(touched, assumptions, seniority_uplift=True):
    """Pipeline value of delay versus instant first touch, by segment.

    Modelled, not measured. Reported low, base and high from the
    multipliers in assumptions.json, rounded hard because a precise
    figure would pretend to a measurement nobody made.
    """
    model = assumptions["meeting_model"]
    pipeline = assumptions["pipeline_model"]
    decay = model["decay_per_wall_clock_hour"]
    untouched_hours = assumptions["response_simulation"][
        "untouched_decay_hours"
    ]
    lost_meetings_by_segment = {}
    for item in touched:
        base = model["base_meeting_rate_by_source"].get(item["source"], 0.05)
        uplift = model["seniority_meeting_uplift"][str(item["seniority"])] \
            if seniority_uplift else 1.0
        hours = untouched_hours if item["untouched"] \
            else item["response_wall_hours"]
        lost = base * uplift * (1 - math.exp(-decay * hours))
        segment = item["segment"] if item["segment"] in \
            pipeline["pipeline_per_meeting_usd"] else "smb"
        lost_meetings_by_segment[segment] = \
            lost_meetings_by_segment.get(segment, 0.0) + lost
    base_value = sum(
        lost * pipeline["pipeline_per_meeting_usd"][segment]
        for segment, lost in lost_meetings_by_segment.items()
    )
    return {
        "lost_meetings_by_segment": {
            k: round(v, 1) for k, v in sorted(lost_meetings_by_segment.items())
        },
        "low_usd": _round_money(base_value * pipeline["low_multiplier"]),
        "base_usd": _round_money(base_value),
        "high_usd": _round_money(base_value * pipeline["high_multiplier"]),
    }


def _round_money(value):
    if value >= 100000:
        return int(round(value / 10000.0) * 10000)
    return int(round(value / 1000.0) * 1000)


def _percentile(values, pct):
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, math.ceil(pct / 100 * len(ordered)) - 1)
    return ordered[max(index, 0)]


def gini(values):
    """Gini coefficient of a load distribution. 0 is perfectly even."""
    values = sorted(v for v in values if v >= 0)
    if not values or sum(values) == 0:
        return 0.0
    n = len(values)
    cumulative = sum((index + 1) * value for index, value in enumerate(values))
    return (2 * cumulative) / (n * sum(values)) - (n + 1) / n


def run_scenario(seed=42, count=2400, policy="weighted_fairness",
                 assumptions=None, **org_kwargs):
    """One full synthetic run: route, simulate touch, score it."""
    assumptions = assumptions or load_assumptions()
    leads = generate_leads(count=count, seed=seed)
    router = make_router(seed=seed, policy=policy, **org_kwargs)
    rows = router.route_all(leads)
    touched = simulate_first_touch(rows, router, seed, assumptions)
    summary = summarise(rows)

    routed = len(touched)
    met = sum(item["sla_met"] for item in touched)
    high_intent = [i for i in touched
                   if i["source"] in ("demo request", "pricing page",
                                      "partner referral")]
    business = [i["response_business_hours"] for i in touched
                if not i["untouched"]]
    wall = [i["response_wall_hours"] for i in touched if not i["untouched"]]
    meetings, instant = expected_meetings(touched, assumptions)
    meetings_no_uplift, _ = expected_meetings(
        touched, assumptions, seniority_uplift=False
    )
    # Fairness on load share, not raw load: ramp weights are
    # intentional inequality, and raw Gini would punish them.
    # Pool-normalised load share: each pool owner against their pool
    # mean, weighted by ramp. Comparing raw shares across segments
    # would punish enterprise owners for a smaller daily capacity.
    shares = []
    for names in router.pools.values():
        weighted = [
            router.loads.get(name, 0) / max(router.owners[name].weight, 0.0001)
            for name in names
        ]
        mean = sum(weighted) / len(weighted) if weighted else 0
        if mean > 0:
            shares.extend(value / mean for value in weighted)
    by_segment = {}
    for segment in ("enterprise", "mid-market", "smb"):
        subset = [i for i in touched if i["segment"] == segment]
        if subset:
            by_segment[segment] = {
                "routed": len(subset),
                "sla_attainment_pct": round(
                    100 * sum(i["sla_met"] for i in subset) / len(subset), 1
                ),
            }
    return {
        "seed": seed,
        "count": count,
        "policy": policy,
        "summary": summary,
        "routed": routed,
        "sla_attainment_pct": round(100 * met / routed, 1) if routed else 0.0,
        "high_intent_sla_pct": round(
            100 * sum(i["sla_met"] for i in high_intent) / len(high_intent), 1
        ) if high_intent else 0.0,
        "untouched_pct": round(
            100 * sum(i["untouched"] for i in touched) / routed, 1
        ) if routed else 0.0,
        "median_response_business_hours": round(statistics.median(business), 2)
        if business else 0.0,
        "p90_response_business_hours": round(_percentile(business, 90), 2),
        "median_response_wall_hours": round(statistics.median(wall), 2)
        if wall else 0.0,
        "p90_response_wall_hours": round(_percentile(wall, 90), 2),
        "expected_meetings": round(meetings, 1),
        "expected_meetings_no_seniority_uplift": round(meetings_no_uplift, 1),
        "instant_touch_meetings": round(instant, 1),
        "load_share_gini": round(gini(shares), 3),
        "senior_share_high_intent_pct": round(
            100 * sum(
                1 for i in high_intent if i["seniority"] == 3
            ) / len(high_intent), 1
        ) if high_intent else 0.0,
        "manager_escalations": summary["manager_escalations"],
        "overflow": summary["overflow"],
        "leakage": modelled_leakage(touched, assumptions),
        "by_segment": by_segment,
        "audit_entries": len(router.audit),
    }


def compare_policies(seeds=range(42, 52), count=2400, assumptions=None):
    """Paired policy comparison across seeds. Mean and range per metric."""
    assumptions = assumptions or load_assumptions()
    results = {}
    for policy in ("weighted_fairness", "round_robin", "senior_first"):
        runs = [
            run_scenario(seed=seed, count=count, policy=policy,
                         assumptions=assumptions)
            for seed in seeds
        ]
        metrics = {}
        for key in (
            "sla_attainment_pct", "high_intent_sla_pct",
            "median_response_business_hours", "p90_response_wall_hours",
            "expected_meetings", "expected_meetings_no_seniority_uplift",
            "load_share_gini", "manager_escalations", "overflow",
            "senior_share_high_intent_pct",
        ):
            values = [run[key] for run in runs]
            metrics[key] = {
                "mean": round(statistics.mean(values), 2),
                "min": min(values),
                "max": max(values),
            }
        leakage_base = [run["leakage"]["base_usd"] for run in runs]
        metrics["leakage_base_usd"] = {
            "mean": _round_money(statistics.mean(leakage_base)),
            "min": min(leakage_base),
            "max": max(leakage_base),
        }
        results[policy] = {"seeds": len(runs), "metrics": metrics}
    return results


def capacity_what_if(seeds=range(42, 47), count=2400, assumptions=None):
    """Where does the next owner pay? Mean delta across seeds for one
    extra fully ramped owner in each enterprise and mid-market pool.
    Owners are seeded by name, so adding one does not reshuffle the
    rest of the org. Deltas are paired by seed."""
    assumptions = assumptions or load_assumptions()
    seeds = list(seeds)
    bases = [
        run_scenario(seed=seed, count=count, assumptions=assumptions)
        for seed in seeds
    ]
    base = bases[0]
    options = {}
    for segment in ("enterprise", "mid-market"):
        for region in ("EMEA", "AMER", "APAC", "LATAM"):
            deltas_manager = []
            deltas_meetings = []
            sla_values = []
            manager_values = []
            meetings_values = []
            for seed, seed_base in zip(seeds, bases):
                run = run_scenario(
                    seed=seed, count=count, assumptions=assumptions,
                    extra_owners={(segment, region): 1},
                )
                deltas_manager.append(
                    run["manager_escalations"]
                    - seed_base["manager_escalations"]
                )
                deltas_meetings.append(
                    run["expected_meetings"] - seed_base["expected_meetings"]
                )
                sla_values.append(run["sla_attainment_pct"])
                manager_values.append(run["manager_escalations"])
                meetings_values.append(run["expected_meetings"])
            options[f"+1 {segment} {region} owner"] = {
                "manager_escalations": round(
                    statistics.mean(manager_values), 1),
                "delta_manager": round(statistics.mean(deltas_manager), 1),
                "delta_manager_range": [min(deltas_manager),
                                        max(deltas_manager)],
                "expected_meetings": round(
                    statistics.mean(meetings_values), 1),
                "delta_meetings": round(
                    statistics.mean(deltas_meetings), 1),
                "sla_attainment_pct": round(
                    statistics.mean(sla_values), 1),
            }
    return {"base": base, "seeds": len(seeds), "options": options}
