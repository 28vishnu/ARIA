# OSINT tool evaluation (license, limits, cost, legal risk)

Policy first: JARVIS only does sourced, privacy-respecting research. It refuses stalking, doxxing, private home-address
discovery, live tracking of people, credential theft, leaked-credential/breach searches about people, unauthorized
scanning/exploitation and profiling of private individuals. Everything needs `JARVIS_ENABLE_WEB=1`, is rate-limited,
cached, robots.txt-aware and audited. Licence/limit figures below come from my knowledge of each project; **verify the
current terms before relying on them**.

| Tool / source | Used how | Licence / terms (verify) | Rate limits | Resource cost | Legal / ethical risk |
|---|---|---|---|---|---|
| NVD API | CVE details (built in) | US-government data, public | ~5 requests/30 s without a key, more with a free key (`NVD_API_KEY`) | tiny | low |
| CISA KEV | known-exploited check (built in) | US-government data, public | none documented; cached 1 h | ~1 MB JSON, cached | low |
| OSV.dev | advisories by CVE/package (built in) | data under open licences (CC0/CC-BY by source) | generous, no key | tiny | low |
| GLEIF API | company records by legal name (built in) | CC0 open data | public API, be polite | tiny | low (legal entities only) |
| Built-in handle checker | the OWNER's own handles over 9 curated public URL patterns | each site's terms apply; robots.txt honoured; 1 req/s | self-imposed | tiny | low only for your own or your organization's handles; the code refuses anything else |
| Sherlock | not bundled. Mass username search over hundreds of sites | MIT (verify) | none; sends many requests | Python + network; unsuitable for 512 MB bursts | **high if pointed at other people**; allowed only for your own handles. local-full optional subprocess if installed (not wired by default) |
| Maigret | not bundled. Builds profiles from usernames | MIT (verify) | none; heavy crawling | heavy | **high**: dossier building; same rule as Sherlock |
| VirusTotal | optional indicator lookups (hash/domain/IP) with YOUR key | VT API terms: free key is for non-commercial personal use, check current terms | ~4 requests/min and a daily cap on the free key; JARVIS enforces `JARVIS_VIRUSTOTAL_DAILY_BUDGET` (default 4) | tiny, cached | low; never uploads files |
| Shodan | optional passive host lookup with YOUR key, only for assets you proved you control (DNS TXT proof) | Shodan API terms; free tier is very limited | per plan; `JARVIS_SHODAN_DAILY_BUDGET` (default 5) | tiny | low (reads Shodan's existing index; JARVIS never scans) |
| OWASP Amass | **not implemented**. Would be passive enumeration, local-full only, only for domains you proved you control | Apache-2.0 (verify) | depends on data sources/keys | heavy; unsuitable for render-free | **high** if misused (active mode, brute force are forbidden); not part of render-free |

Evidence model: every item has source, URL, retrieval time and a source reliability (NVD 0.90, CISA KEV 0.95, OSV 0.85,
GLEIF 0.90, VirusTotal/Shodan 0.70, profile page 0.50). Confidence = 1 - product(1 - reliability) over independent
sources, capped at 0.99, and every report states its uncertainty.
