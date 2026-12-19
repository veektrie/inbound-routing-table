"""Dummy inbound routing artefact. All leads are fictional and labelled dummy.
Rules are illustrative, built to test routing logic, not a client system.
"""
import csv, json
from datetime import datetime, timedelta, timezone

# Owner table: (segment, region) -> owner, SLA hours
OWNERS = {
    ("mid-market", "EMEA"): ("Owner A (dummy)", 4),
    ("mid-market", "AMER"): ("Owner B (dummy)", 4),
    ("enterprise", "EMEA"): ("Owner C (dummy)", 2),
    ("enterprise", "AMER"): ("Owner D (dummy)", 2),
    ("smb", "EMEA"): ("Pooled queue (dummy)", 24),
    ("smb", "AMER"): ("Pooled queue (dummy)", 24),
}
EXISTING_ACCOUNTS = {"existingco.invalid": "Account owner E (dummy)"}  # existing account wins over territory
NOW = datetime(2026, 12, 16, 14, 30, tzinfo=timezone.utc)

def load_leads(path=None):
    """Load dummy leads from dummy_leads.csv next to this file."""
    import pathlib
    path = pathlib.Path(path) if path else pathlib.Path(__file__).parent / "dummy_leads.csv"
    with open(path, newline="") as f:
        return [(r["lead_id"], r["name"], r["company"], r["domain"], r["email"],
                 r["segment"], r["region"], r["source"]) for r in csv.DictReader(f)]


LEADS = load_leads()

def route(lead, seen_emails):
    lid,name,company,domain,email,segment,region,source = lead
    base = {"lead_id":lid,"company":company,"segment":segment or "(missing)","region":region or "(missing)","source":source}
    # Fail closed checks first
    if email in seen_emails:
        return {**base,"status":"FAIL","owner":"","sla_due_utc":"","next_step":"Merge into first record, do not create a second task","reason":"Duplicate email already routed in this run"}
    if not segment or not region:
        return {**base,"status":"FAIL","owner":"","sla_due_utc":"","next_step":"Hold in unrouted queue, enrich segment and region, then re-run","reason":"Missing segment or region, no owner can be assigned honestly"}
    if domain in ("gmail.com","yahoo.com","hotmail.com"):
        return {**base,"status":"FAIL","owner":"","sla_due_utc":"","next_step":"Ask for work email or enrich company domain before routing","reason":"Personal email domain, company cannot be matched"}
    seen_emails.add(email)
    if domain in EXISTING_ACCOUNTS:
        owner, sla = EXISTING_ACCOUNTS[domain], 4
        reason = "Existing account match beats territory rule"
    elif (segment, region) in OWNERS:
        owner, sla = OWNERS[(segment, region)]
        reason = f"Territory rule: {segment} + {region}"
    else:
        return {**base,"status":"FAIL","owner":"","sla_due_utc":"","next_step":"Hold in unrouted queue, add a territory rule for this segment and region, then re-run","reason":f"No territory rule for {segment} + {region}, fail closed instead of guessing an owner"}
    due = (NOW + timedelta(hours=sla)).strftime("%Y-%m-%d %H:%M UTC")
    return {**base,"status":"ROUTED","owner":owner,"sla_due_utc":due,"next_step":f"Owner contacts within {sla}h, log first touch","reason":reason}

def main():
    seen=set(); rows=[route(l,seen) for l in LEADS]
    with open("run-log.csv","w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    routed=sum(r["status"]=="ROUTED" for r in rows); failed=len(rows)-routed
    lines=["# Inbound routing dummy artefact: run log","","All leads, companies, owners and domains are dummy. Built 16 December 2026 to test routing logic before writing, not a client system and not real inbound volume.","","## Rules tested","1. Existing account owner beats territory.","2. Territory is segment plus region. No segment or no region means no owner.","3. Personal email domain cannot be matched to a company, so it fails closed.","4. Duplicate email merges into the first record. No second task.","5. Every routed lead gets an owner, an SLA clock, and a next step. Every failed lead gets a fallback queue and a plain reason.","","## Result",f"- Leads in: {len(rows)}",f"- Routed: {routed}",f"- Failed closed: {failed} (duplicate, missing fields, personal domain)","","## Log",""]
    for r in rows:
        lines.append(f"- {r['lead_id']} {r['company']} ({r['segment']}, {r['region']}, {r['source']}): **{r['status']}**" + (f" to {r['owner']}, SLA due {r['sla_due_utc']}." if r['status']=='ROUTED' else ".") + f" {r['reason']}. Next: {r['next_step']}.")
    lines += ["","## What this proves and what it does not","It proves the table can be tested: owner, clock, fallback and failure reasons exist before any lead arrives. It does not prove Victory has run inbound routing at volume, and the article must say dummy artefact, labelled, until real proof exists.",""]
    open("run-log.md","w").write("\n".join(lines))
    print(json.dumps({"leads":len(rows),"routed":routed,"failed":failed},indent=2))
    for r in rows: print(r["lead_id"],r["status"],r["owner"] or "-",r["reason"])

if __name__=="__main__": main()
