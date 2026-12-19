# Inbound routing table

A dummy inbound lead routing artefact in Python, version 2. All leads, companies, owners, queues and domains are dummy and labelled dummy. Built to test routing logic before writing about it. It is not a client system and it is not real inbound volume.

36 dummy leads in `dummy_leads.csv` are routed by a stateful `Router` class in `router.py`. The run writes three outputs: `run-log.csv` with one row per lead, `run-log.md` with the readable log, and `audit-trail.json` with the summary, fairness report, escalation snapshot and every rule evaluation.

## The problem

Inbound routing fails in boring ways. A lead lands with no owner. Two reps work the same person. An existing account gets a cold territory assignment. A personal email gets routed as if the company were known. The named owner is on leave and the lead sits in a queue nobody watches. A demo request that arrives on Saturday gets a due time on Saturday, so it is already breached when the owner starts work on Monday.

Outbound reply routing does not solve any of this. Inbound needs its own table, written and tested before the first lead arrives, with a precedence order, an owner pool, a fallback, a clock that runs on the owner local business hours, and a plain failure reason for every row that cannot be routed honestly.

## Precedence order

Every lead is evaluated in this order, highest first. The first rule that decides the lead stops the rest, and every rule evaluated is written to the audit trail.

| # | Rule | Result |
|---|------|--------|
| 1 | Suppression: invalid email format, personal domain (gmail and similar), disposable domain, competitor domain | FAIL to the suppression queue, before any matching |
| 2 | Exact duplicate email already seen in the run | FAIL to the merge queue, merge into the first record, no second task |
| 3 | Enrichment: missing segment filled from employee count bands (smb under 50, mid-market 50 to 999, enterprise 1000 plus), missing region filled from the country map | Filled values are labelled `enriched_employee_count` or `enriched_country` in the output. Still missing after enrichment fails closed to the unrouted queue |
| 4 | Existing account match on registrable domain, subdomains included, so `eu.existingco.invalid` matches `existingco.invalid` | Routed to the named account owner, beats territory |
| 5 | Account cohesion: second contact from a registrable domain already routed in this run | Routed to the first owner for that domain, not a fresh territory pick |
| 6 | Territory pool by segment plus region | Routed to the least loaded available owner in the pool |
| 7 | Segment plus region with no pool, for example mid-market plus LATAM | FAIL to the unrouted queue, add a territory rule, never guess an owner |

Two precedence details are deliberate. Suppression runs before existing account matching, so a personal email cannot claim an account through the domain column. The email domain is authoritative, and a domain column that disagrees with it is logged as a mismatch in the audit trail. An email is recorded as seen once suppression has passed, so a second exact copy merges into the first record even if the first copy later failed enrichment or territory.

## Owner clock

The SLA is an owner clock, not a wall clock. Intent sets the hours, segment caps them, and existing accounts get a tighter cap again. The effective value is the smallest of the three that apply.

| Intent source | Intent hours |
|---|---|
| Demo request | 2 |
| Pricing page | 4 |
| Partner referral | 4 |
| Webinar | 24 |
| Content download | 48 |
| Newsletter | 72 |

| Cap | Business hours |
|---|---|
| Enterprise segment cap | 2 |
| Mid-market segment cap | 8 |
| SMB segment cap | 24 |
| Existing account cap | 4 |

So an enterprise newsletter lead gets 2 business hours, an SMB demo request gets 2, a mid-market webinar lead gets 8, and an existing account webinar lead from an SMB segment gets 4 instead of 24.

Business hours are Monday to Friday, 09:00 to 17:00 on the owner local clock. Each dummy owner carries a fixed UTC offset by region: EMEA UTC+1, AMER UTC-5, APAC UTC+9. A submission in the evening or at the weekend starts the clock at the next business opening. `add_business_hours` computes the due time and `business_hours_between` measures elapsed owner clock time, which is what the escalation check uses. Both are pure functions and are tested directly.

Priority score runs alongside the clock for queue ordering: intent points (demo 50, pricing and partner 40, webinar 25, content 15, newsletter 5) plus segment points (enterprise 30, mid-market 20, smb 10), plus 15 for an existing account and 10 for account cohesion, capped at 100.

## Pools, fallback and fairness

There are nine dummy pools, one per segment plus region pair (enterprise, mid-market and smb across EMEA, AMER and APAC), with two named owners per pool. Each owner has a capacity cap (enterprise 3, mid-market 4, smb 5 in the dummy run), a named backup (the pool partner, or the other account owner for account owners), and an out of office flag.

Assignment inside a pool is round robin by fairness, not by rotation counter: the least loaded available owner wins, and pool order breaks ties. Owners who are out of office or at capacity are skipped. An assignment made while a pool partner is unavailable is labelled `territory_fallback` with the reason named. If the whole pool is unavailable, the lead escalates to the manager queue as a routed row with assignment type `manager_escalation`, so it still has an owner, a clock and a next step instead of failing silently.

In the dummy run, EMEA Enterprise Owner 1 (dummy) is out of office, so all three enterprise EMEA leads fall back to the pool partner, who ends at load 3 against capacity 3. Every other pool finishes with a load spread of at most 1, which the fairness report in `audit-trail.json` and `run-log.md` shows pool by pool. Existing account and cohesion assignments bypass pool capacity by design, because splitting an account across owners is the failure being avoided, but they still count toward owner load in the fairness report. If a continuity owner is out of office, the named backup covers and the row says so.

## Escalation

`evaluate_escalations(rows, router, at)` checks every routed lead at a given instant, assuming no first touch has been recorded:

| State | Condition on the owner clock | Action |
|---|---|---|
| ON_TRACK | Under 75 percent of the SLA elapsed | Monitor |
| AT_RISK | 75 percent or more elapsed, not yet due | Notify the owner and the named backup |
| BREACHED | At or past the SLA due time | Escalate to the manager queue and reassign to the named backup, or stay with the manager queue when the backup is out of office |

The generated outputs carry a dummy escalation snapshot at 2026-12-21 09:30 UTC, the Monday after the dummy submissions, on the stated assumption that nobody has touched anything. It reads 2 ON_TRACK, 2 AT_RISK and 25 BREACHED. That is the point of the snapshot: it shows what the queue looks like if first touch does not happen, including the weekend demo request sitting at exactly 75 percent elapsed on Monday morning.

## Duplicate matching

Three different duplicate shapes are handled three different ways, and the dummy data contains all three:

1. Exact duplicate email (L23 repeats the L01 email): merge fail. No second task is created, and the reason names the first record.
2. Duplicate account, second contact (L22 is a second person at the L07 company domain): account cohesion. The lead routes, but to the first owner, with a cohesion priority boost.
3. Existing account domain, including a subdomain (L19 exact, L20 from `eu.existingco.invalid`): existing account precedence to the named account owner.

Matching uses the registrable domain, the last two labels of the email domain. That is a dummy simplification. It does not handle public suffixes such as co.uk, and production matching would need a proper public suffix list plus CRM contact and company matching.

## Audit trail

Every rule evaluation is logged, in precedence order, with the outcome and a plain detail line. Each row also gets a deterministic audit ID, a hash of the lead identity and its outcome, so the same run always produces the same IDs and any output row can be traced back to its evaluations. `audit-trail.json` contains four things: the run summary, the fairness report with per pool and per owner loads, the escalation snapshot with a state, percentage elapsed, action and reassignment per routed lead, and the full audit entries list. The dummy run produces 501 audit entries across 36 leads.

## Worked example, real output from the run

Run result: 36 dummy leads in, 29 routed, 7 failed closed. Of the routed rows, 3 are existing account assignments, 1 is account cohesion and 3 are fallback assignments. The 7 fails are 4 suppression, 1 duplicate merge and 2 unrouted. Lines below are copied from the generated `run-log.md`.

Fallback, because the pool partner is out of office:

> L01 AlphaCo Demo (enterprise, EMEA, demo request, priority 80): **ROUTED** to EMEA Enterprise Owner 2 (dummy) (territory_fallback), backup EMEA Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-14 11:30 UTC. Territory rule enterprise plus EMEA, fallback to pool partner because EMEA Enterprise Owner 1 (dummy) out of office. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-35a5b9405018.

Existing account match from a subdomain, highest priority in the run:

> L20 ExistingCo Demo (enterprise, AMER, demo request, priority 95): **ROUTED** to Account Owner E (dummy) (existing_account), backup Account Owner F (dummy), SLA 2 business hours due 2026-12-16 16:00 UTC. Existing account match on registrable domain beats territory rule. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-9f94768e002e.

Account cohesion for a second contact:

> L22 GolfCo Demo (mid-market, EMEA, partner referral, priority 70): **ROUTED** to EMEA Mid-Market Owner 1 (dummy) (account_cohesion), backup EMEA Mid-Market Owner 2 (dummy), SLA 4 business hours due 2026-12-17 15:00 UTC. Second contact from golfco.invalid, account cohesion keeps the first owner from L07. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-c9e4c3c81020.

Weekend submission, clock starts Monday morning on the owner clock:

> L36 WeekendCo Demo (enterprise, EMEA, demo request, priority 80): **ROUTED** to EMEA Enterprise Owner 2 (dummy) (territory_fallback), backup EMEA Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-21 10:00 UTC. Territory rule enterprise plus EMEA, fallback to pool partner because EMEA Enterprise Owner 1 (dummy) out of office. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-c863eee277d6.

Fail closed when enrichment cannot fill the gaps:

> L34 Unfillable Demo ((missing), (missing), demo request, priority 50): **FAIL** to Unrouted queue (dummy). Missing segment and region after enrichment, no owner can be assigned honestly. Next: Hold in unrouted queue, enrich segment and region, then re-run. Audit AUD-f54f2e5280a3.

## Run it

```bash
python3 router.py                # writes run-log.csv, run-log.md, audit-trail.json
python3 -m unittest discover -v  # 52 tests
```

Python 3 standard library only. Sample data: `dummy_leads.csv`, 36 dummy leads covering all nine pools, all six intent sources, existing accounts, cohesion, duplicates, suppression cases, enrichment fills, an unknown territory, and evening and weekend submissions.

## What this proves

That an inbound routing table can be designed and tested before it touches a CRM: a written precedence order with suppression first, enrichment fills that are labelled rather than silent, existing account and cohesion rules that stop account splitting, pool fairness with capacity and out of office fallback, a manager queue for a whole pool down, owner clock SLAs in business hours, escalation states with named backup reassignment, and an audit entry for every rule evaluation. Each of those behaviours has a test that fails if the rule is removed.

## Limits, and what production would need

- All data is dummy. Owners, pools, capacities, offsets and the country map are illustrative, and the escalation snapshot assumes no first touch. Nothing here is evidence of routing at volume.
- Owner clocks use fixed UTC offsets. Production needs real timezones with daylight saving, public holidays per owner, and leave calendars feeding the out of office flag instead of a hard coded name.
- Duplicate and account matching is registrable domain only, inside one run. Production needs CRM matching on contact email, company domain and account, a public suffix list, merge rules that survive re-runs, and a decision on what happens when the first record was itself suppressed.
- Enrichment here is two lookup tables, employee count bands and a country map. Production would call an enrichment provider, store the source and confidence of every filled field, and put a hold timeout on the unrouted queue so leads cannot sit forever.
- Capacity is a simple count per run. Production needs capacity over a rolling window, weighted by priority score and open pipeline, plus a fairness check that includes existing book load.
- Escalation is evaluated at one instant on demand. Production needs a scheduled check that fires the AT_RISK notification and the BREACHED reassignment, and records first touch so touched leads leave the escalation set.

Production mapping to HubSpot: the precedence order becomes workflow enrollment criteria and if/then branches in the same sequence, suppression first. Pools map to HubSpot owner assignment with rotation inside a team, with the fallback and manager queue as explicit branches rather than defaults. Segment, region, enrichment origin, assignment type, fallback flag, priority score, SLA due and audit ID become contact and company properties written by the workflow, so every routing decision is visible on the record. The owner clock maps to a calculated SLA due property plus a task due date, and the escalation states map to workflow delays and notifications at 75 percent and at breach, reassigning to the backup owner property. The unrouted, suppression and merge queues become lists and views with a weekly audit of fail reasons. The part HubSpot workflows handle badly, business hours arithmetic across owner timezones and whole pool availability, stays in a small service or custom coded workflow action that writes the decision back, which is exactly the logic tested here.
