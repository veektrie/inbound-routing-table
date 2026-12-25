"""Seeded synthetic scale data for the inbound routing artefact.

Everything here is synthetic and labelled synthetic. The generator
rates below are author-chosen inputs to a simulation, not market
findings: the routed mix, breach rates and leakage figures the
reports produce are consequences of these inputs plus the stated
assumptions in assumptions.json. See docs/DATA_CARD.md.

Deterministic: the same seed always produces the same leads and the
same org, so every number in the reports can be reproduced with one
command.
"""

import csv
import pathlib
import random
from datetime import date, datetime, time, timedelta, timezone

from router import (
    MANAGER_QUEUE,
    REGION_TIMEZONES,
    Owner,
    Router,
)

BASE_DIR = pathlib.Path(__file__).parent
DATA_DIR = BASE_DIR / "data"

# 20 business days from Monday 2026-11-02.
START_DATE = date(2026, 11, 2)
BUSINESS_DAYS = 20

# Pool sizes are deliberately uneven and demand is skewed, so capacity
# actually binds in the tight pools. A simulation where nothing ever
# fills up cannot separate routing policies.
POOL_SIZES = {
    ("enterprise", "EMEA"): 4, ("enterprise", "AMER"): 5,
    ("enterprise", "APAC"): 3, ("enterprise", "LATAM"): 2,
    ("mid-market", "EMEA"): 5, ("mid-market", "AMER"): 6,
    ("mid-market", "APAC"): 4, ("mid-market", "LATAM"): 3,
    ("smb", "EMEA"): 6, ("smb", "AMER"): 7,
    ("smb", "APAC"): 5, ("smb", "LATAM"): 3,
}
DAILY_CAPACITY = {"enterprise": 2, "mid-market": 3, "smb": 5}
OVERFLOW_PER_SEGMENT = 2
ACCOUNT_OWNERS = 8
EXISTING_ACCOUNT_COUNT = 40

SEGMENT_WEIGHTS = {"smb": 45, "mid-market": 35, "enterprise": 20}
REGION_WEIGHTS = {"AMER": 42, "EMEA": 32, "APAC": 17, "LATAM": 9}
SOURCE_WEIGHTS = {
    "newsletter": 22, "content download": 26, "webinar": 18,
    "pricing page": 14, "demo request": 14, "partner referral": 6,
}
REGION_COUNTRIES = {
    "EMEA": ["DE", "GB", "FR", "ES", "IE", "NL", "SE", "IT", "NG", "ZA", "AE"],
    "AMER": ["US", "US", "US", "CA", "MX"],
    "APAC": ["JP", "AU", "SG", "IN", "NZ", "KR"],
    "LATAM": ["BR", "AR", "CL", "CO"],
}
EMPLOYEE_RANGES = {
    "smb": (3, 49), "mid-market": (50, 999), "enterprise": (1000, 20000),
}

# Generator defect and shape rates. These are inputs, not findings.
RATE_PERSONAL = 0.04
RATE_DISPOSABLE = 0.01
RATE_COMPETITOR = 0.005
RATE_INVALID = 0.005
RATE_ROLE = 0.02
RATE_DUPLICATE = 0.03
RATE_SECOND_CONTACT = 0.08
RATE_EXISTING_ACCOUNT = 0.06
RATE_MISSING_SEGMENT = 0.12
RATE_MISSING_REGION = 0.10
RATE_OUT_OF_HOURS = 0.18
# Three campaign burst days carry 1.8x the daily volume.
BURST_DAY_INDEXES = (4, 11, 16)
BURST_MULTIPLIER = 1.8


def business_day_list(start=START_DATE, count=BUSINESS_DAYS):
    days = []
    cursor = start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def build_scale_org(seed=42, extra_owners=None, absence_multiplier=1.0):
    """Owners, pools, overflow pools and existing accounts at scale.

    extra_owners maps (segment, region) to a count of additional
    fully ramped owners, for capacity what-if analysis.
    absence_multiplier scales out-of-office windows for the stressed
    scenario.
    """
    days = business_day_list()
    owners = {}
    pools = {}
    extra_owners = extra_owners or {}

    def make_owner(name, segment, region, backup, extra=False):
        # Seeded per owner name, so adding an owner in a what-if does
        # not reshuffle every other owner's ramp and absence. Extra
        # owners are fully ramped with no absence window, as labelled.
        if extra:
            return Owner(
                name=name, capacity=DAILY_CAPACITY[segment],
                backup=backup, region=region,
                timezone_name=REGION_TIMEZONES[region],
                weight=1.0, seniority=2,
            )
        rng = random.Random(f"org:{seed}:{name}")
        roll = rng.random()
        if roll < 0.15:
            weight, seniority = 0.5, 1
        elif roll < 0.40:
            weight, seniority = 0.75, 2
        else:
            weight, seniority = 1.0, rng.choice((2, 2, 3))
        windows = []
        if rng.random() < 0.55 * absence_multiplier:
            start = rng.choice(days)
            length = rng.randint(1, 5)
            windows.append((start, start + timedelta(days=length - 1)))
        return Owner(
            name=name,
            capacity=DAILY_CAPACITY[segment],
            backup=backup,
            region=region,
            timezone_name=REGION_TIMEZONES[region],
            weight=weight,
            seniority=seniority,
            ooo_windows=tuple(windows),
        )

    for (segment, region), size in sorted(POOL_SIZES.items()):
        total = size + extra_owners.get((segment, region), 0)
        label = {"enterprise": "Enterprise", "mid-market": "Mid-Market",
                 "smb": "SMB"}[segment]
        names = [
            f"{region} {label} Owner {n} (synthetic)"
            for n in range(1, total + 1)
        ]
        pools[(segment, region)] = names
        for index, name in enumerate(names):
            owners[name] = make_owner(
                name, segment, region, names[(index + 1) % total],
                extra=index >= size,
            )

    overflow_pools = {}
    for segment in ("enterprise", "mid-market", "smb"):
        label = {"enterprise": "Enterprise", "mid-market": "Mid-Market",
                 "smb": "SMB"}[segment]
        names = [
            f"{label} Overflow Owner {n} (synthetic)"
            for n in range(1, OVERFLOW_PER_SEGMENT + 1)
        ]
        overflow_pools[segment] = names
        for index, name in enumerate(names):
            owners[name] = make_owner(
                name, segment, "EMEA", names[(index + 1) % len(names)]
            )

    account_names = [
        f"Account Owner {chr(65 + n)} (synthetic)"
        for n in range(ACCOUNT_OWNERS)
    ]
    account_regions = ["EMEA", "AMER", "APAC", "LATAM"]
    for index, name in enumerate(account_names):
        region = account_regions[index % len(account_regions)]
        owners[name] = Owner(
            name=name,
            capacity=4,
            backup=account_names[(index + 1) % ACCOUNT_OWNERS],
            region=region,
            timezone_name=REGION_TIMEZONES[region],
            weight=1.0,
            seniority=3,
        )
    existing_accounts = {
        f"existing{index:03d}.invalid": account_names[index % ACCOUNT_OWNERS]
        for index in range(1, EXISTING_ACCOUNT_COUNT + 1)
    }
    owners[MANAGER_QUEUE] = Owner(
        name=MANAGER_QUEUE, capacity=999, backup=MANAGER_QUEUE,
    )
    return owners, pools, overflow_pools, existing_accounts


def make_router(seed=42, policy="weighted_fairness", **org_kwargs):
    owners, pools, overflow_pools, existing_accounts = build_scale_org(
        seed=seed, **org_kwargs
    )
    return Router(
        owners=owners, pools=pools, existing_accounts=existing_accounts,
        overflow_pools=overflow_pools, policy=policy,
    )


def _weighted_choice(rng, weights):
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def generate_leads(count=2400, seed=42):
    """Deterministic synthetic leads over 20 business days.

    Returns a list of dicts in the same shape as dummy_leads.csv.
    Company domains use .invalid so nothing here can be mistaken for
    a real company. Rates are the RATE_* constants above.
    """
    rng = random.Random(f"leads:{seed}")
    days = business_day_list()
    # Daily volumes with campaign bursts, normalised to the count.
    day_weights = [
        BURST_MULTIPLIER if index in BURST_DAY_INDEXES else 1.0
        for index in range(len(days))
    ]
    leads = []
    seen_people = []  # (email, segment, region, source) for duplicates
    seen_domains = []  # (domain, segment, region) for second contacts
    company_counter = 0

    for index in range(1, count + 1):
        day = rng.choices(days, weights=day_weights)[0]
        segment = _weighted_choice(rng, SEGMENT_WEIGHTS)
        region = _weighted_choice(rng, REGION_WEIGHTS)
        source = _weighted_choice(rng, SOURCE_WEIGHTS)
        country = rng.choice(REGION_COUNTRIES[region])
        low, high = EMPLOYEE_RANGES[segment]
        employee_count = rng.randint(low, high)

        roll = rng.random()
        if roll < RATE_EXISTING_ACCOUNT:
            account = rng.randint(1, EXISTING_ACCOUNT_COUNT)
            domain = f"existing{account:03d}.invalid"
            if rng.random() < 0.25:
                domain = f"eu.{domain}"
            company = f"Existing Account {account:03d} (synthetic)"
            email = f"person{index}@{domain}"
        elif roll < RATE_EXISTING_ACCOUNT + RATE_SECOND_CONTACT \
                and seen_domains:
            domain, segment, region = rng.choice(seen_domains)
            country = rng.choice(REGION_COUNTRIES[region])
            low, high = EMPLOYEE_RANGES[segment]
            employee_count = rng.randint(low, high)
            company = f"Company {domain.split('.')[0]} (synthetic)"
            email = f"person{index}@{domain}"
        else:
            company_counter += 1
            domain = f"company{company_counter:05d}.invalid"
            company = f"Company {company_counter:05d} (synthetic)"
            email = f"person{index}@{domain}"
            seen_domains.append((domain, segment, region))

        defect = rng.random()
        if defect < RATE_DUPLICATE and seen_people:
            email, _seg, _reg, _src = rng.choice(seen_people)
            # Half of duplicates arrive at higher intent than a typical
            # first touch, which exercises repeat intent reopening.
            if rng.random() < 0.5:
                source = rng.choice(("demo request", "pricing page"))
        elif defect < RATE_DUPLICATE + RATE_PERSONAL:
            email = f"person{index}@" + rng.choice(
                ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com")
            )
            domain = email.rsplit("@", 1)[1]
        elif defect < RATE_DUPLICATE + RATE_PERSONAL + RATE_DISPOSABLE:
            email = f"person{index}@mailinator.com"
            domain = "mailinator.com"
        elif defect < RATE_DUPLICATE + RATE_PERSONAL + RATE_DISPOSABLE \
                + RATE_COMPETITOR:
            email = f"person{index}@competitor.invalid"
            domain = "competitor.invalid"
        elif defect < RATE_DUPLICATE + RATE_PERSONAL + RATE_DISPOSABLE \
                + RATE_COMPETITOR + RATE_INVALID:
            email = f"person{index}.invalid-email"
        elif defect < RATE_DUPLICATE + RATE_PERSONAL + RATE_DISPOSABLE \
                + RATE_COMPETITOR + RATE_INVALID + RATE_ROLE:
            role = rng.choice(("info", "sales", "hello", "contact"))
            email = f"{role}@{domain}"

        if "@" in email and "." in email.rsplit("@", 1)[1]:
            seen_people.append((email, segment, region, source))

        segment_out = segment
        employee_out = str(employee_count)
        if rng.random() < RATE_MISSING_SEGMENT:
            segment_out = ""
            if rng.random() < 0.20:
                employee_out = ""
        region_out = region
        country_out = country
        if rng.random() < RATE_MISSING_REGION:
            region_out = ""
            if rng.random() < 0.15:
                country_out = ""

        if rng.random() < RATE_OUT_OF_HOURS:
            # Evening, night or weekend submission in UTC terms.
            submitted_day = day + timedelta(days=rng.choice((0, 0, 1, 2)))
            hour = rng.choice((18, 19, 20, 21, 22, 23, 0, 1, 2, 3, 4, 5))
        else:
            submitted_day = day
            hour = rng.randint(7, 17)
        submitted = datetime.combine(
            submitted_day, time(hour, rng.randint(0, 59)),
            tzinfo=timezone.utc,
        )

        leads.append({
            "lead_id": f"S{index:05d}",
            "name": f"Synthetic Person {index}",
            "company": company,
            "domain": domain,
            "email": email,
            "segment": segment_out,
            "region": region_out,
            "country": country_out,
            "employee_count": employee_out,
            "source": source,
            "submitted_at": submitted.strftime("%Y-%m-%dT%H:%M:%SZ"),
        })

    leads.sort(key=lambda lead: (lead["submitted_at"], lead["lead_id"]))
    return leads


LEAD_FIELDS = [
    "lead_id", "name", "company", "domain", "email", "segment", "region",
    "country", "employee_count", "source", "submitted_at",
]


def write_leads_csv(leads, path=None):
    path = pathlib.Path(path) if path else DATA_DIR / "synthetic_leads.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=LEAD_FIELDS)
        writer.writeheader()
        writer.writerows(leads)
    return path


def main():
    leads = generate_leads()
    path = write_leads_csv(leads)
    owners, pools, overflow_pools, existing = build_scale_org()
    print(f"Wrote {len(leads)} synthetic leads to {path}")
    print(f"Pools: {len(pools)}, pool owners: "
          f"{sum(len(names) for names in pools.values())}, "
          f"overflow owners: "
          f"{sum(len(names) for names in overflow_pools.values())}, "
          f"existing accounts: {len(existing)}, "
          f"owners total: {len(owners)}")


if __name__ == "__main__":
    main()
