# Inbound routing at scale: synthetic report

SYNTHETIC DATA. 2,400 generated leads over 20 business days, 12 territory pools, 53 pool owners plus 6 overflow and 8 account owners. Generator rates and commercial assumptions are inputs (synthetic.py, assumptions.json, docs/DATA_CARD.md), so every rate below is a consequence of those inputs, not a market finding and not client results.

## Base run (seed 42, weighted fairness)

- Leads in: 2400, routed 2098, failed closed 302
- Existing account 130, account cohesion 143, repeat intent reopenings 19
- Overflow 60, manager queue escalations 24, degraded-pool fallback 198
- Suppression 120, manual review 76, duplicate merges 47, unrouted 59
- Audit entries: 39,268 (every rule evaluation, per lead)

## Speed to lead and SLA (simulated first touch)

First touch is simulated from assumptions.json. Untouched leads stay in every denominator.

- SLA attainment: 77.6 percent overall, 60.6 percent on demo, pricing and partner leads
- Untouched inside the window: 4.8 percent
- Median response: 5.17 business hours (18.94 wall-clock hours, weekends and evenings included)
- P90 response: 21.78 business hours (100.28 wall-clock)

| Segment | Routed | SLA attainment % |
|---|---|---|
| enterprise | 416 | 73.3 |
| mid-market | 717 | 79.9 |
| smb | 955 | 77.8 |

Segment rows can sum below the routed total: continuity leads with no segment after enrichment route to their named owner and sit outside the segment split. Enterprise attainment is the lowest because engaged enterprise intent carries a 2 business hour cap. Whether that cap is staffed, lengthened, or accepted and priced is a capacity decision; the table makes it visible instead of hiding it in a blended average.

## Modelled leakage (assumptions, not measurement)

Expected meetings under the stated decay model: 311.2 versus 368.0 at instant first touch. Lost meetings by segment: enterprise 8.4, mid-market 19.5, smb 28.8.

Modelled pipeline leakage over the 20 days: $300,000 low, $600,000 base, $1,080,000 high. These are arithmetic consequences of assumptions.json, rounded hard. They size the prize for faster first touch under those assumptions. They are not revenue anyone lost.

Sensitivity on the decay rate, same leads and draws: half decay gives 336.1 expected meetings and $340,000 base leakage; double decay gives 274.4 meetings and $1,000,000. Sensitivity covers the base run only; policy and hiring rankings below are not retested at other decay rates.

## Policy comparison (paired draws, 10 seeds, mean and range)

Each lead draws the same underlying response randomness under every policy, so deltas come from assignment. Fairness is pool-normalised load share Gini, 0 is perfectly even.

| Policy | SLA % | High intent SLA % | Expected meetings | Meetings, no seniority uplift | Load Gini | Manager queue |
|---|---|---|---|---|---|---|
| Weighted fairness | 77.66 (75.6 to 79.3) | 58.81 | 305.86 | 295.7 | 0.02 | 30.2 |
| Strict round robin | 77.63 (75.2 to 79.9) | 59.0 | 303.03 | 295.08 | 0.11 | 29.9 |
| Senior first (priority 70+) | 77.82 (75.6 to 79.6) | 59.66 | 308.92 | 295.65 | 0.02 | 29.8 |

Reading: senior first only wins while the assumed seniority uplift holds. Switch the uplift off and its expected meetings land on top of weighted fairness, with slightly better high-intent SLA, while fairness keeps load far more even than strict round robin, which ignores ramp weights and load (it does skip absent owners). Senior first also concentrates high-intent leads on senior owners; see senior_share_high_intent_pct in the JSON. Weighted fairness is the default as a judgement call about concentration risk and rep development. Senior first earns its place only where a team has evidence senior owners convert high-intent leads better, which analyse_export.py can check when the export carries meeting and seniority columns.

## Stressed scenario (1.6x volume, 1.8x absence)

3,840 synthetic leads: routed 3348, overflow 189, manager queue 306, SLA attainment 75.3 percent, expected meetings 485.9. The manager queue is where capacity failure becomes visible first, which is why it is a routed state with a clock and not a silent fail.

## Capacity what-if: where the next owner pays

One extra fully ramped owner per option, mean delta across 5 seeds, paired by seed. Owners are seeded by name so the extra hire does not reshuffle the org.

| Option | Manager queue | Delta | Expected meetings | Delta | SLA % |
|---|---|---|---|---|---|
| +1 enterprise EMEA owner | 21 | -4.2 | 302.4 | -0.3 | 77.9 |
| +1 enterprise AMER owner | 21.2 | -4 | 302.9 | 0.3 | 77.8 |
| +1 mid-market AMER owner | 21.6 | -3.6 | 302.7 | 0.0 | 77.9 |
| +1 mid-market EMEA owner | 22 | -3.2 | 302.5 | -0.1 | 77.9 |
| +1 enterprise LATAM owner | 24 | -1.2 | 302.7 | 0.1 | 77.8 |
| +1 mid-market APAC owner | 24 | -1.2 | 302.7 | 0.0 | 77.9 |
| +1 mid-market LATAM owner | 24.8 | -0.4 | 302.6 | 0.0 | 77.8 |
| +1 enterprise APAC owner | 24.8 | -0.4 | 302.6 | -0.1 | 77.8 |

Every tested pool clears some queue; none moves expected meetings much, because overflow and the manager queue already catch most leads. Read this as queue relief per hire, not a revenue case. SMB pools were not tested. Rerun with your own volumes and assumptions before treating any row as a hiring case.

## Reproduce

```bash
python3 synthetic.py        # regenerate data/synthetic_leads.csv
python3 run_scale.py        # this report plus JSON and CSV
python3 analyse_export.py data/synthetic_crm_export.csv
python3 -m unittest discover -v
```
