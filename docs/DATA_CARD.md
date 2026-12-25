# Data card: synthetic inbound routing data

All data in this repo is synthetic and labelled synthetic. Company
domains use .invalid. No client data, no scraped data, no real
people. The generator rates below are author-chosen inputs to a
simulation. They are plausible shapes for a B2B inbound queue, not
sourced benchmarks, and every output rate is a consequence of these
inputs plus assumptions.json. Rates are inputs to the simulation,
not market findings.

## Datasets

| File | Rows | What it is |
|---|---|---|
| dummy_leads.csv | 36 | Curated edge-case fixture, readable by eye. Repeat intent, overflow and manager escalation are covered in tests and the scale run, not this fixture. |
| data/synthetic_leads.csv | 2,400 | Seeded scale set, 20 business days from 2026-11-02, seed 42. |
| data/synthetic_crm_export.csv | 2,098 | Routed subset of the scale set with simulated first-touch timestamps, for the bring-your-own-export diagnostic. |

Regenerate with `python3 synthetic.py` and
`python3 analyse_export.py --make-sample`. Same seed, same bytes.

## Scale org

12 territory pools (enterprise, mid-market, smb across EMEA, AMER,
APAC, LATAM), 53 pool owners, 6 overflow owners, 8 account owners,
40 existing accounts. Pool sizes are uneven (2 to 7) and demand is
skewed, so capacity binds in the tight pools. A simulation where
nothing fills up cannot separate routing policies. Daily capacity:
enterprise 2, mid-market 3, smb 5 leads per owner per business day,
weighted by ramp factor (0.5 ramping, 0.75, 1.0 full). About 55
percent of owners carry a 1 to 5 day out-of-office window inside the
20 days.

## Lead mix inputs

- Segment: smb 45 percent, mid-market 35, enterprise 20.
- Region: AMER 42 percent, EMEA 32, APAC 17, LATAM 9.
- Source: content download 26 percent, newsletter 22, webinar 18,
  pricing page 14, demo request 14, partner referral 6.
- Three campaign burst days at 1.8x volume. 18 percent of
  submissions land in the evening, night or weekend in UTC terms.

## Defect and shape inputs

- Existing account domain 6 percent (a quarter via subdomain).
- Second contact from a known domain 8 percent (account cohesion).
- Duplicate email 3 percent, half at higher intent than first touch
  (repeat intent reopening).
- Personal email 4 percent, disposable 1, competitor 0.5, invalid
  format 0.5, role inbox 2.
- Missing segment 12 percent (employee count present for 80 percent
  of those, so enrichment can fill), missing region 10 percent
  (country present for 85 percent).

## Commercial assumptions

assumptions.json holds every commercial input: response-time
medians by priority, load and seniority effects, untouched share,
meeting rate by source, decay per wall-clock hour, seniority
meeting uplift, pipeline per meeting by segment, low and high
multipliers. None of it is measured. The report shows sensitivity
and the uplift break-even so a reader can see which conclusions
survive changing the inputs and which do not.

## What not to claim from this data

- Do not quote routed, breach or leakage rates as performance.
- Do not call the policy comparison an optimisation result. It
  shows volume, load and modelled meetings under stated inputs.
- Do quote the mechanism: precedence, fail-closed queues, daily
  weighted capacity, overflow before manager escalation, audit
  trail, and the diagnostic that runs the same metrics on a real
  CRM export.
