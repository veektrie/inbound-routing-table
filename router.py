"""Dummy inbound routing artefact, version 2.

All leads, companies, owners and domains are dummy and labelled dummy.
Built to test inbound routing logic before writing about it. It is not a
client system and it is not real inbound volume. Standard library only.

Precedence order, highest first:
1. Suppression: invalid email format, personal domain, disposable domain,
   competitor domain.
2. Exact duplicate email: merge into the first record, no second task.
3. Enrichment: missing segment from employee_count bands, missing region
   from the country map. Still missing after enrichment fails closed.
4. Existing account match on registrable domain, subdomains included.
5. Account cohesion: a second contact from a registrable domain already
   routed in this run keeps the first owner.
6. Territory pool by segment plus region, least loaded available owner
   first, pool order breaks ties. Out of office or at capacity owners are
   skipped and the pool partner covers as a fallback assignment. A whole
   pool unavailable escalates to the manager queue.
7. Unknown territory fails closed. No owner is ever guessed.

Every routed lead gets an owner, a named backup, a priority score and an
owner clock SLA due time in business hours. Every failed lead gets a
queue, a plain reason and a next step. Every rule evaluation is logged
to the audit trail.
"""

import csv
import hashlib
import json
import pathlib
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

BASE_DIR = pathlib.Path(__file__).parent
DUMMY_NOTICE = (
    "All leads, companies, owners, queues and domains in this artefact "
    "are dummy. Built to test routing logic, not a client system and "
    "not real inbound volume."
)

# ---------------------------------------------------------------------------
# Reference tables (dummy)
# ---------------------------------------------------------------------------

SEGMENTS = ("enterprise", "mid-market", "smb")
REGIONS = ("EMEA", "AMER", "APAC")
REGION_UTC_OFFSETS = {"EMEA": 1, "AMER": -5, "APAC": 9}
SEGMENT_CAPACITY = {"enterprise": 3, "mid-market": 4, "smb": 5}
SEGMENT_LABELS = {"enterprise": "Enterprise", "mid-market": "Mid-Market", "smb": "SMB"}

MANAGER_QUEUE = "Manager queue (dummy)"
UNROUTED_QUEUE = "Unrouted queue (dummy)"
SUPPRESSION_QUEUE = "Suppression queue (dummy)"
MERGE_QUEUE = "Merge queue (dummy)"

# One owner is out of office in the dummy run so fallback is exercised.
OUT_OF_OFFICE_OWNERS = {"EMEA Enterprise Owner 1 (dummy)"}

EXISTING_ACCOUNTS = {
    "existingco.invalid": "Account Owner E (dummy)",
    "accountco.invalid": "Account Owner F (dummy)",
}

PERSONAL_DOMAINS = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com"}
DISPOSABLE_DOMAINS = {
    "mailinator.com",
    "guerrillamail.com",
    "10minutemail.com",
    "tempmail.com",
    "throwawaymail.com",
}
COMPETITOR_DOMAINS = {"competitor.invalid"}

COUNTRY_TO_REGION = {
    "DE": "EMEA", "GB": "EMEA", "FR": "EMEA", "ES": "EMEA",
    "IE": "EMEA", "NL": "EMEA", "SE": "EMEA", "IT": "EMEA",
    "US": "AMER", "CA": "AMER", "MX": "AMER",
    "BR": "LATAM", "AR": "LATAM",
    "JP": "APAC", "AU": "APAC", "SG": "APAC", "IN": "APAC",
    "NZ": "APAC", "KR": "APAC",
}

# Owner clock: intent hours, capped by segment, capped again for existing
# accounts. All values are business hours on the owner local clock.
INTENT_SLA_HOURS = {
    "demo request": 2,
    "pricing page": 4,
    "partner referral": 4,
    "webinar": 24,
    "content download": 48,
    "newsletter": 72,
}
DEFAULT_INTENT_SLA_HOURS = 24
SEGMENT_SLA_CAPS = {"enterprise": 2, "mid-market": 8, "smb": 24}
EXISTING_ACCOUNT_SLA_CAP = 4

INTENT_POINTS = {
    "demo request": 50,
    "pricing page": 40,
    "partner referral": 40,
    "webinar": 25,
    "content download": 15,
    "newsletter": 5,
}
DEFAULT_INTENT_POINTS = 10
SEGMENT_POINTS = {"enterprise": 30, "mid-market": 20, "smb": 10}
EXISTING_ACCOUNT_POINTS = 15
COHESION_POINTS = 10

BUSINESS_START_HOUR = 9
BUSINESS_END_HOUR = 17

# Dummy instant for the escalation snapshot in the generated outputs. The
# snapshot assumes no first touch has been recorded for any routed lead.
EVALUATION_AT = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)

ROW_FIELDS = [
    "lead_id", "name", "company", "domain", "email", "segment", "region",
    "segment_origin", "region_origin", "country", "employee_count",
    "source", "submitted_at", "status", "assignment_type", "fallback_used",
    "owner", "backup", "queue", "sla_hours", "sla_due_utc",
    "priority_score", "reason", "next_step", "audit_id",
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class Owner:
    """A dummy owner. utc_offset is hours from UTC on the owner clock."""

    name: str
    utc_offset: int
    capacity: int
    backup: str
    out_of_office: bool = False


def _default_owners():
    owners = {}
    for segment in SEGMENTS:
        for region in REGIONS:
            names = [
                f"{region} {SEGMENT_LABELS[segment]} Owner {n} (dummy)"
                for n in (1, 2)
            ]
            for index, name in enumerate(names):
                owners[name] = Owner(
                    name=name,
                    utc_offset=REGION_UTC_OFFSETS[region],
                    capacity=SEGMENT_CAPACITY[segment],
                    backup=names[1 - index],
                    out_of_office=name in OUT_OF_OFFICE_OWNERS,
                )
    owners["Account Owner E (dummy)"] = Owner(
        name="Account Owner E (dummy)", utc_offset=1, capacity=4,
        backup="Account Owner F (dummy)",
    )
    owners["Account Owner F (dummy)"] = Owner(
        name="Account Owner F (dummy)", utc_offset=9, capacity=4,
        backup="Account Owner E (dummy)",
    )
    owners[MANAGER_QUEUE] = Owner(
        name=MANAGER_QUEUE, utc_offset=0, capacity=999, backup=MANAGER_QUEUE,
    )
    return owners


def _default_pools():
    pools = {}
    for segment in SEGMENTS:
        for region in REGIONS:
            pools[(segment, region)] = [
                f"{region} {SEGMENT_LABELS[segment]} Owner {n} (dummy)"
                for n in (1, 2)
            ]
    return pools


OWNERS = _default_owners()
POOLS = _default_pools()


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------

def load_leads(path=None):
    """Load dummy leads from dummy_leads.csv next to this file."""
    path = pathlib.Path(path) if path else BASE_DIR / "dummy_leads.csv"
    with open(path, newline="", encoding="utf-8") as handle:
        return [
            {key: (value or "").strip() for key, value in row.items()}
            for row in csv.DictReader(handle)
        ]


def parse_submitted_at(value):
    """Parse an ISO timestamp such as 2026-12-14T09:30:00Z to aware UTC."""
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_utc(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def parse_utc_text(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M UTC").replace(
        tzinfo=timezone.utc
    )


def is_valid_email(email):
    return bool(_EMAIL_RE.match((email or "").strip().lower()))


def email_domain(email):
    email = (email or "").strip().lower()
    return email.rsplit("@", 1)[1] if "@" in email else ""


def registrable_domain(domain):
    """Last two labels, so eu.existingco.invalid gives existingco.invalid.

    This is a dummy simplification. It does not handle public suffixes
    such as co.uk, which production matching would need.
    """
    parts = [part for part in (domain or "").strip().lower().split(".") if part]
    if len(parts) <= 2:
        return ".".join(parts)
    return ".".join(parts[-2:])


def parse_employee_count(value):
    try:
        count = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return count if count > 0 else None


def segment_from_employee_count(count):
    """Bands: smb under 50, mid-market 50 to 999, enterprise 1000 plus."""
    if count is None:
        return None
    if count < 50:
        return "smb"
    if count < 1000:
        return "mid-market"
    return "enterprise"


def effective_sla_hours(source, segment, existing_account=False):
    """Intent hours capped by segment, and by the existing account cap."""
    hours = INTENT_SLA_HOURS.get(
        (source or "").strip().lower(), DEFAULT_INTENT_SLA_HOURS
    )
    cap = SEGMENT_SLA_CAPS.get((segment or "").strip().lower())
    if cap is not None:
        hours = min(hours, cap)
    if existing_account:
        hours = min(hours, EXISTING_ACCOUNT_SLA_CAP)
    return hours


def priority_score(source, segment, existing_account=False, cohesion=False):
    """Intent plus segment, plus existing account and cohesion boosts."""
    score = INTENT_POINTS.get(
        (source or "").strip().lower(), DEFAULT_INTENT_POINTS
    )
    score += SEGMENT_POINTS.get((segment or "").strip().lower(), 0)
    if existing_account:
        score += EXISTING_ACCOUNT_POINTS
    if cohesion:
        score += COHESION_POINTS
    return min(score, 100)


def _roll_forward_business(local):
    """Move a naive owner-local datetime to the next business moment."""
    cursor = local
    while True:
        if cursor.weekday() >= 5 or cursor.hour >= BUSINESS_END_HOUR:
            cursor = datetime.combine(
                cursor.date() + timedelta(days=1), time(BUSINESS_START_HOUR)
            )
        elif cursor.hour < BUSINESS_START_HOUR:
            cursor = datetime.combine(cursor.date(), time(BUSINESS_START_HOUR))
        else:
            return cursor


def add_business_hours(start_utc, hours, utc_offset):
    """Add business hours, Mon to Fri 09:00 to 17:00 owner local time.

    Submissions in the evening or at the weekend start the clock at the
    next business opening. Returns an aware UTC datetime.
    """
    start_utc = parse_submitted_at(start_utc)
    if hours <= 0:
        return start_utc
    offset = timedelta(hours=utc_offset)
    cursor = _roll_forward_business(
        (start_utc + offset).replace(tzinfo=None)
    )
    remaining = float(hours)
    while remaining > 0:
        end_of_day = datetime.combine(cursor.date(), time(BUSINESS_END_HOUR))
        available = (end_of_day - cursor).total_seconds() / 3600
        if remaining <= available:
            cursor = cursor + timedelta(hours=remaining)
            remaining = 0
        else:
            remaining -= available
            cursor = _roll_forward_business(
                datetime.combine(
                    cursor.date() + timedelta(days=1),
                    time(BUSINESS_START_HOUR),
                )
            )
    return (cursor - offset).replace(tzinfo=timezone.utc)


def business_hours_between(start_utc, end_utc, utc_offset):
    """Business hours between two instants on the owner local clock."""
    start_utc = parse_submitted_at(start_utc)
    end_utc = parse_submitted_at(end_utc)
    if end_utc <= start_utc:
        return 0.0
    offset = timedelta(hours=utc_offset)
    start_local = (start_utc + offset).replace(tzinfo=None)
    end_local = (end_utc + offset).replace(tzinfo=None)
    total = 0.0
    day = start_local.date()
    while day <= end_local.date():
        if day.weekday() < 5:
            window_start = max(
                start_local, datetime.combine(day, time(BUSINESS_START_HOUR))
            )
            window_end = min(
                end_local, datetime.combine(day, time(BUSINESS_END_HOUR))
            )
            if window_end > window_start:
                total += (window_end - window_start).total_seconds() / 3600
        day += timedelta(days=1)
    return total


# ---------------------------------------------------------------------------
# Stateful router
# ---------------------------------------------------------------------------

class Router:
    """Stateful dummy router. One instance is one routing run.

    State held across leads: owner loads for round robin fairness and
    capacity, exact emails already seen for duplicate merging, the first
    routed owner per registrable domain for account cohesion, and the
    audit entries for every rule evaluation.
    """

    def __init__(self, owners=None, pools=None, existing_accounts=None):
        self.owners = deepcopy(owners) if owners is not None else _default_owners()
        self.pools = deepcopy(pools) if pools is not None else _default_pools()
        self.existing_accounts = dict(
            existing_accounts if existing_accounts is not None else EXISTING_ACCOUNTS
        )
        self.loads = {name: 0 for name in self.owners}
        self.seen_emails = {}
        self.domain_owners = {}
        self.audit = []

    # -- audit -------------------------------------------------------------
    def _log(self, lead_id, rule, outcome, detail):
        self.audit.append({
            "lead_id": lead_id,
            "audit_id": "",
            "rule": rule,
            "outcome": outcome,
            "detail": detail,
        })

    def _finish(self, row, audit_start):
        self._log(
            row["lead_id"], "decision", row["status"].lower(),
            row["reason"],
        )
        canonical = "|".join([
            row["lead_id"], row["email"].lower(), row["submitted_at"],
            row["status"], row["assignment_type"], row["owner"],
            str(row["sla_due_utc"]), row["reason"],
        ])
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        row["audit_id"] = f"AUD-{digest[:12]}"
        for entry in self.audit[audit_start:]:
            entry["audit_id"] = row["audit_id"]
        return row

    # -- main entry points ---------------------------------------------------
    def route_all(self, leads):
        return [self.route_lead(lead) for lead in leads]

    def route_lead(self, lead):
        audit_start = len(self.audit)
        lead_id = (lead.get("lead_id") or "").strip()
        email = (lead.get("email") or "").strip()
        segment = (lead.get("segment") or "").strip().lower()
        region = (lead.get("region") or "").strip().upper()
        country = (lead.get("country") or "").strip().upper()
        source = (lead.get("source") or "").strip().lower()
        employee_count = parse_employee_count(lead.get("employee_count"))
        submitted_at = (lead.get("submitted_at") or "").strip()
        domain_column = (lead.get("domain") or "").strip().lower()
        mail_domain = email_domain(email)
        registrable = registrable_domain(mail_domain)

        row = {
            "lead_id": lead_id,
            "name": (lead.get("name") or "").strip(),
            "company": (lead.get("company") or "").strip(),
            "domain": domain_column,
            "email": email,
            "segment": segment or "(missing)",
            "region": region or "(missing)",
            "segment_origin": "provided" if segment else "missing",
            "region_origin": "provided" if region else "missing",
            "country": country,
            "employee_count": employee_count if employee_count else "",
            "source": source,
            "submitted_at": submitted_at,
            "status": "FAIL",
            "assignment_type": "none",
            "fallback_used": "no",
            "owner": "",
            "backup": "",
            "queue": "",
            "sla_hours": "",
            "sla_due_utc": "",
            "priority_score": priority_score(source, segment),
            "reason": "",
            "next_step": "",
            "audit_id": "",
        }

        def fail(queue, reason, next_step):
            row["queue"] = queue
            row["reason"] = reason
            row["next_step"] = next_step
            return self._finish(row, audit_start)

        # 1. Suppression checks first, before any matching.
        if not is_valid_email(email):
            self._log(lead_id, "suppression_invalid_email", "fail",
                      f"Email {email or '(blank)'} is not a valid address")
            return fail(
                SUPPRESSION_QUEUE,
                "Invalid email format, lead cannot be contacted or matched",
                "Hold in suppression queue, fix the email address, then re-run",
            )
        self._log(lead_id, "suppression_invalid_email", "pass",
                  "Email format is valid")

        for rule, domains, label, next_step in (
            ("suppression_personal_domain", PERSONAL_DOMAINS,
             "Personal email domain, company cannot be matched",
             "Ask for a work email or enrich the company domain before routing"),
            ("suppression_disposable_domain", DISPOSABLE_DOMAINS,
             "Disposable email domain, lead is suppressed",
             "Hold in suppression queue, ask for a work email, then re-run"),
            ("suppression_competitor_domain", COMPETITOR_DOMAINS,
             "Competitor email domain, lead is suppressed",
             "Hold in suppression queue, do not route to a territory owner"),
        ):
            if registrable in domains:
                self._log(lead_id, rule, "fail",
                          f"Registrable domain {registrable} is suppressed")
                return fail(SUPPRESSION_QUEUE, label, next_step)
            self._log(lead_id, rule, "pass",
                      f"Registrable domain {registrable} is not suppressed")

        if domain_column and registrable_domain(domain_column) != registrable:
            self._log(
                lead_id, "domain_column_match", "mismatch",
                f"Domain column {domain_column} does not match email domain "
                f"{mail_domain}, email domain wins",
            )
        else:
            self._log(lead_id, "domain_column_match", "pass",
                      "Domain column matches the email domain")

        # 2. Exact duplicate email merges into the first record. The email
        # is recorded once suppression has passed, so a second copy merges
        # even if the first copy later failed enrichment or territory.
        if email.lower() in self.seen_emails:
            first = self.seen_emails[email.lower()]
            self._log(lead_id, "duplicate_email", "fail",
                      f"Email already seen on {first}")
            return fail(
                MERGE_QUEUE,
                f"Duplicate email already seen on {first}, merge into the "
                "first record",
                "Merge into the first record, do not create a second task",
            )
        self.seen_emails[email.lower()] = lead_id
        self._log(lead_id, "duplicate_email", "pass",
                  "Email has not been seen in this run")

        # 3. Enrichment fills, then fail closed if still missing.
        if segment:
            self._log(lead_id, "enrichment_segment", "not_needed",
                      f"Segment provided as {segment}")
        else:
            filled = segment_from_employee_count(employee_count)
            if filled:
                segment = filled
                row["segment"] = segment
                row["segment_origin"] = "enriched_employee_count"
                self._log(
                    lead_id, "enrichment_segment", "filled",
                    f"Employee count {employee_count} maps to {segment}",
                )
            else:
                self._log(lead_id, "enrichment_segment", "unfillable",
                          "No segment and no usable employee count")
        if region:
            self._log(lead_id, "enrichment_region", "not_needed",
                      f"Region provided as {region}")
        else:
            filled = COUNTRY_TO_REGION.get(country)
            if filled:
                region = filled
                row["region"] = region
                row["region_origin"] = "enriched_country"
                self._log(lead_id, "enrichment_region", "filled",
                          f"Country {country} maps to {region}")
            else:
                self._log(
                    lead_id, "enrichment_region", "unfillable",
                    f"No region and country {country or '(blank)'} is not "
                    "in the country map",
                )
        row["priority_score"] = priority_score(source, segment)

        if not segment or not region:
            missing = " and ".join(
                name for name, value in
                (("segment", segment), ("region", region)) if not value
            )
            self._log(lead_id, "missing_fields", "fail",
                      f"Missing {missing} after enrichment")
            return fail(
                UNROUTED_QUEUE,
                f"Missing {missing} after enrichment, no owner can be "
                "assigned honestly",
                "Hold in unrouted queue, enrich segment and region, then re-run",
            )
        self._log(lead_id, "missing_fields", "pass",
                  f"Segment {segment} and region {region} are known")

        # 4 to 6. Existing account, then cohesion, then territory pool.
        owner = ""
        assignment_type = ""
        reason = ""
        fallback_used = False
        is_existing = False
        is_cohesion = False

        if registrable in self.existing_accounts:
            is_existing = True
            account_owner = self.existing_accounts[registrable]
            self._log(
                lead_id, "existing_account", "match",
                f"Registrable domain {registrable} matches existing "
                f"account owner {account_owner}",
            )
            owner, fallback_used, cover_note = self._continuity_owner(
                lead_id, account_owner
            )
            assignment_type = "existing_account"
            reason = (
                "Existing account match on registrable domain beats "
                f"territory rule{cover_note}"
            )
        else:
            self._log(lead_id, "existing_account", "no_match",
                      f"Registrable domain {registrable} is not an "
                      "existing account")
            if registrable in self.domain_owners:
                is_cohesion = True
                first_owner, first_lead = self.domain_owners[registrable]
                self._log(
                    lead_id, "account_cohesion", "match",
                    f"Registrable domain {registrable} was first routed "
                    f"on {first_lead} to {first_owner}",
                )
                owner, fallback_used, cover_note = self._continuity_owner(
                    lead_id, first_owner
                )
                assignment_type = "account_cohesion"
                reason = (
                    f"Second contact from {registrable}, account cohesion "
                    f"keeps the first owner from {first_lead}{cover_note}"
                )
            else:
                self._log(lead_id, "account_cohesion", "no_match",
                          f"Registrable domain {registrable} has no "
                          "earlier routed contact in this run")
                pool = self.pools.get((segment, region))
                if not pool:
                    self._log(
                        lead_id, "territory_pool", "fail",
                        f"No pool for {segment} plus {region}",
                    )
                    return fail(
                        UNROUTED_QUEUE,
                        f"No territory rule for {segment} plus {region}, "
                        "fail closed instead of guessing an owner",
                        "Hold in unrouted queue, add a territory rule for "
                        "this segment and region, then re-run",
                    )
                self._log(lead_id, "territory_pool", "match",
                          f"Pool for {segment} plus {region}: "
                          + ", ".join(pool))
                owner, assignment_type, fallback_used, reason = (
                    self._select_pool_owner(lead_id, pool, segment, region)
                )

        # Register cohesion and load. Manager queue assignments are not
        # registered, so a later contact from that domain retries the pool.
        self.loads[owner] = self.loads.get(owner, 0) + 1
        if owner != MANAGER_QUEUE and registrable not in self.domain_owners:
            self.domain_owners[registrable] = (owner, lead_id)

        owner_record = self.owners[owner]
        sla_hours = effective_sla_hours(source, segment, is_existing)
        due = add_business_hours(
            parse_submitted_at(submitted_at), sla_hours,
            owner_record.utc_offset,
        )
        self._log(
            lead_id, "sla_clock", "set",
            f"Intent {source} with segment cap for {segment}"
            + (" and existing account cap" if is_existing else "")
            + f" gives {sla_hours} business hours on the owner clock "
            f"(UTC{owner_record.utc_offset:+d}), due {format_utc(due)}",
        )
        score = priority_score(source, segment, is_existing, is_cohesion)
        self._log(
            lead_id, "priority_score", "set",
            f"Intent points plus segment points"
            + (" plus existing account boost" if is_existing else "")
            + (" plus cohesion boost" if is_cohesion else "")
            + f" gives {score}",
        )

        row.update({
            "status": "ROUTED",
            "assignment_type": assignment_type,
            "fallback_used": "yes" if fallback_used else "no",
            "owner": owner,
            "backup": owner_record.backup,
            "queue": MANAGER_QUEUE if owner == MANAGER_QUEUE else "",
            "sla_hours": sla_hours,
            "sla_due_utc": format_utc(due),
            "priority_score": score,
            "reason": reason,
            "next_step": (
                f"Manager queue assigns an owner within {sla_hours} "
                "business hours, log first touch"
                if owner == MANAGER_QUEUE else
                f"Owner contacts within {sla_hours} business hours, "
                "log first touch"
            ),
        })
        return self._finish(row, audit_start)

    def _continuity_owner(self, lead_id, named_owner):
        """Existing account and cohesion owner, with backup cover if out.

        Continuity assignments bypass pool capacity by design, because
        splitting an account across owners is the failure being avoided.
        They still count toward the owner load in the fairness report. If
        the named owner is out of office, the named backup covers.
        """
        record = self.owners[named_owner]
        if record.out_of_office:
            self._log(
                lead_id, "owner_availability", "fallback",
                f"{named_owner} is out of office, named backup "
                f"{record.backup} covers",
            )
            return record.backup, True, (
                f", named backup covers because {named_owner} is out "
                "of office"
            )
        self._log(
            lead_id, "owner_availability", "pass",
            f"{named_owner} is available, load before assignment "
            f"{self.loads.get(named_owner, 0)} of capacity "
            f"{record.capacity} (continuity assignment)",
        )
        return named_owner, False, ""

    def _select_pool_owner(self, lead_id, pool, segment, region):
        """Least loaded available owner, pool order breaks ties."""
        unavailable = []
        available = []
        for name in pool:
            record = self.owners[name]
            if record.out_of_office:
                unavailable.append(f"{name} out of office")
            elif self.loads.get(name, 0) >= record.capacity:
                unavailable.append(
                    f"{name} at capacity {record.capacity}"
                )
            else:
                available.append(name)
        if not available:
            self._log(
                lead_id, "owner_selection", "manager_escalation",
                "Whole pool unavailable: " + "; ".join(unavailable),
            )
            return (
                MANAGER_QUEUE, "manager_escalation", True,
                f"Whole {segment} plus {region} pool unavailable "
                f"({'; '.join(unavailable)}), escalated to manager queue",
            )
        chosen = min(
            available,
            key=lambda name: (self.loads.get(name, 0), pool.index(name)),
        )
        fallback_used = bool(unavailable)
        self._log(
            lead_id, "owner_selection",
            "fallback" if fallback_used else "pass",
            f"Chose {chosen} as least loaded available owner, load "
            f"before assignment {self.loads.get(chosen, 0)}"
            + (f", unavailable: {'; '.join(unavailable)}"
               if unavailable else ", whole pool available"),
        )
        if fallback_used:
            return (
                chosen, "territory_fallback", True,
                f"Territory rule {segment} plus {region}, fallback to "
                f"pool partner because {'; '.join(unavailable)}",
            )
        return (
            chosen, "territory", False,
            f"Territory rule: {segment} plus {region}, least loaded "
            "owner in pool",
        )

    # -- reporting -----------------------------------------------------------
    def fairness_report(self):
        pools = {}
        spread = {}
        for (segment, region), names in sorted(self.pools.items()):
            key = f"{segment}|{region}"
            pools[key] = {name: self.loads.get(name, 0) for name in names}
            loads = list(pools[key].values())
            spread[key] = max(loads) - min(loads) if loads else 0
        return {
            "pools": pools,
            "pool_spread": spread,
            "owner_loads": dict(sorted(self.loads.items())),
        }


def summarise(rows):
    routed = [row for row in rows if row["status"] == "ROUTED"]
    return {
        "leads": len(rows),
        "routed": len(routed),
        "failed": len(rows) - len(routed),
        "existing_account": sum(
            row["assignment_type"] == "existing_account" for row in rows
        ),
        "account_cohesion": sum(
            row["assignment_type"] == "account_cohesion" for row in rows
        ),
        "fallback": sum(row["fallback_used"] == "yes" for row in rows),
        "manager_escalations": sum(
            row["assignment_type"] == "manager_escalation" for row in rows
        ),
        "suppression_fails": sum(
            row["queue"] == SUPPRESSION_QUEUE for row in rows
        ),
        "duplicate_merges": sum(row["queue"] == MERGE_QUEUE for row in rows),
        "unrouted_fails": sum(row["queue"] == UNROUTED_QUEUE for row in rows),
    }


def evaluate_escalations(rows, router, at):
    """Escalation state per routed lead at a given instant.

    Assumes no first touch has been recorded. ON_TRACK under 75 percent
    of the owner clock elapsed, AT_RISK at 75 percent or more, BREACHED
    at or past the SLA due time. A breach escalates to the manager queue
    and reassigns to the named backup, or to the manager queue itself
    when the backup is out of office.
    """
    at = parse_submitted_at(at)
    items = []
    for row in rows:
        if row["status"] != "ROUTED":
            continue
        owner = row["owner"]
        record = router.owners.get(owner)
        offset = record.utc_offset if record else 0
        backup = row["backup"]
        submitted = parse_submitted_at(row["submitted_at"])
        due = parse_utc_text(row["sla_due_utc"])
        total = business_hours_between(submitted, due, offset)
        elapsed = business_hours_between(submitted, at, offset)
        pct = (100 * elapsed / total) if total > 0 else 0.0
        if at >= due:
            state = "BREACHED"
        elif pct >= 75:
            state = "AT_RISK"
        else:
            state = "ON_TRACK"
        reassigned_to = ""
        manager_escalated = False
        if state == "BREACHED":
            manager_escalated = True
            backup_record = router.owners.get(backup)
            if (
                backup and backup != owner
                and backup_record is not None
                and not backup_record.out_of_office
            ):
                reassigned_to = backup
                action = (
                    "Escalate to manager queue and reassign to named "
                    f"backup {backup}"
                )
            else:
                reassigned_to = MANAGER_QUEUE
                action = (
                    "Escalate to manager queue, named backup is "
                    "unavailable so the manager queue owns reassignment"
                )
        elif state == "AT_RISK":
            action = f"Notify owner {owner} and named backup {backup}"
        else:
            action = "Monitor, owner clock is inside the SLA"
        items.append({
            "lead_id": row["lead_id"],
            "owner": owner,
            "backup": backup,
            "state": state,
            "pct_elapsed": round(pct, 1),
            "sla_hours": row["sla_hours"],
            "sla_due_utc": row["sla_due_utc"],
            "manager_escalated": manager_escalated,
            "reassigned_to": reassigned_to,
            "action": action,
        })
    return items


def build_audit_trail(rows, router, at=EVALUATION_AT):
    escalations = evaluate_escalations(rows, router, at)
    counts = {"ON_TRACK": 0, "AT_RISK": 0, "BREACHED": 0}
    for item in escalations:
        counts[item["state"]] += 1
    return {
        "dummy_notice": DUMMY_NOTICE,
        "summary": summarise(rows),
        "fairness_report": router.fairness_report(),
        "escalation_snapshot": {
            "at_utc": format_utc(parse_submitted_at(at)),
            "assumption": (
                "Dummy snapshot. No first touch is recorded for any "
                "routed lead, so every owner clock is still running."
            ),
            "counts": counts,
            "items": escalations,
        },
        "audit_entries": router.audit,
    }


def build_run_log_md(rows, router, trail):
    summary = trail["summary"]
    fairness = trail["fairness_report"]
    snapshot = trail["escalation_snapshot"]
    lines = [
        "# Inbound routing dummy artefact: run log",
        "",
        DUMMY_NOTICE,
        "",
        "## Result",
        f"- Leads in: {summary['leads']}",
        f"- Routed: {summary['routed']}",
        f"- Failed closed: {summary['failed']}",
        f"- Existing account assignments: {summary['existing_account']}",
        f"- Account cohesion assignments: {summary['account_cohesion']}",
        f"- Fallback assignments: {summary['fallback']}",
        f"- Manager queue escalations at routing: "
        f"{summary['manager_escalations']}",
        f"- Suppression fails: {summary['suppression_fails']}",
        f"- Duplicate merges: {summary['duplicate_merges']}",
        f"- Unrouted fails: {summary['unrouted_fails']}",
        "",
        "## Precedence order tested",
        "1. Suppression first: invalid email, personal domain, disposable "
        "domain, competitor domain.",
        "2. Exact duplicate email merges into the first record.",
        "3. Enrichment: segment from employee count bands, region from "
        "the country map. Still missing fails closed.",
        "4. Existing account match on registrable domain, subdomains "
        "included, beats territory.",
        "5. Account cohesion: a second contact from the same registrable "
        "domain keeps the first owner.",
        "6. Territory pool by segment plus region, least loaded available "
        "owner first. Out of office or at capacity owners are skipped, "
        "the pool partner covers, and a whole pool down escalates to "
        "the manager queue.",
        "7. Unknown territory fails closed. No owner is guessed.",
        "",
        "## Fairness report (dummy owner loads)",
        "",
        "| Pool | Owner loads | Spread |",
        "|---|---|---|",
    ]
    for pool_key in sorted(fairness["pools"]):
        loads = ", ".join(
            f"{name}: {load}"
            for name, load in fairness["pools"][pool_key].items()
        )
        lines.append(
            f"| {pool_key} | {loads} | {fairness['pool_spread'][pool_key]} |"
        )
    lines += [
        "",
        "EMEA Enterprise Owner 1 (dummy) is out of office in this dummy "
        "run, so that pool shows fallback load on the pool partner. Every "
        "other pool spread is at most 1.",
        "",
        "## Escalation snapshot",
        "",
        f"Dummy snapshot at {snapshot['at_utc']}. {snapshot['assumption']}",
        f"- ON_TRACK: {snapshot['counts']['ON_TRACK']}",
        f"- AT_RISK: {snapshot['counts']['AT_RISK']}",
        f"- BREACHED: {snapshot['counts']['BREACHED']}",
        "",
        "Breached leads escalate to the manager queue and reassign to "
        "the named backup, or stay with the manager queue when the "
        "backup is out of office. Full per lead detail is in "
        "audit-trail.json.",
        "",
        "## Log",
        "",
    ]
    for row in rows:
        head = (
            f"- {row['lead_id']} {row['company']} ({row['segment']}, "
            f"{row['region']}, {row['source']}, priority "
            f"{row['priority_score']}): **{row['status']}**"
        )
        if row["status"] == "ROUTED":
            head += (
                f" to {row['owner']} ({row['assignment_type']}), backup "
                f"{row['backup']}, SLA {row['sla_hours']} business hours "
                f"due {row['sla_due_utc']}."
            )
        else:
            head += f" to {row['queue']}."
        lines.append(
            f"{head} {row['reason']}. Next: {row['next_step']}. "
            f"Audit {row['audit_id']}."
        )
    lines += [
        "",
        "## What this proves and what it does not",
        "It proves the routing table can be tested before it touches a "
        "CRM: precedence, suppression, enrichment fills, fallback, "
        "fairness, owner clocks, escalation states and an audit entry "
        "for every rule evaluation. It does not prove inbound routing "
        "has been run at volume. The data is dummy and labelled dummy "
        "until real proof exists.",
        "",
    ]
    return "\n".join(lines)


def main():
    leads = load_leads()
    router = Router()
    rows = router.route_all(leads)
    trail = build_audit_trail(rows, router)

    with open(BASE_DIR / "run-log.csv", "w", newline="",
              encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=ROW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    with open(BASE_DIR / "audit-trail.json", "w", encoding="utf-8") as handle:
        json.dump(trail, handle, indent=2)
        handle.write("\n")
    with open(BASE_DIR / "run-log.md", "w", encoding="utf-8") as handle:
        handle.write(build_run_log_md(rows, router, trail))

    print(json.dumps(trail["summary"], indent=2))
    print(json.dumps(
        {"escalation_snapshot": trail["escalation_snapshot"]["counts"]},
        indent=2,
    ))
    for row in rows:
        print(row["lead_id"], row["status"], row["owner"] or row["queue"],
              row["assignment_type"], row["reason"])


if __name__ == "__main__":
    main()
