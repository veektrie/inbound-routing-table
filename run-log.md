# Inbound routing dummy artefact: run log

All leads, companies, owners and domains are dummy. Built 16 December 2026 to test routing logic before writing, not a client system and not real inbound volume.

## Rules tested
1. Existing account owner beats territory.
2. Territory is segment plus region. No segment or no region means no owner.
3. Personal email domain cannot be matched to a company, so it fails closed.
4. Duplicate email merges into the first record. No second task.
5. Every routed lead gets an owner, an SLA clock, and a next step. Every failed lead gets a fallback queue and a plain reason.

## Result
- Leads in: 10
- Routed: 6
- Failed closed: 4 (duplicate, missing fields, personal domain)

## Log

- L01 ExampleCo Demo (mid-market, EMEA, demo request): **ROUTED** to Owner A (dummy), SLA due 2026-12-16 18:30 UTC. Territory rule: mid-market + EMEA. Next: Owner contacts within 4h, log first touch.
- L02 Sample Inc Demo (enterprise, AMER, demo request): **ROUTED** to Owner D (dummy), SLA due 2026-12-16 16:30 UTC. Territory rule: enterprise + AMER. Next: Owner contacts within 2h, log first touch.
- L03 ExistingCo Demo (smb, EMEA, webinar): **ROUTED** to Account owner E (dummy), SLA due 2026-12-16 18:30 UTC. Existing account match beats territory rule. Next: Owner contacts within 4h, log first touch.
- L04 NoRegion Demo (mid-market, (missing), pricing page): **FAIL**. Missing segment or region, no owner can be assigned honestly. Next: Hold in unrouted queue, enrich segment and region, then re-run.
- L05 ExampleCo Demo (mid-market, EMEA, demo request): **FAIL**. Duplicate email already routed in this run. Next: Merge into first record, do not create a second task.
- L06 Personal Demo (enterprise, EMEA, demo request): **FAIL**. Personal email domain, company cannot be matched. Next: Ask for work email or enrich company domain before routing.
- L07 SmallCo Demo (smb, AMER, content download): **ROUTED** to Pooled queue (dummy), SLA due 2026-12-17 14:30 UTC. Territory rule: smb + AMER. Next: Owner contacts within 24h, log first touch.
- L08 NoSegment Demo ((missing), EMEA, demo request): **FAIL**. Missing segment or region, no owner can be assigned honestly. Next: Hold in unrouted queue, enrich segment and region, then re-run.
- L09 MidCo Demo (mid-market, AMER, partner referral): **ROUTED** to Owner B (dummy), SLA due 2026-12-16 18:30 UTC. Territory rule: mid-market + AMER. Next: Owner contacts within 4h, log first touch.
- L10 EntCo Demo (enterprise, EMEA, demo request): **ROUTED** to Owner C (dummy), SLA due 2026-12-16 16:30 UTC. Territory rule: enterprise + EMEA. Next: Owner contacts within 2h, log first touch.

## What this proves and what it does not
It proves the table can be tested: owner, clock, fallback and failure reasons exist before any lead arrives. It does not prove Victory has run inbound routing at volume, and the article must say dummy artefact, labelled, until real proof exists.
