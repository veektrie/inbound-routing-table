# Inbound routing synthetic artefact: curated run log

All leads, companies, owners, queues and domains in this artefact are synthetic. Built to test routing logic and commercial tradeoffs, not a client system and not real inbound volume.

## Result
- Leads in: 36
- Routed: 29
- Failed closed: 7
- Existing account assignments: 3
- Account cohesion assignments: 1
- Repeat intent reopenings: 0
- Overflow assignments: 0
- Fallback assignments: 3
- Manager queue escalations at routing: 0
- Suppression fails: 3
- Manual review fails: 1
- Duplicate merges: 1
- Unrouted fails: 2

## Precedence order tested
1. Validation and idempotent replay by lead_id.
2. Suppression: invalid email, disposable domain, competitor domain. Personal high intent and role inboxes go to manual review, not the bin.
3. Duplicate email merges at equal or lower intent. Higher intent reopens to the original owner with a fresh SLA.
4. Existing account match on registrable domain, subdomains included, then account cohesion. Continuity does not need segment or region. Owner and backup both out escalates to the manager queue.
5. Enrichment: segment from employee count bands, region from the country map. Still missing fails closed for territory.
6. Territory pool by segment plus region, weighted daily capacity, out of office owners skipped, overflow pool before manager escalation.
7. Unknown territory fails closed. No owner is guessed.

## Fairness report (synthetic owner loads)

| Pool | Owner loads | Spread |
|---|---|---|
| enterprise|AMER | AMER Enterprise Owner 1 (dummy): 2, AMER Enterprise Owner 2 (dummy): 1 | 1 |
| enterprise|APAC | APAC Enterprise Owner 1 (dummy): 2, APAC Enterprise Owner 2 (dummy): 1 | 1 |
| enterprise|EMEA | EMEA Enterprise Owner 1 (dummy): 0, EMEA Enterprise Owner 2 (dummy): 3 | 3 |
| mid-market|AMER | AMER Mid-Market Owner 1 (dummy): 2, AMER Mid-Market Owner 2 (dummy): 1 | 1 |
| mid-market|APAC | APAC Mid-Market Owner 1 (dummy): 1, APAC Mid-Market Owner 2 (dummy): 1 | 0 |
| mid-market|EMEA | EMEA Mid-Market Owner 1 (dummy): 3, EMEA Mid-Market Owner 2 (dummy): 1 | 2 |
| smb|AMER | AMER SMB Owner 1 (dummy): 1, AMER SMB Owner 2 (dummy): 1 | 0 |
| smb|APAC | APAC SMB Owner 1 (dummy): 2, APAC SMB Owner 2 (dummy): 1 | 1 |
| smb|EMEA | EMEA SMB Owner 1 (dummy): 2, EMEA SMB Owner 2 (dummy): 1 | 1 |

EMEA Enterprise Owner 1 (dummy) is out of office in this curated run, so that pool shows fallback load on the pool partner. Capacity is per business day; see the scale report for utilisation across 2,400 synthetic leads.

## Escalation snapshot

Synthetic snapshot at 2026-12-21 09:30 UTC. Synthetic snapshot. No first touch is recorded for any routed lead, so every owner clock is still running.
- ON_TRACK: 6
- AT_RISK: 3
- BREACHED: 20

Breached leads escalate to the manager queue and reassign to the named backup, or stay with the manager queue when the backup is out of office. Full per lead detail is in audit-trail.json.

## Log

- L01 AlphaCo Demo (enterprise, EMEA, demo request, priority 80): **ROUTED** to EMEA Enterprise Owner 2 (dummy) (territory_fallback), backup EMEA Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-14 11:30 UTC. Territory rule enterprise plus EMEA, fallback to pool partner because EMEA Enterprise Owner 1 (dummy) out of office. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-35a5b9405018.
- L07 GolfCo Demo (mid-market, EMEA, demo request, priority 70): **ROUTED** to EMEA Mid-Market Owner 1 (dummy) (territory), backup EMEA Mid-Market Owner 2 (dummy), SLA 2 business hours due 2026-12-14 12:00 UTC. Territory rule: mid-market plus EMEA, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-ea03e7426b7d.
- L02 BravoCo Demo (enterprise, EMEA, pricing page, priority 70): **ROUTED** to EMEA Enterprise Owner 2 (dummy) (territory_fallback), backup EMEA Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-14 13:00 UTC. Territory rule enterprise plus EMEA, fallback to pool partner because EMEA Enterprise Owner 1 (dummy) out of office. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-01ad54a5373a.
- L13 MikeCo Demo (smb, EMEA, content download, priority 25): **ROUTED** to EMEA SMB Owner 1 (dummy) (territory), backup EMEA SMB Owner 2 (dummy), SLA 48 business hours due 2026-12-22 12:00 UTC. Territory rule: smb plus EMEA, least weighted load share. Next: Owner contacts within 48 business hours, log first touch. Audit AUD-cc6e870bfa38.
- L03 CharlieCo Demo (enterprise, AMER, demo request, priority 80): **ROUTED** to AMER Enterprise Owner 1 (dummy) (territory), backup AMER Enterprise Owner 2 (dummy), SLA 2 business hours due 2026-12-14 17:00 UTC. Territory rule: enterprise plus AMER, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-c51d1e98db7a.
- L09 IndiaCo Demo (mid-market, AMER, demo request, priority 70): **ROUTED** to AMER Mid-Market Owner 1 (dummy) (territory), backup AMER Mid-Market Owner 2 (dummy), SLA 2 business hours due 2026-12-14 18:30 UTC. Territory rule: mid-market plus AMER, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-ffeb55820015.
- L15 OscarCo Demo (smb, AMER, demo request, priority 60): **ROUTED** to AMER SMB Owner 1 (dummy) (territory), backup AMER SMB Owner 2 (dummy), SLA 2 business hours due 2026-12-14 19:00 UTC. Territory rule: smb plus AMER, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-0295abc719c6.
- L05 EchoCo Demo (enterprise, APAC, demo request, priority 80): **ROUTED** to APAC Enterprise Owner 1 (dummy) (territory), backup APAC Enterprise Owner 2 (dummy), SLA 2 business hours due 2026-12-15 03:00 UTC. Territory rule: enterprise plus APAC, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-7a0a8f16858d.
- L08 HotelCo Demo (mid-market, EMEA, pricing page, priority 60): **ROUTED** to EMEA Mid-Market Owner 2 (dummy) (territory), backup EMEA Mid-Market Owner 1 (dummy), SLA 4 business hours due 2026-12-15 14:30 UTC. Territory rule: mid-market plus EMEA, least weighted load share. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-f1480ba6766c.
- L04 DeltaCo Demo (enterprise, AMER, partner referral, priority 70): **ROUTED** to AMER Enterprise Owner 2 (dummy) (territory), backup AMER Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-15 18:00 UTC. Territory rule: enterprise plus AMER, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-c5b385c72d47.
- L10 JuliettCo Demo (mid-market, AMER, webinar, priority 45): **ROUTED** to AMER Mid-Market Owner 2 (dummy) (territory), backup AMER Mid-Market Owner 1 (dummy), SLA 8 business hours due 2026-12-16 18:00 UTC. Territory rule: mid-market plus AMER, least weighted load share. Next: Owner contacts within 8 business hours, log first touch. Audit AUD-7651f7b62d1b.
- L14 NovemberCo Demo (smb, EMEA, newsletter, priority 15): **ROUTED** to EMEA SMB Owner 2 (dummy) (territory), backup EMEA SMB Owner 1 (dummy), SLA 72 business hours due 2026-12-29 16:00 UTC. Territory rule: smb plus EMEA, least weighted load share. Next: Owner contacts within 72 business hours, log first touch. Audit AUD-a7dc0db99e84.
- L16 PapaCo Demo (smb, AMER, content download, priority 25): **ROUTED** to AMER SMB Owner 2 (dummy) (territory), backup AMER SMB Owner 1 (dummy), SLA 48 business hours due 2026-12-23 20:00 UTC. Territory rule: smb plus AMER, least weighted load share. Next: Owner contacts within 48 business hours, log first touch. Audit AUD-ea4181349935.
- L17 QuebecCo Demo (smb, APAC, newsletter, priority 15): **ROUTED** to APAC SMB Owner 1 (dummy) (territory), backup APAC SMB Owner 2 (dummy), SLA 72 business hours due 2026-12-29 01:30 UTC. Territory rule: smb plus APAC, least weighted load share. Next: Owner contacts within 72 business hours, log first touch. Audit AUD-bacaa6b895e4.
- L06 FoxtrotCo Demo (enterprise, APAC, webinar, priority 55): **ROUTED** to APAC Enterprise Owner 2 (dummy) (territory), backup APAC Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-16 04:00 UTC. Territory rule: enterprise plus APAC, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-a51342a90a6b.
- L11 KiloCo Demo (mid-market, APAC, pricing page, priority 60): **ROUTED** to APAC Mid-Market Owner 1 (dummy) (territory), backup APAC Mid-Market Owner 2 (dummy), SLA 4 business hours due 2026-12-16 07:00 UTC. Territory rule: mid-market plus APAC, least weighted load share. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-aa8d72782dcc.
- L12 LimaCo Demo (mid-market, APAC, content download, priority 35): **ROUTED** to APAC Mid-Market Owner 2 (dummy) (territory), backup APAC Mid-Market Owner 1 (dummy), SLA 48 business hours due 2026-12-24 04:00 UTC. Territory rule: mid-market plus APAC, least weighted load share. Next: Owner contacts within 48 business hours, log first touch. Audit AUD-e3a46173af88.
- L19 ExistingCo Demo (smb, EMEA, webinar, priority 50): **ROUTED** to Account Owner E (dummy) (existing_account), backup Account Owner F (dummy), SLA 4 business hours due 2026-12-16 14:00 UTC. Existing account match on registrable domain beats territory rule. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-2d8eb3b95429.
- L20 ExistingCo Demo (enterprise, AMER, demo request, priority 95): **ROUTED** to Account Owner E (dummy) (existing_account), backup Account Owner F (dummy), SLA 2 business hours due 2026-12-16 16:00 UTC. Existing account match on registrable domain beats territory rule. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-9f94768e002e.
- L21 AccountCo Demo (mid-market, APAC, pricing page, priority 75): **ROUTED** to Account Owner F (dummy) (existing_account), backup Account Owner E (dummy), SLA 4 business hours due 2026-12-17 07:30 UTC. Existing account match on registrable domain beats territory rule. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-fb47e4894753.
- L18 RomeoCo Demo (smb, APAC, webinar, priority 35): **ROUTED** to APAC SMB Owner 2 (dummy) (territory), backup APAC SMB Owner 1 (dummy), SLA 24 business hours due 2026-12-22 05:00 UTC. Territory rule: smb plus APAC, least weighted load share. Next: Owner contacts within 24 business hours, log first touch. Audit AUD-aeada7b32aed.
- L28 SierraCo Demo (smb, EMEA, content download, priority 25): **ROUTED** to EMEA SMB Owner 1 (dummy) (territory), backup EMEA SMB Owner 2 (dummy), SLA 48 business hours due 2026-12-28 09:00 UTC. Territory rule: smb plus EMEA, least weighted load share. Next: Owner contacts within 48 business hours, log first touch. Audit AUD-f08658b33bb3.
- L31 VictorCo Demo (mid-market, EMEA, webinar, priority 45): **ROUTED** to EMEA Mid-Market Owner 1 (dummy) (territory), backup EMEA Mid-Market Owner 2 (dummy), SLA 8 business hours due 2026-12-18 10:30 UTC. Territory rule: mid-market plus EMEA, least weighted load share. Next: Owner contacts within 8 business hours, log first touch. Audit AUD-f974abffb30b.
- L22 GolfCo Demo (mid-market, EMEA, partner referral, priority 70): **ROUTED** to EMEA Mid-Market Owner 1 (dummy) (account_cohesion), backup EMEA Mid-Market Owner 2 (dummy), SLA 4 business hours due 2026-12-17 15:00 UTC. Second contact from golfco.invalid, account cohesion keeps the first owner from L07. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-c9e4c3c81020.
- L23 AlphaCo Demo (enterprise, EMEA, demo request, priority 80): **FAIL** to Merge queue (dummy). Duplicate email already seen on L01, merge into the first record. Next: Merge into the first record, do not create a second task. Audit AUD-e4f7d8283785.
- L24 Personal Demo (enterprise, EMEA, demo request, priority 80): **FAIL** to Manual review queue (dummy). Personal email with high intent, company cannot be matched automatically. Next: Manual review within 4 business hours: identify the company, ask for a work email, then route. Audit AUD-d9e222268bcc.
- L25 Disposable Demo (mid-market, AMER, demo request, priority 70): **FAIL** to Suppression queue (dummy). Disposable email domain, lead is suppressed. Next: Hold in suppression queue, ask for a work email, then re-run. Audit AUD-e8b5d709962e.
- L26 Competitor Demo (mid-market, EMEA, pricing page, priority 60): **FAIL** to Suppression queue (dummy). Competitor email domain, lead is suppressed. Next: Hold in suppression queue, do not route to a territory owner. Audit AUD-48cbd6b00864.
- L27 BrokenCo Demo (smb, EMEA, content download, priority 25): **FAIL** to Suppression queue (dummy). Invalid email format, lead cannot be contacted or matched. Next: Hold in suppression queue, fix the email address, then re-run. Audit AUD-c84d43a2635c.
- L29 TangoCo Demo (mid-market, AMER, pricing page, priority 60): **ROUTED** to AMER Mid-Market Owner 1 (dummy) (territory), backup AMER Mid-Market Owner 2 (dummy), SLA 4 business hours due 2026-12-17 21:00 UTC. Territory rule: mid-market plus AMER, least weighted load share. Next: Owner contacts within 4 business hours, log first touch. Audit AUD-caa3a7cac8fc.
- L32 WhiskeyCo Demo (enterprise, AMER, demo request, priority 80): **ROUTED** to AMER Enterprise Owner 1 (dummy) (territory), backup AMER Enterprise Owner 2 (dummy), SLA 2 business hours due 2026-12-17 20:30 UTC. Territory rule: enterprise plus AMER, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-e51eecafaf6f.
- L30 UniformCo Demo (enterprise, APAC, demo request, priority 80): **ROUTED** to APAC Enterprise Owner 1 (dummy) (territory), backup APAC Enterprise Owner 2 (dummy), SLA 2 business hours due 2026-12-18 03:00 UTC. Territory rule: enterprise plus APAC, least weighted load share. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-1a024f63187d.
- L33 XrayCo Demo (smb, APAC, newsletter, priority 15): **ROUTED** to APAC SMB Owner 1 (dummy) (territory), backup APAC SMB Owner 2 (dummy), SLA 72 business hours due 2026-12-31 02:00 UTC. Territory rule: smb plus APAC, least weighted load share. Next: Owner contacts within 72 business hours, log first touch. Audit AUD-6a3b3ad97d79.
- L34 Unfillable Demo ((missing), (missing), demo request, priority 50): **FAIL** to Unrouted queue (dummy). Missing segment and region after enrichment, no owner can be assigned honestly. Next: Hold in unrouted queue, enrich segment and region, then re-run. Audit AUD-f54f2e5280a3.
- L35 ZuluCo Demo (mid-market, LATAM, pricing page, priority 60): **FAIL** to Unrouted queue (dummy). No territory rule for mid-market plus LATAM, fail closed instead of guessing an owner. Next: Hold in unrouted queue, add a territory rule for this segment and region, then re-run. Audit AUD-93a40a45819d.
- L36 WeekendCo Demo (enterprise, EMEA, demo request, priority 80): **ROUTED** to EMEA Enterprise Owner 2 (dummy) (territory_fallback), backup EMEA Enterprise Owner 1 (dummy), SLA 2 business hours due 2026-12-21 10:00 UTC. Territory rule enterprise plus EMEA, fallback to pool partner because EMEA Enterprise Owner 1 (dummy) out of office. Next: Owner contacts within 2 business hours, log first touch. Audit AUD-c863eee277d6.

## What this proves and what it does not
It proves the routing table can be tested before it touches a CRM: precedence, suppression with a review path for hot personal leads, repeat intent reopening, enrichment fills, fallback, daily capacity, owner clocks in real timezones, escalation states and an audit entry for every rule evaluation. It does not prove inbound routing has been run at volume. The data is synthetic and labelled synthetic until real proof exists.
