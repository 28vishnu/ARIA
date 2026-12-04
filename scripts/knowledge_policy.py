"""Source/licence policy for the knowledge builder: what may enter a pack, and why/why not.

* ALLOWED_LICENSES is an allowlist of normalised licence ids. Anything else is rejected at build time.
* Non-commercial / no-derivatives / unknown / all-rights-reserved licences are always rejected.
* SOURCE_POLICY records, for each source in brain/knowledge/source_registry.json, the build decision.
  These decisions are the developer's reading of each source's published terms and are marked
  verified=False: they are NOT legal advice. The owner must re-check the live terms before a build.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ALLOWED_LICENSES = {
    "CC0-1.0", "CC-BY-4.0", "CC-BY-3.0", "CC-BY-SA-4.0", "CC-BY-SA-3.0", "CC-BY-SA-2.5", "CC-BY-SA-3.0-IGO",
    "PUBLIC-DOMAIN", "US-GOV-PD", "PSF-2.0", "MIT", "BSD-3-Clause", "Apache-2.0", "OGL-UK-3.0",
}
_DENY = re.compile(r"\b(nc|non[- ]?commercial|nd|no[- ]?deriv\w*|all rights reserved|proprietary|unknown|varies)\b", re.I)
_ALIASES = {
    "cc0": "CC0-1.0", "cc0 1.0": "CC0-1.0", "public domain": "PUBLIC-DOMAIN", "pd": "PUBLIC-DOMAIN",
    "us government public domain": "US-GOV-PD", "psf": "PSF-2.0", "psf license": "PSF-2.0",
    "mit": "MIT", "apache 2.0": "Apache-2.0", "apache-2.0": "Apache-2.0", "bsd-3-clause": "BSD-3-Clause",
}


def normalize_license(text: str) -> str:
    """'CC BY-SA 4.0' -> 'CC-BY-SA-4.0'. Unrecognised text is returned upper-cased and later rejected."""
    t = (text or "").strip()
    low = t.lower()
    if low in _ALIASES:
        return _ALIASES[low]
    m = re.fullmatch(r"cc[- ]by(?:[- ](sa))?[- ](\d\.\d)(?:[- ](igo))?", low)
    if m:
        return "CC-BY" + ("-SA" if m.group(1) else "") + f"-{m.group(2)}" + ("-IGO" if m.group(3) else "")
    return t.upper().replace(" ", "-")


def validate_license(text: str) -> tuple[bool, str]:
    """(ok, reason). Rejects empty, NC/ND/unknown, and anything not on the allowlist."""
    if not (text or "").strip():
        return False, "no licence recorded"
    lic = normalize_license(text)
    if lic in ALLOWED_LICENSES:
        return True, lic
    if _DENY.search(text) or re.search(r"-(NC|ND)(-|$)", lic):
        return False, f"licence {text!r} is non-commercial/no-derivatives/unknown"
    return False, f"licence {text!r} is not on the allowlist"


@dataclass(frozen=True)
class SourcePolicy:
    decision: str        # INGEST_CANDIDATE | METADATA_ONLY | CATALOGUE_ONLY | DENIED
    license: str         # intended licence id (must be re-verified)
    trust_tier: int      # 1 = official/authoritative, 2 = curated community, 3 = community Q&A
    official: bool
    domains: tuple
    size_hint: str
    note: str
    verified: bool = False


C, M, K, D = "INGEST_CANDIDATE", "METADATA_ONLY", "CATALOGUE_ONLY", "DENIED"
SOURCE_POLICY: dict[str, SourcePolicy] = {
    "wikipedia": SourcePolicy(C, "CC-BY-SA-4.0", 2, False, ("*",), "Simple English dump: a few hundred MB compressed; full English: tens of GB (use --titles)", "Attribution + link to each article; share-alike applies to the text."),
    "wikipedia_rest": SourcePolicy(C, "CC-BY-SA-4.0", 2, False, ("*",), "live API, per request", "Live lookups only with JARVIS_ENABLE_WEB=1; same attribution rules."),
    "wikidata": SourcePolicy(C, "CC0-1.0", 2, False, ("*",), "full dump is very large: take a small subset", "Structured facts; subset only."),
    "wikidata_sparql": SourcePolicy(C, "CC0-1.0", 2, False, ("*",), "live service", "Live lookups only with JARVIS_ENABLE_WEB=1; respect the query service limits."),
    "stackexchange": SourcePolicy(C, "CC-BY-SA-4.0", 3, False, ("computer_science", "mathematics_statistics"), "per-site dumps; large for big sites", "Per-post licence and author attribution required; verify the dump licence for the dump date."),
    "openstax": SourcePolicy(C, "CC-BY-4.0", 1, True, ("physics", "chemistry", "biology", "mathematics_statistics", "economics_finance", "history_civilization"), "per-book, tens of MB each", "Most books are CC BY; a few carry different licences: check each book page."),
    "pubmed": SourcePolicy(M, "CC0-1.0", 1, True, ("medicine_health",), "metadata only", "Titles/IDs/links only. Abstracts can be publisher copyright; PMC open-access articles only where each carries an allowlisted licence."),
    "gutenberg": SourcePolicy(C, "PUBLIC-DOMAIN", 1, False, ("languages_literature", "history_civilization", "philosophy_psychology"), "per book, ~0.1-2 MB", "Public domain in the US per work; honour Project Gutenberg's trademark/licence rules for redistribution."),
    "openalex": SourcePolicy(M, "CC0-1.0", 2, False, ("*",), "metadata only", "Metadata is CC0; abstracts excluded."),
    "codingdocs": SourcePolicy(K, "", 2, False, ("computer_science",), "n/a", "Too generic: choose specific documentation sets with explicit licences instead."),
    "rss_feeds": SourcePolicy(D, "", 3, False, (), "n/a", "News/feeds: excerpts only, rights stay with the publisher (the old 215-document store is BBC items with unknown licence)."),
    "mdn_docs": SourcePolicy(C, "CC-BY-SA-2.5", 1, True, ("computer_science",), "tens of MB for selected areas", "Mozilla-authored text is CC BY-SA; code samples are CC0. Verify per page."),
    "govdata": SourcePolicy(K, "", 1, True, ("law_government", "economics_finance", "geography_earth"), "dataset-specific", "Each dataset needs its own licence record; add datasets one by one."),
    "unesco": SourcePolicy(K, "", 1, True, ("education_exam", "culture_society"), "n/a", "Licences vary by publication; ingest only items that carry CC BY-SA 3.0 IGO or CC BY."),
    "nasa": SourcePolicy(C, "US-GOV-PD", 1, True, ("astronomy_space", "physics", "environment_general"), "selected pages", "NASA-created text is generally public domain; third-party media/images are excluded."),
    "who": SourcePolicy(D, "", 1, True, ("medicine_health",), "n/a", "Most WHO publications are CC BY-NC-SA: non-commercial, rejected by policy."),
    "nist": SourcePolicy(C, "US-GOV-PD", 1, True, ("cybersecurity", "engineering_technology"), "selected publications", "US-government works are generally public domain; per-document notices must be checked."),
    "arxiv": SourcePolicy(M, "CC0-1.0", 2, False, ("*",), "metadata only", "Metadata is CC0; abstracts/full text stay with authors, so only titles, ids and links."),
    "devdocs": SourcePolicy(K, "", 2, False, ("computer_science",), "n/a", "Aggregator of many licences: use the upstream projects' own docs instead."),
    "python_docs": SourcePolicy(C, "PSF-2.0", 1, True, ("computer_science",), "tens of MB", "PSF licence: keep the copyright notice and licence text."),
    "esa": SourcePolicy(K, "", 1, True, ("astronomy_space",), "n/a", "Terms differ per item; ingest only items with an explicit allowlisted licence."),
}

# Safety framing for medicine/health content (applied by the knowledge engine at answer time).
MEDICAL_DOMAIN = "medicine_health"


def registry_ids() -> list[str]:
    return list(json.loads((ROOT / "brain" / "knowledge" / "source_registry.json").read_text())["sources"])


def policy_report() -> list[dict]:
    rows = []
    for sid in registry_ids():
        p = SOURCE_POLICY.get(sid)
        if p is None:
            rows.append(dict(source=sid, decision="UNREVIEWED", license="", note="no policy decision recorded"))
            continue
        ok = p.license and validate_license(p.license)[0]
        decision = p.decision if (p.decision != C or ok) else K
        rows.append(dict(source=sid, decision=decision, license=p.license, tier=p.trust_tier, size=p.size_hint,
                         note=p.note, verified=p.verified))
    return rows


# Keyword -> taxonomy domain, for documents that arrive without a domain.
DOMAIN_KEYWORDS = {
    "astronomy_space": ("planet", "star", "galaxy", "orbit", "telescope", "nasa", "space", "astronomy", "comet"),
    "physics": ("force", "energy", "momentum", "quantum", "relativity", "electric", "magnetic", "newton", "voltage"),
    "chemistry": ("molecule", "element", "chemical", "acid", "periodic", "reaction", "compound", "atom"),
    "biology": ("cell", "dna", "gene", "species", "evolution", "photosynthesis", "organism", "protein"),
    "mathematics_statistics": ("theorem", "matrix", "derivative", "integral", "probability", "equation", "prime"),
    "computer_science": ("algorithm", "data structure", "database", "network", "compiler", "software", "programming"),
    "cybersecurity": ("encryption", "vulnerability", "malware", "phishing", "firewall", "authentication", "exploit"),
    "artificial_intelligence": ("machine learning", "neural network", "artificial intelligence", "training data"),
    "engineering_technology": ("circuit", "transistor", "engineering", "sensor", "voltage", "resistor"),
    "history_civilization": ("empire", "revolution", "ancient", "dynasty", "war", "medieval", "century"),
    "geography_earth": ("continent", "river", "mountain", "ocean", "climate", "latitude", "volcano", "capital"),
    "economics_finance": ("inflation", "gdp", "market", "supply", "demand", "interest rate", "trade"),
    "languages_literature": ("novel", "poem", "author", "grammar", "literature", "shakespeare"),
    "law_government": ("constitution", "parliament", "law", "court", "government", "election"),
    "medicine_health": ("disease", "symptom", "treatment", "vaccine", "infection", "diagnosis", "medicine"),
}
DOMAIN_ALIASES = {"programming": "computer_science", "mathematics": "mathematics_statistics",
                  "math": "mathematics_statistics", "science": "", "cs": "computer_science"}


def classify_domain(title: str, text: str, given: str = "") -> str:
    given = DOMAIN_ALIASES.get((given or "").lower(), given or "")
    if given:
        return given
    hay = f"{title} {text[:600]}".lower()
    best, score = "", 0
    for dom, kws in DOMAIN_KEYWORDS.items():
        n = sum(1 for k in kws if k in hay)
        if n > score:
            best, score = dom, n
    return best or "general"
