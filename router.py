"""Synthetic inbound routing artefact, version 3.

All leads, companies, owners and domains are synthetic and labelled as
such. Built to test inbound routing logic and its commercial tradeoffs
before it touches a CRM. It is not a client system and it is not real
inbound volume. Standard library only.

Precedence order, highest first:
1. Validation: malformed timestamp or blank lead_id fails closed.
   Replaying the same lead_id with the same payload returns the
   original decision with no load change (idempotent webhook retry).
   The same lead_id with a changed payload raises LeadConflictError.
2. Suppression: invalid email format, disposable domain, competitor
   domain. Personal domains are suppressed only for low intent: a
   demo, pricing or partner lead from a personal email goes to manual
   review instead of being thrown away. Role inboxes (info@, sales@)
   go to manual review unless the domain is an existing account.
3. Duplicate email, normalised for plus addressing (and dots on
   Gmail). Equal or lower intent merges into the first record with no
   second task. Higher intent than the first record reopens routing
   to the original owner with a fresh SLA, because a newsletter
   signup who later requests a demo is the hottest lead in the queue.
4. Existing account match on registrable domain, subdomains included,
   then account cohesion for a second contact from a domain already
   routed in this run. Continuity beats territory and does not need
   segment or region, so a known customer with missing fields still
   routes to the named owner. If the named owner and the named backup
   are both out, the lead escalates to the manager queue.
5. Enrichment: missing segment from employee_count bands, missing
   region from the country map. Still missing fails closed.
6. Territory pool by segment plus region. Capacity is per owner per
   business day on the owner local clock, weighted by ramp factor.
   Assignment policy is switchable for comparison: weighted_fairness
   (least load ratio first), round_robin (strict rotation), or
   senior_first (high priority leads to the most senior available
   owner). Out of office or at capacity owners are skipped. A whole
   pool unavailable spills to the segment overflow pool, then to the
   manager queue.
7. Unknown territory fails closed. No owner is ever guessed.

Every routed lead gets an owner, a named backup, a priority score and
an owner clock SLA due time in business hours (real IANA timezones,
regional holidays). Every failed lead gets a queue, a plain reason and
a next step. Every rule evaluation is logged to the audit trail.
"""

import csv
import hashlib
import json
import pathlib
import re
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

BASE_DIR = pathlib.Path(__file__).parent
DUMMY_NOTICE = (
    "All leads, companies, owners, queues and domains in this artefact "
    "are synthetic. Built to test routing logic and commercial "
    "tradeoffs, not a client system and not real inbound volume."
)

# ---------------------------------------------------------------------------
# Reference tables (synthetic)
# ---------------------------------------------------------------------------

SEGMENTS = ("enterprise", "mid-market", "smb")
REGIONS = ("EMEA", "AMER", "APAC", "LATAM")
# The curated 36-lead fixture keeps the original 9 pools, so LATAM is
# the deliberate unknown-territory example there. The scale org in
# synthetic.py adds LATAM pools.
CURATED_REGIONS = ("EMEA", "AMER", "APAC")
REGION_TIMEZONES = {
    "EMEA": "Europe/Berlin",
    "AMER": "America/New_York",
    "APAC": "Asia/Tokyo",
    "LATAM": "America/Sao_Paulo",
}
# Small dated holiday examples per region. Production would load the
# full public holiday calendar per owner location.
REGION_HOLIDAYS = {
    "EMEA": {date(2026, 12, 25), date(2027, 1, 1)},
    "AMER": {date(2026, 12, 25), date(2027, 1, 1)},
    "APAC": {date(2027, 1, 1)},
    "LATAM": {date(2026, 12, 25), date(2027, 1, 1)},
}
# Daily capacity per owner in the curated fixture.
SEGMENT_CAPACITY = {"enterprise": 3, "mid-market": 4, "smb": 5}
SEGMENT_LABELS = {"enterprise": "Enterprise", "mid-market": "Mid-Market", "smb": "SMB"}

MANAGER_QUEUE = "Manager queue (dummy)"
UNROUTED_QUEUE = "Unrouted queue (dummy)"
SUPPRESSION_QUEUE = "Suppression queue (dummy)"
MERGE_QUEUE = "Merge queue (dummy)"
REVIEW_QUEUE = "Manual review queue (dummy)"

# One owner is out of office in the curated run so fallback is exercised.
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
ROLE_LOCAL_PARTS = {
    "info", "sales", "hello", "contact", "support", "admin", "marketing",
    "team", "office", "enquiries", "inquiries", "careers", "jobs",
    "noreply", "no-reply", "help", "billing",
}
HIGH_INTENT_SOURCES = {"demo request", "pricing page", "partner referral"}

COUNTRY_TO_REGION = {
    "DE": "EMEA", "GB": "EMEA", "FR": "EMEA", "ES": "EMEA",
    "IE": "EMEA", "NL": "EMEA", "SE": "EMEA", "IT": "EMEA",
    "NG": "EMEA", "ZA": "EMEA", "AE": "EMEA",
    "US": "AMER", "CA": "AMER", "MX": "AMER",
    "BR": "LATAM", "AR": "LATAM", "CL": "LATAM", "CO": "LATAM",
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
# Priority at or above this is "high" for the senior_first policy.
SENIOR_FIRST_THRESHOLD = 70

BUSINESS_START_HOUR = 9
BUSINESS_END_HOUR = 17

POLICIES = ("weighted_fairness", "round_robin", "senior_first")

# Synthetic instant for the escalation snapshot in the curated outputs.
# The snapshot assumes no first touch has been recorded for any lead.
EVALUATION_AT = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)

ROW_FIELDS = [
    "lead_id", "name", "company", "domain", "email", "segment", "region",
    "segment_origin", "region_origin", "country", "employee_count",
    "source", "submitted_at", "status", "assignment_type", "fallback_used",
    "owner", "backup", "queue", "sla_hours", "sla_due_utc",
    "priority_score", "reason", "next_step", "audit_id",
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Multi-label public suffixes handled explicitly. Production matching
# needs the full public suffix list; this stops every .co.uk company
# collapsing into one account, which the two-label rule did.
MULTI_LABEL_SUFFIXES = {
    "co.uk", "org.uk", "me.uk", "com.au", "net.au", "org.au", "co.nz",
    "com.br", "co.jp", "com.sg", "co.in", "com.mx", "co.za", "com.ng",
    "com.ar", "com.co", "co.kr",
}


class LeadConflictError(ValueError):
    """Same lead_id replayed with a different payload. Treat as HTTP 409."""


@dataclass
class Owner:
    """A synthetic owner.

    capacity is leads per business day on the owner local clock.
    weight is the ramp factor: a ramping owner at 0.5 carries half the
    weighted load of a fully ramped owner before fairness prefers a
    peer. seniority is 1 (ramping) to 3 (senior) and only matters to
    the senior_first policy and the response simulation. ooo_windows
    holds inclusive (start, end) local dates out of office.
    """

    name: str
    capacity: int
    backup: str
    region: str = ""
    timezone_name: str = "UTC"
    weight: float = 1.0
    seniority: int = 2
    out_of_office: bool = False
    ooo_windows: tuple = field(default_factory=tuple)

    @property
    def tz(self):
        return ZoneInfo(self.timezone_name)

    def is_out(self, local_day):
        if self.out_of_office:
            return True
        return any(start <= local_day <= end
                   for start, end in self.ooo_windows)


def _default_owners():
    owners = {}
    for segment in SEGMENTS:
        for region in CURATED_REGIONS:
            names = [
                f"{region} {SEGMENT_LABELS[segment]} Owner {n} (dummy)"
                for n in (1, 2)
            ]
            for index, name in enumerate(names):
                owners[name] = Owner(
                    name=name,
                    capacity=SEGMENT_CAPACITY[segment],
                    backup=names[1 - index],
                    region=region,
                    timezone_name=REGION_TIMEZONES[region],
                    out_of_office=name in OUT_OF_OFFICE_OWNERS,
                )
    owners["Account Owner E (dummy)"] = Owner(
        name="Account Owner E (dummy)", capacity=4,
        backup="Account Owner F (dummy)", region="EMEA",
        timezone_name=REGION_TIMEZONES["EMEA"],
    )
    owners["Account Owner F (dummy)"] = Owner(
        name="Account Owner F (dummy)", capacity=4,
        backup="Account Owner E (dummy)", region="APAC",
        timezone_name=REGION_TIMEZONES["APAC"],
    )
    owners[MANAGER_QUEUE] = Owner(
        name=MANAGER_QUEUE, capacity=999, backup=MANAGER_QUEUE,
    )
    return owners


def _default_pools():
    pools = {}
    for segment in SEGMENTS:
        for region in CURATED_REGIONS:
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
    """Load synthetic leads from dummy_leads.csv next to this file."""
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
    """Registrable domain, so eu.existingco.invalid gives existingco.invalid
    and sales.acme.co.uk gives acme.co.uk."""
    parts = [part for part in (domain or "").strip().lower().split(".") if part]
    if len(parts) >= 3 and ".".join(parts[-2:]) in MULTI_LABEL_SUFFIXES:
        return ".".join(parts[-3:])
    if len(parts) <= 2:
        return ".".join(parts)
    return ".".join(parts[-2:])


def normalize_email(email):
    """Dedupe key: plus addressing stripped everywhere, dots stripped
    on Gmail where they are not significant. The raw email is kept on
    the row; this is only the matching key."""
    email = (email or "").strip().lower()
    if "@" not in email:
        return email
    local, domain = email.rsplit("@", 1)
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def is_role_email(email):
    local = (email or "").strip().lower().split("@", 1)[0]
    return local.split("+", 1)[0] in ROLE_LOCAL_PARTS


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


LOW_INTENT_SOURCES = {"content download", "newsletter"}


def effective_sla_hours(source, segment, existing_account=False):
    """Intent hours, capped by segment and existing account status.

    Caps apply to engaged intent only. An enterprise newsletter
    signup is not a demo request, and giving both a 2 business hour
    clock manufactures breaches nobody staffed for. Content and
    newsletter leads keep their intent hours whatever the segment.
    """
    source = (source or "").strip().lower()
    hours = INTENT_SLA_HOURS.get(source, DEFAULT_INTENT_SLA_HOURS)
    if source in LOW_INTENT_SOURCES:
        return hours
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


def intent_points(source):
    return INTENT_POINTS.get(
        (source or "").strip().lower(), DEFAULT_INTENT_POINTS
    )


def _coerce_tz(tz):
    """Accept an IANA name, a tzinfo, or a fixed UTC offset in hours."""
    if isinstance(tz, str):
        return ZoneInfo(tz)
    if isinstance(tz, (int, float)):
        return timezone(timedelta(hours=tz))
    return tz


def _is_business_day(day, holidays):
    return day.weekday() < 5 and day not in holidays


def _roll_forward_business(local, holidays=frozenset()):
    """Move a naive owner-local datetime to the next business moment."""
    cursor = local
    while True:
        if not _is_business_day(cursor.date(), holidays) \
                or cursor.hour >= BUSINESS_END_HOUR:
            cursor = datetime.combine(
                cursor.date() + timedelta(days=1), time(BUSINESS_START_HOUR)
            )
        elif cursor.hour < BUSINESS_START_HOUR:
            cursor = datetime.combine(cursor.date(), time(BUSINESS_START_HOUR))
        else:
            return cursor


def add_business_hours(start_utc, hours, tz, holidays=frozenset()):
    """Add business hours, Mon to Fri 09:00 to 17:00 owner local time.

    tz is an IANA name, a tzinfo, or a fixed UTC offset in hours.
    Submissions in the evening, at the weekend or on a regional
    holiday start the clock at the next business opening. Returns an
    aware UTC datetime. Local wall time is used throughout, so DST
    transitions shift the UTC due time the way the owner experiences.
    """
    start_utc = parse_submitted_at(start_utc)
    if hours <= 0:
        return start_utc
    zone = _coerce_tz(tz)
    holidays = set(holidays or ())
    cursor = _roll_forward_business(
        start_utc.astimezone(zone).replace(tzinfo=None), holidays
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
                ),
                holidays,
            )
    return cursor.replace(tzinfo=zone).astimezone(timezone.utc)


def business_hours_between(start_utc, end_utc, tz, holidays=frozenset()):
    """Business hours between two instants on the owner local clock."""
    start_utc = parse_submitted_at(start_utc)
    end_utc = parse_submitted_at(end_utc)
    if end_utc <= start_utc:
        return 0.0
    zone = _coerce_tz(tz)
    holidays = set(holidays or ())
    start_local = start_utc.astimezone(zone).replace(tzinfo=None)
    end_local = end_utc.astimezone(zone).replace(tzinfo=None)
    total = 0.0
    day = start_local.date()
    while day <= end_local.date():
        if _is_business_day(day, holidays):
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
    """Stateful synthetic router. One instance is one routing run.

    State held across leads: total and per-day owner loads for fairness
    and daily capacity, normalised emails already seen for duplicate
    handling, lead_id payloads for idempotent replay, the first routed
    owner per registrable domain for account cohesion, round robin
    pointers per pool, and the audit entries for every rule evaluation.

    Leads must be routed in submitted_at order for daily capacity and
    cohesion to mean anything. route_all sorts by submitted_at, then
    lead_id, and returns rows in that order.
    """

    def __init__(self, owners=None, pools=None, existing_accounts=None,
                 overflow_pools=None, policy="weighted_fairness",
                 holidays=None):
        if policy not in POLICIES:
            raise ValueError(f"Unknown policy {policy!r}, expected {POLICIES}")
        self.policy = policy
        self.owners = deepcopy(owners) if owners is not None else _default_owners()
        self.pools = deepcopy(pools) if pools is not None else _default_pools()
        self.existing_accounts = dict(
            existing_accounts if existing_accounts is not None else EXISTING_ACCOUNTS
        )
        # segment -> [owner names], tried when a territory pool is full.
        self.overflow_pools = deepcopy(overflow_pools) if overflow_pools else {}
        self.holidays = holidays if holidays is not None else REGION_HOLIDAYS
        self.loads = {name: 0 for name in self.owners}
        self.daily_loads = {}  # (owner, local date iso) -> count
        self.seen_emails = {}  # normalised email -> first record dict
        self.seen_lead_ids = {}  # lead_id -> (payload hash, row)
        self.domain_owners = {}
        self.pool_pointers = {}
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

    # -- availability and load ---------------------------------------------
    def _local_day(self, owner_name, moment_utc):
        record = self.owners[owner_name]
        return moment_utc.astimezone(record.tz).date()

    def _daily_load(self, owner_name, moment_utc):
        day = self._local_day(owner_name, moment_utc)
        return self.daily_loads.get((owner_name, day.isoformat()), 0)

    def _weighted_daily_capacity(self, owner_name):
        record = self.owners[owner_name]
        return max(record.capacity * record.weight, 0.0001)

    def _load_ratio(self, owner_name, moment_utc):
        """Selection ratio: total load as a share of weighted capacity.

        Capacity itself is checked per business day, but selection
        uses the running total. Selecting on the daily count alone
        hands the first lead every morning to the same owner and
        quietly unbalances the month.
        """
        return self.loads.get(owner_name, 0) / \
            self._weighted_daily_capacity(owner_name)

    def _unavailable_reason(self, owner_name, moment_utc):
        """None if the owner can take a pool lead now, else plain reason."""
        record = self.owners[owner_name]
        if record.is_out(self._local_day(owner_name, moment_utc)):
            return f"{owner_name} out of office"
        if record.capacity <= 0 or record.weight <= 0 or \
                self._daily_load(owner_name, moment_utc) >= \
                record.capacity * record.weight:
            return (f"{owner_name} at daily capacity "
                    f"{record.capacity} (weight {record.weight})")
        return None

    def _record_load(self, owner_name, moment_utc):
        self.loads[owner_name] = self.loads.get(owner_name, 0) + 1
        day = self._local_day(owner_name, moment_utc)
        key = (owner_name, day.isoformat())
        self.daily_loads[key] = self.daily_loads.get(key, 0) + 1

    # -- main entry points ---------------------------------------------------
    def route_all(self, leads):
        ordered = sorted(
            leads,
            key=lambda lead: (
                str(lead.get("submitted_at") or ""),
                str(lead.get("lead_id") or ""),
            ),
        )
        return [self.route_lead(lead) for lead in ordered]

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
            finished = self._finish(row, audit_start)
            self._remember(lead_id, lead, finished)
            return finished

        # 1. Validation and idempotent replay, before any state changes.
        if not lead_id:
            self._log(lead_id, "validation", "fail", "Blank lead_id")
            row["queue"] = UNROUTED_QUEUE
            row["reason"] = "Blank lead_id, decision cannot be traced or replayed"
            row["next_step"] = "Hold in unrouted queue, fix the source payload"
            return self._finish(row, audit_start)
        payload_hash = hashlib.sha256(
            json.dumps(
                {k: str(v) for k, v in sorted(lead.items())},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        if lead_id in self.seen_lead_ids:
            seen_hash, seen_row = self.seen_lead_ids[lead_id]
            if seen_hash == payload_hash:
                self._log(
                    lead_id, "idempotent_replay", "pass",
                    "Same lead_id and payload already decided, returning "
                    "the original decision with no load change",
                )
                replay = dict(seen_row)
                for entry in self.audit[audit_start:]:
                    entry["audit_id"] = replay["audit_id"]
                return replay
            raise LeadConflictError(
                f"lead_id {lead_id} replayed with a different payload"
            )
        try:
            submitted = parse_submitted_at(submitted_at)
        except (TypeError, ValueError):
            self._log(
                lead_id, "validation", "fail",
                f"submitted_at {submitted_at or '(blank)'} is not a "
                "valid ISO timestamp",
            )
            return fail(
                UNROUTED_QUEUE,
                "Invalid submitted_at, no SLA clock can be set honestly",
                "Hold in unrouted queue, fix the timestamp, then re-run",
            )
        self._log(lead_id, "validation", "pass",
                  "lead_id present and submitted_at parses")

        # 2. Suppression. Personal high intent and role inboxes go to
        # manual review instead of being discarded.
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

        if registrable in PERSONAL_DOMAINS:
            if source in HIGH_INTENT_SOURCES:
                self._log(
                    lead_id, "suppression_personal_domain", "review",
                    f"Personal domain {registrable} with high intent "
                    f"source {source}, manual review instead of suppression",
                )
                return fail(
                    REVIEW_QUEUE,
                    "Personal email with high intent, company cannot be "
                    "matched automatically",
                    "Manual review within 4 business hours: identify the "
                    "company, ask for a work email, then route",
                )
            self._log(lead_id, "suppression_personal_domain", "fail",
                      f"Personal domain {registrable} with low intent "
                      f"source {source or '(blank)'} is suppressed")
            return fail(
                SUPPRESSION_QUEUE,
                "Personal email domain, company cannot be matched",
                "Ask for a work email or enrich the company domain before routing",
            )
        self._log(lead_id, "suppression_personal_domain", "pass",
                  f"Registrable domain {registrable} is not personal")

        if domain_column and registrable_domain(domain_column) != registrable:
            self._log(
                lead_id, "domain_column_match", "mismatch",
                f"Domain column {domain_column} does not match email domain "
                f"{mail_domain}, email domain wins",
            )
        else:
            self._log(lead_id, "domain_column_match", "pass",
                      "Domain column matches the email domain")

        is_existing_domain = registrable in self.existing_accounts
        if is_role_email(email) and not is_existing_domain:
            self._log(
                lead_id, "role_inbox", "review",
                f"Role inbox {email} is not a person and the domain is "
                "not an existing account",
            )
            return fail(
                REVIEW_QUEUE,
                "Role inbox, no named person to route or score",
                "Manual review: find the named contact or route to the "
                "account team, do not create a person task",
            )
        self._log(
            lead_id, "role_inbox", "pass",
            "Not a role inbox" if not is_role_email(email) else
            "Role inbox on an existing account domain, account owner "
            "handles it",
        )

        # 3. Duplicate email. Higher intent reopens to the first owner.
        normalised = normalize_email(email)
        repeat_of = None
        if normalised in self.seen_emails:
            first = self.seen_emails[normalised]
            if intent_points(source) > first["intent_points"] \
                    and first["owner"]:
                repeat_of = first
                self._log(
                    lead_id, "duplicate_email", "repeat_intent",
                    f"Email already seen on {first['lead_id']} at lower "
                    f"intent, new source {source} reopens routing to "
                    f"{first['owner']} with a fresh SLA",
                )
            elif intent_points(source) > first["intent_points"]:
                self._log(
                    lead_id, "duplicate_email", "repeat_after_fail",
                    f"Email already seen on {first['lead_id']} which did "
                    "not route, higher intent source routes fresh",
                )
            else:
                self._log(
                    lead_id, "duplicate_email", "fail",
                    f"Email already seen on {first['lead_id']} at equal "
                    "or higher intent",
                )
                return fail(
                    MERGE_QUEUE,
                    f"Duplicate email already seen on {first['lead_id']}, "
                    "merge into the first record",
                    "Merge into the first record, do not create a second task",
                )
        else:
            self._log(lead_id, "duplicate_email", "pass",
                      "Email has not been seen in this run")

        # Enrichment is attempted for every lead because it sets the SLA
        # cap and priority, but missing fields only block territory
        # routing. Continuity routing below does not need them.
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

        # 4. Continuity: repeat intent, existing account, cohesion.
        owner = ""
        assignment_type = ""
        reason = ""
        fallback_used = False
        is_existing = False
        is_cohesion = False

        if repeat_of is not None:
            owner, fallback_used, cover_note = self._continuity_owner(
                lead_id, repeat_of["owner"], submitted
            )
            assignment_type = "repeat_intent"
            is_existing = repeat_of["existing_account"]
            reason = (
                f"Higher intent repeat of {repeat_of['lead_id']}, "
                f"reopened to the original owner with a fresh SLA"
                f"{cover_note}"
            )
        elif is_existing_domain:
            is_existing = True
            account_owner = self.existing_accounts[registrable]
            self._log(
                lead_id, "existing_account", "match",
                f"Registrable domain {registrable} matches existing "
                f"account owner {account_owner}",
            )
            owner, fallback_used, cover_note = self._continuity_owner(
                lead_id, account_owner, submitted
            )
            assignment_type = "existing_account"
            reason = (
                "Existing account match on registrable domain beats "
                f"territory rule{cover_note}"
            )
        elif registrable in self.domain_owners:
            is_cohesion = True
            first_owner, first_lead = self.domain_owners[registrable]
            self._log(
                lead_id, "account_cohesion", "match",
                f"Registrable domain {registrable} was first routed "
                f"on {first_lead} to {first_owner}",
            )
            owner, fallback_used, cover_note = self._continuity_owner(
                lead_id, first_owner, submitted
            )
            assignment_type = "account_cohesion"
            reason = (
                f"Second contact from {registrable}, account cohesion "
                f"keeps the first owner from {first_lead}{cover_note}"
            )
        else:
            self._log(lead_id, "existing_account", "no_match",
                      f"Registrable domain {registrable} is not an "
                      "existing account")
            self._log(lead_id, "account_cohesion", "no_match",
                      f"Registrable domain {registrable} has no "
                      "earlier routed contact in this run")
            # 5. Territory needs segment and region. Fail closed.
            if not segment or not region:
                missing = " and ".join(
                    name for name, value in
                    (("segment", segment), ("region", region)) if not value
                )
                self._log(lead_id, "missing_fields", "fail",
                          f"Missing {missing} after enrichment and no "
                          "continuity match")
                return fail(
                    UNROUTED_QUEUE,
                    f"Missing {missing} after enrichment, no owner can be "
                    "assigned honestly",
                    "Hold in unrouted queue, enrich segment and region, then re-run",
                )
            self._log(lead_id, "missing_fields", "pass",
                      f"Segment {segment} and region {region} are known")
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
            score_now = priority_score(source, segment)
            owner, assignment_type, fallback_used, reason = (
                self._select_pool_owner(
                    lead_id, pool, segment, region, submitted, score_now
                )
            )

        # Register cohesion and load. Manager queue assignments are not
        # registered as domain owners, so a later contact from that
        # domain retries the pool instead of sticking to the queue.
        self._record_load(owner, submitted)
        if owner != MANAGER_QUEUE and registrable not in self.domain_owners:
            self.domain_owners[registrable] = (owner, lead_id)
        if normalised not in self.seen_emails or repeat_of is not None:
            self.seen_emails[normalised] = {
                "lead_id": lead_id,
                "intent_points": intent_points(source),
                "owner": owner if owner != MANAGER_QUEUE else "",
                "existing_account": is_existing,
            }

        owner_record = self.owners[owner]
        sla_hours = effective_sla_hours(source, segment, is_existing)
        holidays = self.holidays.get(owner_record.region, frozenset())
        due = add_business_hours(
            submitted, sla_hours, owner_record.timezone_name, holidays
        )
        self._log(
            lead_id, "sla_clock", "set",
            f"Intent {source} with segment cap for {segment or '(missing)'}"
            + (" and existing account cap" if is_existing else "")
            + f" gives {sla_hours} business hours on the owner clock "
            f"({owner_record.timezone_name}), due {format_utc(due)}",
        )
        score = priority_score(source, segment, is_existing, is_cohesion)
        self._log(
            lead_id, "priority_score", "set",
            "Intent points plus segment points"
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
        finished = self._finish(row, audit_start)
        self._remember(lead_id, lead, finished)
        return finished

    def _remember(self, lead_id, lead, row):
        if not lead_id or lead_id in self.seen_lead_ids:
            return
        payload_hash = hashlib.sha256(
            json.dumps(
                {k: str(v) for k, v in sorted(lead.items())},
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        self.seen_lead_ids[lead_id] = (payload_hash, dict(row))

    def _continuity_owner(self, lead_id, named_owner, submitted):
        """Existing account, cohesion and repeat intent owner.

        Continuity assignments bypass pool capacity by design, because
        splitting an account across owners is the failure being avoided.
        They still count toward owner load. If the named owner is out,
        the named backup covers, provided the backup is not also out.
        If both are out, the manager queue owns it: naming an absent
        backup as cover is how hot leads die quietly.
        """
        record = self.owners[named_owner]
        if record.is_out(self._local_day(named_owner, submitted)):
            backup = record.backup
            backup_record = self.owners.get(backup)
            if backup_record is not None and backup != named_owner \
                    and not backup_record.is_out(
                        self._local_day(backup, submitted)):
                self._log(
                    lead_id, "owner_availability", "fallback",
                    f"{named_owner} is out of office, named backup "
                    f"{backup} covers",
                )
                return backup, True, (
                    f", named backup covers because {named_owner} is out "
                    "of office"
                )
            self._log(
                lead_id, "owner_availability", "manager_escalation",
                f"{named_owner} and named backup {backup} are both out "
                "of office, escalating to the manager queue",
            )
            return MANAGER_QUEUE, True, (
                f", escalated to the manager queue because {named_owner} "
                f"and backup {backup} are both out of office"
            )
        self._log(
            lead_id, "owner_availability", "pass",
            f"{named_owner} is available, daily load before assignment "
            f"{self._daily_load(named_owner, submitted)} of capacity "
            f"{record.capacity} (continuity assignment)",
        )
        return named_owner, False, ""

    def _pick(self, lead_id, candidates, pool_key, submitted, score):
        """Choose one owner from available candidates by policy."""
        if self.policy == "round_robin":
            pointer = self.pool_pointers.get(pool_key, 0)
            # candidates arrive in pool order; rotation advances past
            # the chosen owner so the next lead starts after them.
            chosen = candidates[0]
            full_pool = self.pools.get(pool_key) or candidates
            self.pool_pointers[pool_key] = (
                full_pool.index(chosen) + 1
            ) % len(full_pool)
            return chosen, "strict round robin rotation"
        if self.policy == "senior_first" and score >= SENIOR_FIRST_THRESHOLD:
            chosen = min(
                candidates,
                key=lambda name: (
                    -self.owners[name].seniority,
                    self._load_ratio(name, submitted),
                    candidates.index(name),
                ),
            )
            return chosen, (
                f"senior_first policy, priority {score} goes to the most "
                f"senior available owner (seniority "
                f"{self.owners[chosen].seniority})"
            )
        chosen = min(
            candidates,
            key=lambda name: (
                self._load_ratio(name, submitted),
                candidates.index(name),
            ),
        )
        return chosen, "least weighted load share"

    def _select_pool_owner(self, lead_id, pool, segment, region,
                           submitted, score):
        """Pool assignment with overflow and manager escalation."""
        pool_key = (segment, region)
        unavailable = []
        available = []
        ordered_pool = pool
        if self.policy == "round_robin" and pool:
            pointer = self.pool_pointers.get(pool_key, 0) % len(pool)
            ordered_pool = pool[pointer:] + pool[:pointer]
        for name in ordered_pool:
            reason_out = self._unavailable_reason(name, submitted)
            if reason_out:
                unavailable.append(reason_out)
            else:
                available.append(name)
        if available:
            chosen, how = self._pick(
                lead_id, available, pool_key, submitted, score
            )
            # One absent owner in a pool of six is normal operations,
            # not a fallback. Fallback means at least half the pool
            # was unavailable when the lead landed.
            fallback_used = len(unavailable) * 2 >= len(pool)
            self._log(
                lead_id, "owner_selection",
                "fallback" if fallback_used else "pass",
                f"Chose {chosen} by {how}, daily load before assignment "
                f"{self._daily_load(chosen, submitted)}"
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
                f"Territory rule: {segment} plus {region}, {how}",
            )

        # Whole pool unavailable: overflow pool, then manager queue.
        overflow = self.overflow_pools.get(segment, [])
        overflow_available = [
            name for name in overflow
            if not self._unavailable_reason(name, submitted)
        ]
        if overflow_available:
            chosen = min(
                overflow_available,
                key=lambda name: (
                    self._load_ratio(name, submitted),
                    overflow_available.index(name),
                ),
            )
            self._log(
                lead_id, "owner_selection", "overflow",
                f"Whole {segment} plus {region} pool unavailable "
                f"({'; '.join(unavailable)}), overflow owner {chosen} "
                "covers on their own clock",
            )
            return (
                chosen, "overflow", True,
                f"Whole {segment} plus {region} pool unavailable "
                f"({'; '.join(unavailable)}), overflow pool covers",
            )
        self._log(
            lead_id, "owner_selection", "manager_escalation",
            "Whole pool unavailable and no overflow cover: "
            + "; ".join(unavailable),
        )
        return (
            MANAGER_QUEUE, "manager_escalation", True,
            f"Whole {segment} plus {region} pool unavailable "
            f"({'; '.join(unavailable)}), escalated to manager queue",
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
        max_daily = {}
        for (name, _day), count in self.daily_loads.items():
            max_daily[name] = max(max_daily.get(name, 0), count)
        utilisation = {}
        for name, record in sorted(self.owners.items()):
            if name == MANAGER_QUEUE:
                continue
            utilisation[name] = round(
                max_daily.get(name, 0) / self._weighted_daily_capacity(name),
                3,
            )
        return {
            "pools": pools,
            "pool_spread": spread,
            "owner_loads": dict(sorted(self.loads.items())),
            "max_daily_load": dict(sorted(max_daily.items())),
            "max_daily_utilisation": utilisation,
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
        "repeat_intent": sum(
            row["assignment_type"] == "repeat_intent" for row in rows
        ),
        "overflow": sum(
            row["assignment_type"] == "overflow" for row in rows
        ),
        "fallback": sum(row["fallback_used"] == "yes" for row in rows),
        "manager_escalations": sum(
            row["assignment_type"] == "manager_escalation" for row in rows
        ),
        "suppression_fails": sum(
            row["queue"] == SUPPRESSION_QUEUE for row in rows
        ),
        "review_fails": sum(row["queue"] == REVIEW_QUEUE for row in rows),
        "duplicate_merges": sum(row["queue"] == MERGE_QUEUE for row in rows),
        "unrouted_fails": sum(row["queue"] == UNROUTED_QUEUE for row in rows),
    }


def evaluate_escalations(rows, router, at):
    """Escalation state per routed lead at a given instant.

    Assumes no first touch has been recorded. ON_TRACK under 75 percent
    of the owner clock elapsed, AT_RISK at 75 percent or more, BREACHED
    at or past the SLA due time. A breach escalates to the manager queue
    and reassigns to the named backup, or to the manager queue itself
    when the backup is out of office at the evaluation instant.
    """
    at = parse_submitted_at(at)
    items = []
    for row in rows:
        if row["status"] != "ROUTED":
            continue
        owner = row["owner"]
        record = router.owners.get(owner)
        tz = record.timezone_name if record else "UTC"
        holidays = router.holidays.get(record.region, frozenset()) \
            if record else frozenset()
        backup = row["backup"]
        submitted = parse_submitted_at(row["submitted_at"])
        due = parse_utc_text(row["sla_due_utc"])
        total = business_hours_between(submitted, due, tz, holidays)
        elapsed = business_hours_between(submitted, at, tz, holidays)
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
            backup_out = backup_record is not None and backup_record.is_out(
                at.astimezone(backup_record.tz).date()
            )
            if backup and backup != owner and backup_record is not None \
                    and not backup_out:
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
        "synthetic_notice": DUMMY_NOTICE,
        "summary": summarise(rows),
        "fairness_report": router.fairness_report(),
        "escalation_snapshot": {
            "at_utc": format_utc(parse_submitted_at(at)),
            "assumption": (
                "Synthetic snapshot. No first touch is recorded for any "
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
        "# Inbound routing synthetic artefact: curated run log",
        "",
        DUMMY_NOTICE,
        "",
        "## Result",
        f"- Leads in: {summary['leads']}",
        f"- Routed: {summary['routed']}",
        f"- Failed closed: {summary['failed']}",
        f"- Existing account assignments: {summary['existing_account']}",
        f"- Account cohesion assignments: {summary['account_cohesion']}",
        f"- Repeat intent reopenings: {summary['repeat_intent']}",
        f"- Overflow assignments: {summary['overflow']}",
        f"- Fallback assignments: {summary['fallback']}",
        f"- Manager queue escalations at routing: "
        f"{summary['manager_escalations']}",
        f"- Suppression fails: {summary['suppression_fails']}",
        f"- Manual review fails: {summary['review_fails']}",
        f"- Duplicate merges: {summary['duplicate_merges']}",
        f"- Unrouted fails: {summary['unrouted_fails']}",
        "",
        "## Precedence order tested",
        "1. Validation and idempotent replay by lead_id.",
        "2. Suppression: invalid email, disposable domain, competitor "
        "domain. Personal high intent and role inboxes go to manual "
        "review, not the bin.",
        "3. Duplicate email merges at equal or lower intent. Higher "
        "intent reopens to the original owner with a fresh SLA.",
        "4. Existing account match on registrable domain, subdomains "
        "included, then account cohesion. Continuity does not need "
        "segment or region. Owner and backup both out escalates to "
        "the manager queue.",
        "5. Enrichment: segment from employee count bands, region from "
        "the country map. Still missing fails closed for territory.",
        "6. Territory pool by segment plus region, weighted daily "
        "capacity, out of office owners skipped, overflow pool before "
        "manager escalation.",
        "7. Unknown territory fails closed. No owner is guessed.",
        "",
        "## Fairness report (synthetic owner loads)",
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
        "EMEA Enterprise Owner 1 (dummy) is out of office in this "
        "curated run, so that pool shows fallback load on the pool "
        "partner. Capacity is per business day; see the scale report "
        "for utilisation across 2,400 synthetic leads.",
        "",
        "## Escalation snapshot",
        "",
        f"Synthetic snapshot at {snapshot['at_utc']}. "
        f"{snapshot['assumption']}",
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
        "CRM: precedence, suppression with a review path for hot "
        "personal leads, repeat intent reopening, enrichment fills, "
        "fallback, daily capacity, owner clocks in real timezones, "
        "escalation states and an audit entry for every rule "
        "evaluation. It does not prove inbound routing has been run "
        "at volume. The data is synthetic and labelled synthetic "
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
