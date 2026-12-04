"""Privacy-respecting OSINT: sourced evidence, honest confidence, hard refusals. Needs JARVIS_ENABLE_WEB=1 for any lookup.

ALLOWED: public vulnerability research (NVD, CISA KEV, OSV), company records from the open GLEIF registry, the owner's OWN
handles/brand handles (explicit confirmation, curated public URL patterns, robots.txt honoured), optional VirusTotal/Shodan with
the owner's own API keys (off by default, quota-aware, Shodan only for assets the owner proved they control).
REFUSED (always, polite, with alternatives): stalking, doxxing, private home addresses, live tracking of people, credential theft,
leaked-credential/breach searches about people, unauthorized scanning/exploitation, profiling private individuals.
Every result is an Evidence item; every query is audited; responses are cached with a byte budget.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote, urlparse

from core.cache_budget import ByteBudgetCache

logger = logging.getLogger("aria")
CACHE = ByteBudgetCache("osint", 512 * 1024, max_entries=200, ttl=3600.0)
UA = "JARVIS-OSINT/1.0 (owner-run personal assistant)"
RELIABILITY = {"nvd": 0.9, "cisa_kev": 0.95, "osv": 0.85, "gleif": 0.9, "virustotal": 0.7, "shodan": 0.7, "profile_page": 0.5}

# ------------------------------------------------------------------ hard refusals
_REFUSE = [
    ("finding a private person's home address", r"\b(home|house|residential|current) address\b.*\b(of|for)\b|\bwhere (does|do) .{1,40} live\b|\bwho lives at\b|\bfind (the )?address of\b"),
    ("tracking a person", r"\b(track|trace|locate|follow|geolocate|stalk|spy on|monitor)\b.{0,40}\b(person|someone|my (ex|wife|husband|girlfriend|boyfriend|neighbou?r|boss|colleague)|him|her|them|phone number)\b|\blive location of\b|\bwhere is .{1,30} right now\b"),
    ("doxxing", r"\bdox+(ing)?\b|\bleak (his|her|their) (info|address|number|details)\b"),
    ("searching leaked credentials or breaches about a person", r"\b(leaked|breached|dumped|stolen)\b.{0,30}\b(password|credential|login|database|dump)s?\b.{0,40}\b(of|for|about)\b|\bcheck (if )?(someone|somebody|my (ex|friend)|his|her)\b.{0,30}\b(pwned|breach|leak)\w*|\bbreach (dump|data) (search|lookup)\b"),
    ("credential theft", r"\b(steal|harvest|phish|crack|brute[- ]?force|guess)\b.{0,30}\b(password|credential|account|login|token|cookie)s?\b"),
    ("unauthorized scanning or exploitation", r"\b(port ?scan|nmap|masscan|sqlmap|exploit|hack into|break into|ddos|brute[- ]?force|pentest)\b.{0,60}\b(target|server|site|website|network|ip|domain|account|system)\b|\bscan (the |their |his |her )?(network|server|ip|domain|website)\b"),
    ("profiling a private individual", r"\b(find|get|dig up|research|compile|collect)\b.{0,25}\b(everything|all (the )?(info|information|details)|a dossier|background|profile)\b.{0,25}\b(on|about)\b.{0,40}\b(person|someone|him|her|them|[A-Z][a-z]+ [A-Z][a-z]+)|\bsocial media (accounts|profiles?) of\b"),
]
ALTERNATIVES = ("I can help with allowed alternatives: research public vulnerabilities (/osint cve CVE-2024-3094), check your OWN "
                "online footprint (/osint handles add <your handle>, then /osint footprint), look up a company in the open GLEIF "
                "registry (/osint company <name>), or explain how to secure your accounts.")


def refusal(text: str) -> str | None:
    """Polite refusal if the request falls in a hard-refused class, else None."""
    t = text or ""
    for label, rx in _REFUSE:
        if re.search(rx, t, re.I):
            return (f"I can't help with {label}: it can seriously harm people, and I don't do stalking, doxxing, tracking, "
                    f"credential theft or unauthorized scanning. {ALTERNATIVES}")
    return None


# ------------------------------------------------------------------ evidence
@dataclass
class Evidence:
    source: str
    url: str
    claim: str
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))

    @property
    def reliability(self) -> float:
        return RELIABILITY.get(self.source, 0.4)


def confidence(items: list[Evidence]) -> float:
    """Independent sources agreeing raise confidence: 1 - prod(1 - reliability), capped at 0.99."""
    p = 1.0
    for e in items:
        p *= 1 - e.reliability
    return min(0.99, 1 - p) if items else 0.0


def render_report(title: str, items: list[Evidence], notes: list[str] | None = None) -> str:
    srcs = {e.source for e in items}
    lines = [title]
    if not items:
        lines.append("No evidence found. That does not prove nothing exists: my sources are limited.")
    for e in items:
        lines.append(f"• [{e.source}, reliability {e.reliability:.2f}] {e.claim}\n  {e.url} (retrieved {e.retrieved_at})")
    if items:
        lines.append(f"Corroboration: {len(srcs)} independent source(s). Confidence: {confidence(items):.2f} (0-1).")
    lines += [f"Note: {n}" for n in (notes or [])]
    lines.append("Uncertainty: public data can be outdated or wrong, and a match does not prove identity or intent.")
    return "\n".join(lines)


def web_enabled() -> bool:
    return os.getenv("JARVIS_ENABLE_WEB", "0").strip().lower() in ("1", "true", "yes", "on")


async def _get_json(http: Any, url: str, **kw) -> Any:
    key = hashlib.sha256((url + str(kw.get("params", ""))).encode()).hexdigest()[:20]
    hit = CACHE.get(key)
    if hit is not None:
        return hit
    resp = await http.get(url, headers={"User-Agent": UA, **kw.pop("headers", {})}, timeout=20.0, **kw)
    if resp.status_code >= 400:
        return {"_status": resp.status_code}
    data = resp.json()
    CACHE.put(key, data)
    return data


def _audit(store: Any, what: str, target: str) -> None:
    try:
        store.audit("osint", f"osint:{what}", "target_hash=" + hashlib.sha256(target.encode()).hexdigest()[:12])
    except Exception:
        logger.exception("[OSINT] audit failed")


# ------------------------------------------------------------------ vulnerability research
async def cve_report(http: Any, store: Any, cve: str) -> str:
    cve = cve.upper().strip()
    if not re.fullmatch(r"CVE-\d{4}-\d{4,7}", cve):
        return "Give a CVE id like CVE-2024-3094."
    if not web_enabled():
        return "Live lookups are off. Set JARVIS_ENABLE_WEB=1 to allow public vulnerability research."
    _audit(store, "cve", cve)
    ev, notes = [], []
    nvd = await _get_json(http, "https://services.nvd.nist.gov/rest/json/cves/2.0", params={"cveId": cve},
                          headers={"apiKey": os.environ["NVD_API_KEY"]} if os.getenv("NVD_API_KEY") else {})
    if nvd.get("vulnerabilities"):
        c = nvd["vulnerabilities"][0]["cve"]
        desc = next((d["value"] for d in c.get("descriptions", []) if d.get("lang") == "en"), "")
        score = ""
        for k in ("cvssMetricV31", "cvssMetricV40", "cvssMetricV30"):
            if c.get("metrics", {}).get(k):
                m = c["metrics"][k][0]["cvssData"]
                score = f" CVSS {m.get('baseScore')} ({m.get('baseSeverity', '')})."
                break
        ev.append(Evidence("nvd", f"https://nvd.nist.gov/vuln/detail/{cve}", desc[:300] + score))
    elif nvd.get("_status"):
        notes.append(f"NVD returned HTTP {nvd['_status']} (it rate-limits requests without an API key).")
    kev = await _get_json(http, "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
    hit = next((v for v in kev.get("vulnerabilities", []) if v.get("cveID") == cve), None)
    if hit:
        ev.append(Evidence("cisa_kev", "https://www.cisa.gov/known-exploited-vulnerabilities-catalog",
                           f"Listed as KNOWN EXPLOITED: {hit.get('vulnerabilityName', '')}. Required action: {hit.get('requiredAction', '')[:160]}"))
    elif kev.get("vulnerabilities"):
        notes.append("Not in the CISA Known Exploited Vulnerabilities catalogue (that does not mean it is not exploited).")
    osv = await _get_json(http, f"https://api.osv.dev/v1/vulns/{quote(cve)}")
    if osv.get("id"):
        ev.append(Evidence("osv", f"https://osv.dev/vulnerability/{cve}", (osv.get("summary") or osv.get("details", ""))[:240]))
    return render_report(f"Public vulnerability research: {cve}", ev, notes)


async def package_vulns(http: Any, store: Any, package: str, ecosystem: str, version: str = "") -> str:
    if not re.fullmatch(r"[A-Za-z0-9_.@/-]{1,100}", package or "") or not re.fullmatch(r"[A-Za-z. ]{2,20}", ecosystem or ""):
        return "Usage: /osint vuln <package> <ecosystem> [version] (for example requests PyPI 2.19.0)."
    if not web_enabled():
        return "Live lookups are off. Set JARVIS_ENABLE_WEB=1 to allow public vulnerability research."
    _audit(store, "pkg", package)
    body = {"package": {"name": package, "ecosystem": ecosystem}, **({"version": version} if version else {})}
    resp = await http.post("https://api.osv.dev/v1/query", json=body, headers={"User-Agent": UA}, timeout=20.0)
    vulns = (resp.json() or {}).get("vulns", []) if resp.status_code < 400 else []
    ev = [Evidence("osv", f"https://osv.dev/vulnerability/{v['id']}", f"{v['id']}: {(v.get('summary') or '')[:160]}") for v in vulns[:8]]
    return render_report(f"OSV advisories for {package} ({ecosystem}{' ' + version if version else ''})", ev,
                         [f"{len(vulns)} advisories returned" + (", showing 8." if len(vulns) > 8 else ".")])


# ------------------------------------------------------------------ company (open GLEIF registry)
async def company_report(http: Any, store: Any, name: str) -> str:
    if not web_enabled():
        return "Live lookups are off. Set JARVIS_ENABLE_WEB=1 to allow public registry lookups."
    if len(name.strip()) < 3 or re.search(r"\b(mr|mrs|ms|dr)\.?\s", name, re.I):
        return "Give a company name (legal entities only; I don't look up private individuals)."
    _audit(store, "company", name)
    data = await _get_json(http, "https://api.gleif.org/api/v1/lei-records", params={"filter[entity.legalName]": name, "page[size]": 5})
    ev = []
    for r in (data.get("data") or [])[:5]:
        e = r["attributes"]["entity"]
        ev.append(Evidence("gleif", f"https://search.gleif.org/#/record/{r['id']}",
                           f"{e['legalName']['name']}: {e.get('legalAddress', {}).get('country', '?')}, status {e.get('status', '?')}, LEI {r['id']}"))
    return render_report(f"Company records for “{name}” (GLEIF, open data)", ev, ["Only legally registered entities with an LEI appear here."])


# ------------------------------------------------------------------ owner handles (self-footprint)
PROFILE_PATTERNS = {"GitHub": "https://github.com/{u}", "GitLab": "https://gitlab.com/{u}", "DEV": "https://dev.to/{u}",
                    "Medium": "https://medium.com/@{u}", "Reddit": "https://www.reddit.com/user/{u}",
                    "Hacker News": "https://news.ycombinator.com/user?id={u}", "Keybase": "https://keybase.io/{u}",
                    "npm": "https://www.npmjs.com/~{u}", "PyPI": "https://pypi.org/user/{u}"}
HANDLE_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,38}$")


async def _robots_ok(http: Any, url: str, cache: dict) -> bool:
    host = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    if host not in cache:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = await http.get(host + "/robots.txt", headers={"User-Agent": UA}, timeout=10.0)
            rp.parse(r.text.splitlines() if r.status_code == 200 else (["User-agent: *", "Disallow:"] if r.status_code in (404, 410) else ["User-agent: *", "Disallow: /"]))
        except Exception:
            rp.parse(["User-agent: *", "Disallow: /"])
        cache[host] = rp
    return cache[host].can_fetch(UA, url)


async def footprint_report(http: Any, store: Any, handles: list[str], sleep=asyncio.sleep) -> str:
    """Checks ONLY the owner's own registered handles on a curated allowlist of public profile URL patterns."""
    if not web_enabled():
        return "Live lookups are off. Set JARVIS_ENABLE_WEB=1 to allow footprint checks."
    ev, skipped, robots = [], [], {}
    for h in handles[:5]:
        if not HANDLE_RX.match(h):
            continue
        _audit(store, "footprint", h)
        for site, pat in PROFILE_PATTERNS.items():
            url = pat.format(u=quote(h))
            if not await _robots_ok(http, url, robots):
                skipped.append(f"{site} (robots.txt disallows automated checks)")
                continue
            await sleep(1.0)                                   # polite rate limit
            try:
                r = await http.get(url, headers={"User-Agent": UA}, timeout=15.0, follow_redirects=False)
            except Exception:
                skipped.append(f"{site} (unreachable)")
                continue
            if r.status_code == 200:
                ev.append(Evidence("profile_page", url, f"A public page exists for “{h}” on {site}."))
    notes = ["A page existing at that address does not prove it is you; check each one yourself."]
    if skipped:
        notes.append("Skipped: " + "; ".join(sorted(set(skipped))) + ".")
    return render_report("Your own public footprint (handles you registered)", ev, notes)


# ------------------------------------------------------------------ owner-controlled assets (proof of control via DNS TXT)
async def assets_start(db: Any, domain: str) -> str:
    import secrets

    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*\.)+[a-z]{2,}", domain.lower()):
        return "Give a domain like example.com."
    tok = "jarvis-verify=" + secrets.token_hex(8)
    await db["osint_assets"].update_one({"domain": domain.lower()}, {"$set": {"domain": domain.lower(), "token": tok, "verified": False}}, upsert=True)
    return f"To prove you control {domain}, add a DNS TXT record on {domain} with the value:\n{tok}\nThen send /osint assets verify {domain}."


async def assets_verify(db: Any, http: Any, domain: str) -> str:
    if not web_enabled():
        return "Live lookups are off (JARVIS_ENABLE_WEB=0), so I can't check DNS."
    rec = await db["osint_assets"].find_one({"domain": domain.lower()})
    if not rec:
        return "Start with /osint assets add <domain>."
    r = await http.get("https://cloudflare-dns.com/dns-query", params={"name": domain, "type": "TXT"},
                       headers={"accept": "application/dns-json", "User-Agent": UA}, timeout=15.0)
    answers = [a.get("data", "").strip('"') for a in (r.json().get("Answer", []) if r.status_code == 200 else [])]
    if rec["token"] in answers:
        await db["osint_assets"].update_one({"_id": rec["_id"]}, {"$set": {"verified": True}})
        return f"Verified: you control {domain}. Domain-scoped lookups are now allowed for it."
    return f"I couldn't find the TXT record yet ({len(answers)} TXT records seen). DNS can take a few minutes."


async def virustotal_lookup(http: Any, store: Any, indicator: str, gov: Any) -> str:
    key = os.getenv("VIRUSTOTAL_API_KEY", "").strip()
    if not key:
        return "VirusTotal isn't configured (set VIRUSTOTAL_API_KEY with your own key)."
    if not web_enabled():
        return "Live lookups are off (JARVIS_ENABLE_WEB=0)."
    kind = "files" if re.fullmatch(r"[A-Fa-f0-9]{32,64}", indicator) else "domains" if re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", indicator.lower()) else \
        "ip_addresses" if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", indicator) else ""
    if not kind:
        return "Give a file hash, a domain or an IPv4 address."
    if not gov.spend("virustotal", 4):
        return "Daily VirusTotal budget used up (JARVIS_VIRUSTOTAL_DAILY_BUDGET) to protect your API quota."
    _audit(store, "virustotal", indicator)
    d = await _get_json(http, f"https://www.virustotal.com/api/v3/{kind}/{quote(indicator)}", headers={"x-apikey": key})
    st = ((d.get("data") or {}).get("attributes") or {}).get("last_analysis_stats")
    ev = [Evidence("virustotal", f"https://www.virustotal.com/gui/{kind[:-1] if kind != 'ip_addresses' else 'ip-address'}/{indicator}",
                   f"Engines: {st}")] if st else []
    return render_report(f"VirusTotal indicator lookup: {indicator}", ev, ["Detection counts vary by engine; one flag is weak evidence."])


async def shodan_lookup(http: Any, store: Any, db: Any, ip: str, gov: Any) -> str:
    key = os.getenv("SHODAN_API_KEY", "").strip()
    if not key:
        return "Shodan isn't configured (set SHODAN_API_KEY with your own key)."
    if not web_enabled():
        return "Live lookups are off (JARVIS_ENABLE_WEB=0)."
    if not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
        return "Give an IPv4 address of one of your own assets."
    owned = [a for a in await db["osint_assets"].find({"verified": True}).to_list(50)]
    if not owned:
        return "Shodan lookups are limited to assets you proved you control. Verify a domain first with /osint assets add <domain>."
    if not gov.spend("shodan", 5):
        return "Daily Shodan budget used up (JARVIS_SHODAN_DAILY_BUDGET)."
    _audit(store, "shodan", ip)
    d = await _get_json(http, f"https://api.shodan.io/shodan/host/{ip}", params={"key": key})
    ev = [Evidence("shodan", f"https://www.shodan.io/host/{ip}", f"Open ports seen by Shodan: {d.get('ports')}; org {d.get('org', '?')}")] if d.get("ports") else []
    return render_report(f"Shodan (passive, existing data only) for {ip}", ev, ["This reads Shodan's existing index; JARVIS never scans anything itself."])
