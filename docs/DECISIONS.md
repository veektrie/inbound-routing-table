# Decision log

Routing tables fail in boring ways, so the decisions are written
down with the tradeoff each one accepts. Newest first.

## Version 3

1. Hot repeat intent reopens, it does not merge. Version 2 merged
   every repeat email, so a newsletter signup who later requested a
   demo got no task and no SLA. Now equal or lower intent merges,
   higher intent routes back to the original owner with a fresh
   clock. Tradeoff: one extra task for the hottest leads in the
   queue. Worth it.
2. Personal email is a review path at high intent, suppression at
   low intent. A demo request from Gmail is a person hiding their
   company, not a bad lead. Tradeoff: a manual review queue that
   needs an owner and its own 4 business hour standard.
3. Continuity beats completeness. Existing account and cohesion
   matches route before the missing-field check, because a known
   customer with no segment still has a named owner. Segment and
   region are only required for territory routing.
4. Backup cover is checked, not assumed. If the named owner and the
   named backup are both out, the manager queue owns the lead.
   Naming an absent backup as cover is how hot leads die quietly.
5. Capacity is per business day, weighted by ramp. Version 2
   capacity was a lifetime count, so every pool eventually filled
   forever. Selection uses total weighted load share, because
   selecting on the daily count hands the first lead every morning
   to the same owner.
6. Overflow before manager. A whole pool unavailable spills to a
   segment overflow pool on the overflow owner clock, then to the
   manager queue. The manager queue is a routed state with a clock,
   never a silent fail.
7. Weighted fairness is the default policy. In the paired policy
   comparison, senior first only wins while the assumed seniority
   uplift holds; with the uplift off it ties fairness on meetings
   and load equity, with slightly better high-intent SLA. Fairness
   is the default as a judgement call about concentration risk and
   rep development, not because the table forces it.
   Recommendation: fairness by default, senior first only with
   evidence from your own CRM.
8. Idempotent replay by lead_id. Same payload returns the original
   decision with no load change, changed payload raises a conflict.
   Webhook retries should not double-assign.
9. Real timezones and regional holidays on the owner clock, with
   DST tested. Fixed UTC offsets drift twice a year.
10. Registrable domain handles multi-label suffixes, so acme.co.uk
    and other.co.uk are different accounts. Production still needs
    the full public suffix list.

## Version 2 (kept)

- Suppression before matching, email domain authoritative over the
  domain column, mismatches logged.
- Enrichment fills are labelled with their origin, never silent.
- Unknown territory fails closed. No owner is ever guessed.
- Continuity assignments bypass pool capacity but count toward
  load, because splitting an account is the failure being avoided.
- Every rule evaluation is written to the audit trail with a
  deterministic audit ID per lead.

## Open decisions for a real deployment

11. Segment SLA caps apply to engaged intent only. Content and
    newsletter leads keep their intent hours, because an enterprise
    newsletter signup on a 2 business hour clock manufactures
    breaches nobody staffed for.
- Enterprise high-intent SLA cap of 2 business hours against
  current staffing: more capacity, longer cap, or accept and price
  the breach rate.
- Manual review queue ownership and its own SLA.
- Whether senior owners convert high-intent leads better in your
  data. Run analyse_export.py on a real export before switching
  policy.
- Hold timeout on the unrouted queue so enrichment failures cannot
  sit forever.
