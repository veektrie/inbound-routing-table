"""Generate the scale report: 2,400 synthetic leads, policy comparison,
stressed scenario, capacity what-if and sensitivity.

    python3 run_scale.py            # writes reports/
    python3 run_scale.py --seeds 5  # faster, fewer comparison seeds

All data is synthetic. Rates in the generator and assumptions in
assumptions.json are inputs, so the outputs are consequences of those
inputs, not market findings. The report says so wherever a number
could be screenshotted out of context.
"""

import argparse
import copy
import csv
import json
import pathlib

from commercial import (
    capacity_what_if,
    compare_policies,
    load_assumptions,
    run_scenario,
)
from synthetic import generate_leads, write_leads_csv

BASE_DIR = pathlib.Path(__file__).parent
REPORTS = BASE_DIR / "reports"


def _money(value):
    return f"${value:,}"


def build_report(seeds=10):
    assumptions = load_assumptions()
    base = run_scenario(seed=42, count=2400, assumptions=assumptions)
    comparison = compare_policies(
        seeds=range(42, 42 + seeds), count=2400, assumptions=assumptions
    )
    stressed = run_scenario(
        seed=42, count=3840, assumptions=assumptions,
        absence_multiplier=1.8,
    )
    what_if = capacity_what_if(count=2400, assumptions=assumptions)

    # Sensitivity: halve and double the meeting decay rate.
    sensitivity = {}
    for label, factor in (("decay_x0.5", 0.5), ("decay_x2", 2.0)):
        varied = copy.deepcopy(assumptions)
        varied["meeting_model"]["decay_per_wall_clock_hour"] *= factor
        run = run_scenario(seed=42, count=2400, assumptions=varied)
        sensitivity[label] = {
            "expected_meetings": run["expected_meetings"],
            "leakage_base_usd": run["leakage"]["base_usd"],
        }

    summary = base["summary"]
    lines = [
        "# Inbound routing at scale: synthetic report",
        "",
        "SYNTHETIC DATA. 2,400 generated leads over 20 business days, "
        "12 territory pools, 53 pool owners plus 6 overflow and 8 "
        "account owners. Generator rates and commercial assumptions "
        "are inputs (synthetic.py, assumptions.json, "
        "docs/DATA_CARD.md), so every rate below is a consequence of "
        "those inputs, not a market finding and not client results.",
        "",
        "## Base run (seed 42, weighted fairness)",
        "",
        f"- Leads in: {summary['leads']}, routed {summary['routed']}, "
        f"failed closed {summary['failed']}",
        f"- Existing account {summary['existing_account']}, account "
        f"cohesion {summary['account_cohesion']}, repeat intent "
        f"reopenings {summary['repeat_intent']}",
        f"- Overflow {summary['overflow']}, manager queue escalations "
        f"{summary['manager_escalations']}, degraded-pool fallback "
        f"{summary['fallback']}",
        f"- Suppression {summary['suppression_fails']}, manual review "
        f"{summary['review_fails']}, duplicate merges "
        f"{summary['duplicate_merges']}, unrouted "
        f"{summary['unrouted_fails']}",
        f"- Audit entries: {base['audit_entries']:,} "
        "(every rule evaluation, per lead)",
        "",
        "## Speed to lead and SLA (simulated first touch)",
        "",
        "First touch is simulated from assumptions.json. Untouched "
        "leads stay in every denominator.",
        "",
        f"- SLA attainment: {base['sla_attainment_pct']} percent overall, "
        f"{base['high_intent_sla_pct']} percent on demo, pricing and "
        "partner leads",
        f"- Untouched inside the window: {base['untouched_pct']} percent",
        f"- Median response: {base['median_response_business_hours']} "
        f"business hours ({base['median_response_wall_hours']} "
        "wall-clock hours, weekends and evenings included)",
        f"- P90 response: {base['p90_response_business_hours']} "
        f"business hours ({base['p90_response_wall_hours']} wall-clock)",
        "",
        "| Segment | Routed | SLA attainment % |",
        "|---|---|---|",
    ]
    for segment, stats in base["by_segment"].items():
        lines.append(
            f"| {segment} | {stats['routed']} | "
            f"{stats['sla_attainment_pct']} |"
        )
    lines += [
        "",
        "Segment rows can sum below the routed total: continuity "
        "leads with no segment after enrichment route to their named "
        "owner and sit outside the segment split. Enterprise "
        "attainment is the lowest because engaged enterprise intent "
        "carries a 2 business hour cap. Whether that cap is staffed, "
        "lengthened, or accepted and priced is a capacity decision; "
        "the table makes it visible instead of hiding it in a "
        "blended average.",
        "",
        "## Modelled leakage (assumptions, not measurement)",
        "",
        f"Expected meetings under the stated decay model: "
        f"{base['expected_meetings']} versus "
        f"{base['instant_touch_meetings']} at instant first touch. "
        f"Lost meetings by segment: "
        + ", ".join(
            f"{segment} {value}"
            for segment, value in
            base["leakage"]["lost_meetings_by_segment"].items()
        )
        + ".",
        "",
        f"Modelled pipeline leakage over the 20 days: "
        f"{_money(base['leakage']['low_usd'])} low, "
        f"{_money(base['leakage']['base_usd'])} base, "
        f"{_money(base['leakage']['high_usd'])} high. These are "
        "arithmetic consequences of assumptions.json, rounded hard. "
        "They size the prize for faster first touch under those "
        "assumptions. They are not revenue anyone lost.",
        "",
        "Sensitivity on the decay rate, same leads and draws: "
        f"half decay gives {sensitivity['decay_x0.5']['expected_meetings']} "
        f"expected meetings and "
        f"{_money(sensitivity['decay_x0.5']['leakage_base_usd'])} base "
        f"leakage; double decay gives "
        f"{sensitivity['decay_x2']['expected_meetings']} meetings and "
        f"{_money(sensitivity['decay_x2']['leakage_base_usd'])}. "
        "Sensitivity covers the base run only; policy and hiring "
        "rankings below are not retested at other decay rates.",
        "",
        "## Policy comparison (paired draws, "
        f"{seeds} seeds, mean and range)",
        "",
        "Each lead draws the same underlying response randomness under "
        "every policy, so deltas come from assignment. Fairness is "
        "pool-normalised load share Gini, 0 is perfectly even.",
        "",
        "| Policy | SLA % | High intent SLA % | Expected meetings | "
        "Meetings, no seniority uplift | Load Gini | Manager queue |",
        "|---|---|---|---|---|---|---|",
    ]
    labels = {
        "weighted_fairness": "Weighted fairness",
        "round_robin": "Strict round robin",
        "senior_first": "Senior first (priority 70+)",
    }
    for policy, label in labels.items():
        m = comparison[policy]["metrics"]
        lines.append(
            f"| {label} | {m['sla_attainment_pct']['mean']} "
            f"({m['sla_attainment_pct']['min']} to "
            f"{m['sla_attainment_pct']['max']}) | "
            f"{m['high_intent_sla_pct']['mean']} | "
            f"{m['expected_meetings']['mean']} | "
            f"{m['expected_meetings_no_seniority_uplift']['mean']} | "
            f"{m['load_share_gini']['mean']} | "
            f"{m['manager_escalations']['mean']} |"
        )
    lines += [
        "",
        "Reading: senior first only wins while the assumed seniority "
        "uplift holds. Switch the uplift off and its expected "
        "meetings land on top of weighted fairness, with slightly "
        "better high-intent SLA, while fairness keeps load far more "
        "even than strict round robin, which ignores ramp weights "
        "and load (it does skip absent owners). Senior first also "
        "concentrates high-intent leads on senior owners; see "
        "senior_share_high_intent_pct in the JSON. Weighted fairness "
        "is the default as a judgement call about concentration risk "
        "and rep development. Senior first earns its place only "
        "where a team has evidence senior owners convert high-intent "
        "leads better, which analyse_export.py can check when the "
        "export carries meeting and seniority columns.",
        "",
        "## Stressed scenario (1.6x volume, 1.8x absence)",
        "",
        f"3,840 synthetic leads: routed {stressed['routed']}, overflow "
        f"{stressed['overflow']}, manager queue "
        f"{stressed['manager_escalations']}, SLA attainment "
        f"{stressed['sla_attainment_pct']} percent, expected meetings "
        f"{stressed['expected_meetings']}. The manager queue is where "
        "capacity failure becomes visible first, which is why it is "
        "a routed state with a clock and not a silent fail.",
        "",
        "## Capacity what-if: where the next owner pays",
        "",
        f"One extra fully ramped owner per option, mean delta across "
        f"{what_if['seeds']} seeds, paired by seed. Owners are seeded "
        "by name so the extra hire does not reshuffle the org.",
        "",
        "| Option | Manager queue | Delta | Expected meetings | Delta | SLA % |",
        "|---|---|---|---|---|---|",
    ]
    for option, stats in sorted(
        what_if["options"].items(),
        key=lambda kv: (kv[1]["delta_manager"], -kv[1]["delta_meetings"]),
    ):
        lines.append(
            f"| {option} | {stats['manager_escalations']} | "
            f"{stats['delta_manager']} | {stats['expected_meetings']} | "
            f"{stats['delta_meetings']} | {stats['sla_attainment_pct']} |"
        )
    lines += [
        "",
        "Every tested pool clears some queue; none moves expected "
        "meetings much, because overflow and the manager queue "
        "already catch most leads. Read this as queue relief per "
        "hire, not a revenue case. SMB pools were not tested. Rerun "
        "with your own volumes and assumptions before treating any "
        "row as a hiring case.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python3 synthetic.py        # regenerate data/synthetic_leads.csv",
        "python3 run_scale.py        # this report plus JSON and CSV",
        "python3 analyse_export.py data/synthetic_crm_export.csv",
        "python3 -m unittest discover -v",
        "```",
        "",
    ]
    payload = {
        "synthetic_notice": (
            "Synthetic data and stated assumptions only. Not client "
            "results, not market findings."
        ),
        "base": base,
        "policy_comparison": comparison,
        "stressed": stressed,
        "capacity_what_if": what_if["options"],
        "sensitivity": sensitivity,
    }
    return "\n".join(lines), payload, comparison


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seeds", type=int, default=10,
                        help="Seeds for the policy comparison")
    args = parser.parse_args()

    write_leads_csv(generate_leads())
    report, payload, comparison = build_report(seeds=args.seeds)
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "scale-report.md").write_text(report, encoding="utf-8")
    with open(REPORTS / "scale-summary.json", "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    with open(REPORTS / "policy-comparison.csv", "w", newline="",
              encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["policy", "metric", "mean", "min", "max", "seeds"])
        for policy, result in comparison.items():
            for metric, stats in result["metrics"].items():
                writer.writerow([policy, metric, stats["mean"],
                                 stats["min"], stats["max"],
                                 result["seeds"]])
    print("Wrote reports/scale-report.md, reports/scale-summary.json, "
          "reports/policy-comparison.csv")
    print(report.split("## Policy comparison")[0])


if __name__ == "__main__":
    main()
