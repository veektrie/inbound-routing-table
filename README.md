# Inbound routing table

Inbound leads do not die from bad strategy. They die from a missing
owner, a duplicate task, an existing customer routed cold, a hot demo
request merged into a newsletter record, or a pool that is full with
nowhere for the lead to go. This repo is a tested routing table that
handles those failure modes before they touch a CRM, plus the
commercial layer that prices the tradeoffs: speed to lead, SLA
attainment, capacity, fairness versus conversion, and where the next
hire actually pays.

All data is synthetic and labelled synthetic. Nothing here is a
client system or client results. Generator rates and commercial
assumptions are stated inputs (docs/DATA_CARD.md, assumptions.json),
so the numbers below demonstrate decision logic under those inputs,
not market findings.

## The 30 second version

- 2,400 synthetic leads over 20 business days, 12 territory pools,
  53 pool owners plus overflow and account owners, routed with a
  written precedence order and an audit entry for every rule
  evaluation (39,268 entries on the base run).
- Base run: 2,098 routed, 302 failed closed with a queue, a plain
  reason and a next step. 60 overflow assignments and 24 manager
  queue escalations when pools filled or emptied.
- Simulated first touch under stated assumptions: 77.6 percent SLA
  attainment overall, 60.6 percent on demo, pricing and partner
  leads, median response 5.17 business hours. High intent is the
  hard clock, which is the point: blended attainment flatters a
  queue that is slow where it matters.
- Policy comparison across 10 seeds with paired draws: senior
  first only beats weighted fairness while the assumed seniority
  uplift holds. With the uplift off they tie on expected meetings
  (295.7 versus 295.65) and fairness keeps load far more even than
  strict round robin (load Gini 0.02 versus 0.11). Default recommendation:
  weighted fairness.
- Bring your own CRM export: `analyse_export.py` runs the same
  speed-to-lead, SLA and load diagnostic on real timestamps from
  your export, observed metrics only.

```bash
python3 router.py                                   # curated 36-lead fixture
python3 run_scale.py                                # 2,400-lead report
python3 analyse_export.py data/synthetic_crm_export.csv
python3 -m unittest discover -v                     # 79 tests
```

Python 3.11 plus, standard library only.

## What is in here

| File | What it does |
|---|---|
| router.py | Routing engine: precedence, suppression, dedupe, enrichment, continuity, territory pools, daily weighted capacity, overflow, owner-clock SLA, escalation, audit trail |
| synthetic.py | Seeded generator and scale org: 2,400 leads, 12 pools, ramp weights, absence windows, campaign bursts |
| commercial.py | Simulated first touch, SLA and speed-to-lead metrics, expected meetings, modelled leakage with sensitivity, paired policy comparison, capacity what-if |
| analyse_export.py | Diagnostic on a real CRM export: observed SLA, speed to lead, untouched share, owner load |
| run_scale.py | Generates reports/scale-report.md, scale-summary.json, policy-comparison.csv |
| assumptions.json | Every commercial assumption in one place, labelled as assumption |
| dummy_leads.csv | Curated 36-lead edge-case fixture, readable by eye |
| data/ | Generated synthetic leads and synthetic CRM export |
| reports/ | Generated scale report and machine-readable summaries |
| docs/DATA_CARD.md | Generator rates, org shape, what not to claim |
| docs/DECISIONS.md | Decision log with the tradeoff each rule accepts |
| test_router.py, test_scale_commercial.py | 79 tests: rules, invariants, commercial honesty properties |

## Precedence order

Every lead is evaluated in this order, highest first. The first rule
that decides the lead stops the rest, and every rule evaluated is
written to the audit trail.

| # | Rule | Result |
|---|------|--------|
| 1 | Validation and idempotent replay | Malformed timestamp or blank lead_id fails closed. Same lead_id and payload returns the original decision with no load change. Changed payload raises a conflict. |
| 2 | Suppression | Invalid email, disposable domain, competitor domain fail to the suppression queue. Personal email at high intent and role inboxes go to manual review instead of the bin. |
| 3 | Duplicate email | Normalised for plus addressing and Gmail dots. Equal or lower intent merges into the first record, no second task. Higher intent reopens to the original owner with a fresh SLA. |
| 4 | Continuity | Existing account match on registrable domain, subdomains included, then account cohesion for a second contact. Beats territory and does not need segment or region. Owner and backup both out escalates to the manager queue. |
| 5 | Enrichment | Missing segment from employee count bands, missing region from the country map, fills labelled by origin. Still missing fails closed for territory routing. |
| 6 | Territory pool | Segment plus region, daily capacity weighted by ramp, absence skipped, overflow pool before manager queue. |
| 7 | Unknown territory | Fails closed to the unrouted queue. No owner is ever guessed. |

Three of these rules exist because version 2 got them wrong and a
peer review caught it: hot repeat intent was merged away, existing
accounts were blocked by missing fields, and backup cover was named
without checking the backup was in. The decision log records each
fix and the tradeoff it accepts.

## Capacity, fairness and the conversion tradeoff

Capacity is per owner per business day on the owner local clock,
weighted by ramp factor, so a ramping owner at 0.5 fills at half the
daily count of a fully ramped peer. Selection uses total weighted
load share, because selecting on the daily count hands the first
lead every morning to the same owner and quietly unbalances the
month. A pool with at least half its members unavailable labels the
assignment fallback; one absence in a pool of six is normal
operations, not a fallback event. A whole pool unavailable spills
to the segment overflow pool on the overflow owner clock, then to
the manager queue, which is a routed state with a clock and a next
step, never a silent fail.

Assignment policy is switchable so the tradeoff can be measured
instead of argued about:

- weighted_fairness: least weighted load share first.
- round_robin: strict rotation, ignoring ramp and load.
- senior_first: priority 70 plus goes to the most senior available
  owner, fairness otherwise.

The comparison runs every policy on the same leads with the same
underlying response draws across 10 seeds, and reports mean and
range. Senior first produces more expected meetings only while the
assumed seniority uplift in assumptions.json holds. Switch the
uplift off and it ties weighted fairness, which is the break-even
a team should check in its own CRM data before adopting it. Full
table in reports/scale-report.md.

## Owner clock SLA

Intent sets the hours, segment caps them, existing accounts get a
tighter cap again. The effective value is the smallest that applies.

| Intent source | Intent hours | | Cap | Business hours |
|---|---|---|---|---|
| Demo request | 2 | | Enterprise | 2 |
| Pricing page | 4 | | Mid-market | 8 |
| Partner referral | 4 | | SMB | 24 |
| Webinar | 24 | | Existing account | 4 |
| Content download | 48 | | | |
| Newsletter | 72 | | | |

Caps apply to engaged intent only. Content and newsletter leads
keep their intent hours whatever the segment, because an enterprise
newsletter signup on a 2 business hour clock manufactures breaches
nobody staffed for.

Business hours are Monday to Friday, 09:00 to 17:00 on the owner
local clock, in real IANA timezones with regional holidays, so DST
shifts the UTC due time the way the owner experiences it. A weekend
demo request starts its clock Monday at opening, not Saturday.
Escalation states run on the same clock: ON_TRACK under 75 percent
elapsed, AT_RISK at 75 percent or more (notify owner and backup),
BREACHED at due time (manager queue, reassign to the named backup
if they are in, stay with the manager queue if they are out).

Priority score runs alongside the clock for queue ordering: intent
points plus segment points, plus 15 for an existing account and 10
for cohesion, capped at 100.

## Commercial layer, with the honesty rules attached

commercial.py simulates first touch from assumptions.json: lognormal
response around a priority median, slowed by owner load that day,
adjusted by seniority, penalised in the manager queue, with a stated
untouched share that stays in every denominator. Expected meetings
decay per wall-clock hour, because the prospect experiences the
weekend even when the SLA clock does not. Modelled leakage is
reported low, base and high, rounded hard, with decay sensitivity:
half decay gives $340,000 base leakage on the seed 42 run, double
decay gives $1,000,000. Sensitivity covers the base run; policy and
hiring rankings are not retested at other decay rates. These figures size
the value of faster first touch under stated assumptions. They are
not revenue anyone lost, and the report says so wherever a number
could be screenshotted out of context.

The capacity what-if ranks one extra owner per enterprise and
mid-market pool on manager queue reduction and expected meetings.
Across 5 seeds, enterprise EMEA and AMER buy the largest queue
reduction (mean minus 4.2 and minus 4.0 escalations per 20 days)
and none of the options moves expected meetings much, because
overflow and the manager queue already catch most leads. Read it
as queue relief per hire, not a revenue case. Capacity money
follows the queue, not the org chart. The stressed scenario (1.6x
volume, 1.8x absence, 3,840 leads) shows where failure surfaces
first: 306 manager queue escalations against 24 in the base run.

## Bring your own CRM export

The simulation shows what decisions would be worth if the
assumptions held. The diagnostic shows what actually happened in
your queue:

```bash
python3 analyse_export.py your_export.csv --out report.md
```

Expected columns: lead_id, created_at, first_touch_at, owner,
source, segment, region, domain. Blank first_touch_at counts as
untouched and stays in the denominator. Output is observed SLA
attainment, median and P90 speed to lead in business and wall-clock
hours, untouched share, no-owner count and owner load, by source
and segment. No modelled leakage, no assumed conversion rates. The
synthetic export in data/ demos it and cross-checks against the
simulation.

## Curated fixture

dummy_leads.csv holds 36 leads covering the curated rules:
all nine curated pools, all six intent sources, existing accounts
including a subdomain, cohesion, exact duplicate, personal high
intent to review, disposable, competitor, invalid email, enrichment
fills, unknown territory (mid-market LATAM, deliberate in the
curated org), evening and weekend submissions. Result: 29 routed,
7 failed closed (3 suppression, 1 manual review, 1 duplicate merge,
2 unrouted), 3 fallback assignments from the one owner marked out
of office. run-log.md, run-log.csv and audit-trail.json are the
generated outputs, including the escalation snapshot at
2026-12-21 09:30 UTC on the stated assumption that nobody has
touched anything: 6 ON_TRACK, 3 AT_RISK, 20 BREACHED. That snapshot
shows what the queue looks like if first touch does not happen. It
is not a performance claim.

## Tests

79 tests, standard library unittest, CI on Python 3.11 to 3.13.
Beyond rule-by-rule coverage, the invariants that matter at scale:
every lead has exactly one outcome with an owner or a queue plus
reason and next step; pool and overflow assignments never exceed
the ceiling of weighted daily capacity; no assignment lands on an absent owner;
the generator and the commercial scenario are deterministic by
seed; replay changes no load; policy comparison is paired and
ranged; leakage is ranged and rounded; untouched leads stay in
denominators. Each version 3 fix has a test that fails if the rule
is removed.

## Limits, and what production would need

- All data is synthetic. Owners, pools, capacities, holidays,
  generator rates and commercial assumptions are illustrative.
  Nothing here is evidence of routing performance at volume.
- Account matching is registrable domain with a small multi-label
  suffix list, inside one run. Production needs CRM matching on
  contact, company and account, the full public suffix list, and
  merge rules that survive re-runs and source-system retries.
- Enrichment is two lookup tables. Production calls a provider,
  stores source and confidence per filled field, and puts a hold
  timeout on the unrouted and manual review queues.
- Capacity is a daily count weighted by ramp. Production weights
  by priority and open pipeline over a rolling window, and feeds
  absence from leave calendars instead of configured windows.
- Escalation is evaluated on demand. Production schedules the
  AT_RISK notification and BREACHED reassignment, and records
  first touch so touched leads leave the escalation set.
- The commercial model is only as good as assumptions.json. The
  fix is not better guessing, it is analyse_export.py on real
  timestamps, then calibrating the assumptions to observed
  response and conversion.

Production mapping to HubSpot: the precedence order becomes workflow
enrollment criteria and if/then branches in the same sequence,
suppression first, review queues as explicit branches rather than
defaults. Segment, region, enrichment origin, assignment type,
fallback flag, priority score, SLA due and audit ID become contact
and company properties written by the workflow, so every routing
decision is visible on the record. Pools map to owner assignment
with rotation inside a team; weighted daily capacity, business
hours arithmetic across owner timezones, whole-pool availability
and repeat-intent reopening stay in a small service or custom coded
workflow action that writes the decision back, which is exactly the
logic tested here. The unrouted, suppression, merge and review
queues become lists with a weekly audit of fail reasons.

## What this demonstrates

Decision logic and commercial judgement, tested: a written
precedence order with suppression first and a review path for hot
leads, repeat intent that reopens instead of merging, continuity
that beats completeness, daily weighted capacity with overflow
before escalation, owner-clock SLAs in real timezones, a paired
policy comparison that names its own break-even, and a diagnostic
that runs the same metrics on a real export. It does not
demonstrate client results, and it does not claim to.
