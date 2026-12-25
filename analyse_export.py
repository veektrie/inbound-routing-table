"""Bring your own CRM export: routing diagnostic on real timestamps.

The simulation in commercial.py shows what routing decisions would be
worth under stated assumptions. This tool is the other half: point it
at a CRM export and it reports observed speed to lead, SLA attainment
and owner load from the timestamps already in the export. Observed
metrics only, no modelled leakage, no invented outcomes.

Expected columns (rename yours to match, or edit COLUMN_MAP):
    lead_id, created_at, first_touch_at, owner, source, segment,
    region, domain
Optional columns: owner_seniority (1 to 3) and meeting_booked
(yes or no). When both are present the diagnostic also reports
observed meeting rate by seniority and by speed bucket, which is
the evidence a team needs before adopting a senior-first policy.
created_at and first_touch_at are ISO timestamps. A blank
first_touch_at means untouched and is counted, never dropped, so the
denominator cannot flatter the result. SLA hours reuse the routing
table rules (intent capped by segment) on the region clock.

Usage:
    python3 analyse_export.py data/synthetic_crm_export.csv
    python3 analyse_export.py your_export.csv --out report.md
"""

import argparse
import csv
import pathlib
import statistics
import sys

from commercial import _percentile, gini, load_assumptions, simulate_first_touch
from router import (
    REGION_HOLIDAYS,
    REGION_TIMEZONES,
    add_business_hours,
    business_hours_between,
    effective_sla_hours,
    parse_submitted_at,
)
from synthetic import generate_leads, make_router

BASE_DIR = pathlib.Path(__file__).parent
COLUMN_MAP = {
    "lead_id": "lead_id",
    "created_at": "created_at",
    "first_touch_at": "first_touch_at",
    "owner": "owner",
    "source": "source",
    "segment": "segment",
    "region": "region",
    "domain": "domain",
}


def load_export(path):
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in COLUMN_MAP.values()
                   if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(
                f"Export is missing columns {missing}. "
                f"Found: {reader.fieldnames}. Rename columns or edit "
                "COLUMN_MAP in analyse_export.py."
            )
        rows = []
        for row in reader:
            item = {key: (row.get(column) or "").strip()
                    for key, column in COLUMN_MAP.items()}
            for optional in ("owner_seniority", "meeting_booked"):
                item[optional] = (row.get(optional) or "").strip()
            rows.append(item)
        return rows


def analyse(rows):
    """Observed metrics from export timestamps. No modelling."""
    items = []
    invalid = 0
    for row in rows:
        try:
            created = parse_submitted_at(row["created_at"])
        except (TypeError, ValueError):
            invalid += 1
            continue
        region = row["region"].upper()
        tz = REGION_TIMEZONES.get(region, "UTC")
        holidays = REGION_HOLIDAYS.get(region, frozenset())
        sla_hours = effective_sla_hours(row["source"], row["segment"])
        due = add_business_hours(created, sla_hours, tz, holidays)
        untouched = not row["first_touch_at"]
        if untouched:
            business = wall = None
            met = False
        else:
            try:
                touched_at = parse_submitted_at(row["first_touch_at"])
            except (TypeError, ValueError):
                invalid += 1
                continue
            business = business_hours_between(created, touched_at, tz, holidays)
            wall = (touched_at - created).total_seconds() / 3600
            met = touched_at <= due
        items.append({
            **row,
            "sla_hours": sla_hours,
            "sla_met": met,
            "untouched": untouched,
            "response_business_hours": business,
            "response_wall_hours": wall,
        })

    def block(subset):
        if not subset:
            return {"leads": 0}
        business = [i["response_business_hours"] for i in subset
                    if not i["untouched"]]
        wall = [i["response_wall_hours"] for i in subset
                if not i["untouched"]]
        return {
            "leads": len(subset),
            "sla_attainment_pct": round(
                100 * sum(i["sla_met"] for i in subset) / len(subset), 1),
            "untouched_pct": round(
                100 * sum(i["untouched"] for i in subset) / len(subset), 1),
            "median_business_hours": round(statistics.median(business), 2)
            if business else None,
            "p90_business_hours": round(_percentile(business, 90), 2)
            if business else None,
            "median_wall_hours": round(statistics.median(wall), 2)
            if wall else None,
            "p90_wall_hours": round(_percentile(wall, 90), 2)
            if wall else None,
        }

    owners = {}
    for item in items:
        owners[item["owner"] or "(no owner)"] = \
            owners.get(item["owner"] or "(no owner)", 0) + 1
    return {
        "rows_in": len(rows),
        "invalid_rows": invalid,
        "overall": block(items),
        "by_source": {
            source: block([i for i in items if i["source"] == source])
            for source in sorted({i["source"] for i in items})
        },
        "by_segment": {
            segment: block([i for i in items if i["segment"] == segment])
            for segment in sorted({i["segment"] for i in items})
        },
        "owner_loads": dict(sorted(owners.items(),
                                   key=lambda kv: -kv[1])),
        "owner_load_gini": round(gini(list(owners.values())), 3),
        "no_owner_leads": owners.get("(no owner)", 0),
        "meeting_by_seniority": _meeting_block(
            items, lambda i: i.get("owner_seniority") or "(unknown)"),
        "meeting_by_speed": _meeting_block(items, _speed_bucket),
    }


def _speed_bucket(item):
    if item["untouched"]:
        return "untouched"
    hours = item["response_wall_hours"]
    if hours <= 1:
        return "under 1 wall hour"
    if hours <= 8:
        return "1 to 8 wall hours"
    if hours <= 24:
        return "8 to 24 wall hours"
    return "over 24 wall hours"


def _meeting_block(items, key_fn):
    """Observed meeting rate per group, only when the export carries
    meeting_booked. Empty dict otherwise, never estimated."""
    if not any(i.get("meeting_booked") for i in items):
        return {}
    groups = {}
    for item in items:
        if not item.get("meeting_booked"):
            continue
        groups.setdefault(key_fn(item), []).append(item)
    return {
        key: {
            "leads": len(group),
            "meeting_rate_pct": round(
                100 * sum(
                    i["meeting_booked"].lower() in ("yes", "true", "1")
                    for i in group
                ) / len(group), 1),
        }
        for key, group in sorted(groups.items())
    }


def render_markdown(result, source_name):
    overall = result["overall"]
    synthetic = "synthetic" in source_name.lower()
    lines = [
        "# Inbound routing diagnostic (observed timestamps)"
        + (" SYNTHETIC SAMPLE" if synthetic else ""),
        "",
        f"Source: `{source_name}`. Observed metrics only: no modelled "
        "leakage and no assumed conversion rates. Untouched leads stay "
        "in every denominator. SLA is recomputed on the region clock "
        "from the export, so it can differ slightly from an "
        "owner-clock routing SLA.",
        "",
        f"- Rows in: {result['rows_in']} "
        f"(invalid timestamps skipped and counted: "
        f"{result['invalid_rows']})",
        f"- Leads analysed: {overall.get('leads', 0)}",
        f"- SLA attainment: {overall.get('sla_attainment_pct')} percent",
        f"- Untouched: {overall.get('untouched_pct')} percent",
        f"- Median speed to lead: "
        f"{overall.get('median_business_hours')} business hours, "
        f"{overall.get('median_wall_hours')} wall-clock hours",
        f"- P90 speed to lead: {overall.get('p90_business_hours')} "
        f"business hours, {overall.get('p90_wall_hours')} wall-clock "
        "hours",
        f"- Leads with no owner: {result['no_owner_leads']}",
        f"- Owner load Gini: {result['owner_load_gini']} "
        "(0 is perfectly even, raw loads, ramp not accounted for)",
        "",
        "## By source",
        "",
        "| Source | Leads | SLA % | Untouched % | Median business h | P90 wall h |",
        "|---|---|---|---|---|---|",
    ]
    for source, stats in result["by_source"].items():
        lines.append(
            f"| {source} | {stats['leads']} | "
            f"{stats['sla_attainment_pct']} | {stats['untouched_pct']} | "
            f"{stats['median_business_hours']} | {stats['p90_wall_hours']} |"
        )
    lines += [
        "",
        "## By segment",
        "",
        "| Segment | Leads | SLA % | Untouched % | Median business h | P90 wall h |",
        "|---|---|---|---|---|---|",
    ]
    for segment, stats in result["by_segment"].items():
        lines.append(
            f"| {segment} | {stats['leads']} | "
            f"{stats['sla_attainment_pct']} | {stats['untouched_pct']} | "
            f"{stats['median_business_hours']} | {stats['p90_wall_hours']} |"
        )
    if result.get("meeting_by_seniority"):
        lines += [
            "", "## Observed meeting rate by owner seniority", "",
            "| Seniority | Leads | Meeting rate % |", "|---|---|---|",
        ]
        for key, stats in result["meeting_by_seniority"].items():
            lines.append(
                f"| {key} | {stats['leads']} | "
                f"{stats['meeting_rate_pct']} |"
            )
        lines += [
            "", "## Observed meeting rate by speed to lead", "",
            "| Speed | Leads | Meeting rate % |", "|---|---|---|",
        ]
        for key, stats in result["meeting_by_speed"].items():
            lines.append(
                f"| {key} | {stats['leads']} | "
                f"{stats['meeting_rate_pct']} |"
            )
    lines += ["", "## Owner load (top 15)", ""]
    for owner, load in list(result["owner_loads"].items())[:15]:
        lines.append(f"- {owner}: {load}")
    lines.append("")
    return "\n".join(lines)


def make_sample_export(path=None, seed=42, count=2400):
    """Write the labelled synthetic export used to demo this tool.

    Built from the same seeded scale run as the reports, so the
    diagnostic output can be checked against the simulation.
    meeting_booked is drawn from the assumptions.json meeting model
    and is synthetic like everything else in the file.
    """
    path = pathlib.Path(path) if path else \
        BASE_DIR / "data" / "synthetic_crm_export.csv"
    assumptions = load_assumptions()
    leads = generate_leads(count=count, seed=seed)
    router = make_router(seed=seed)
    rows = router.route_all(leads)
    touched = {
        item["lead_id"]: item
        for item in simulate_first_touch(rows, router, seed, assumptions)
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(list(COLUMN_MAP.values())
                        + ["owner_seniority", "meeting_booked"])
        for row in rows:
            if row["status"] != "ROUTED":
                continue
            item = touched[row["lead_id"]]
            created = parse_submitted_at(row["submitted_at"])
            owner = router.owners[row["owner"]]
            holidays = router.holidays.get(owner.region, frozenset())
            first_touch = "" if item["untouched"] else add_business_hours(
                created, item["response_business_hours"],
                owner.timezone_name, holidays,
            ).strftime("%Y-%m-%dT%H:%M:%SZ")
            domain = row["email"].rsplit("@", 1)[-1]
            import math
            import random as _random
            model = assumptions["meeting_model"]
            base = model["base_meeting_rate_by_source"].get(
                row["source"], 0.05)
            uplift = model["seniority_meeting_uplift"][
                str(owner.seniority)]
            hours = assumptions["response_simulation"][
                "untouched_decay_hours"] if item["untouched"] \
                else item["response_wall_hours"]
            probability = base * uplift * math.exp(
                -model["decay_per_wall_clock_hour"] * hours)
            draw = _random.Random(
                f"meeting:{seed}:{row['lead_id']}").random()
            writer.writerow([
                row["lead_id"], row["submitted_at"], first_touch,
                row["owner"], row["source"], row["segment"],
                row["region"], domain, owner.seniority,
                "yes" if draw < probability else "no",
            ])
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("export", nargs="?",
                        help="CRM export CSV to analyse")
    parser.add_argument("--out", help="Write the markdown report here")
    parser.add_argument("--make-sample", action="store_true",
                        help="Regenerate data/synthetic_crm_export.csv")
    args = parser.parse_args(argv)
    if args.make_sample:
        print(f"Wrote synthetic sample export to {make_sample_export()}")
        if not args.export:
            return 0
    if not args.export:
        parser.error("give an export CSV, or --make-sample")
    result = analyse(load_export(args.export))
    report = render_markdown(result, args.export)
    if args.out:
        pathlib.Path(args.out).write_text(report, encoding="utf-8")
        print(f"Wrote {args.out}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
