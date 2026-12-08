---
description: Inspects F5 Distributed Cloud (F5XC / Volterra) WAF security events and access logs — lists blocked events, top IPs/signatures/paths/countries, searches requests and status codes in the access_log (by status, method, path, host, IP, request id), filters by namespace/LB/domain, and exports a consolidated host x IP x rule report (CSV/XLSX). Use when asked to "see WAF blocks", "why did the WAF block this", "list F5 security events", "top blocked IPs", "search the access log", "find requests/status codes in F5", "which requests return 403/5xx", "investigate a false positive in F5XC", or to prepare WAF bypass evidence.
allowed-tools: Bash, Read
---

# F5XC WAF — Inspect (security events + access log, read-only)

Driver: `~/.claude/skills/f5xc-waf-inspect/f5xc_waf.py` (Python 3 stdlib; `openpyxl` only for `--xlsx`). It only issues read queries. Never print or echo the token.

## Environment

| Variable | Value |
|---|---|
| `F5XC_TOKEN` | API token, sent as `Authorization: APIToken $F5XC_TOKEN` |
| `F5XC_TENANT` | `https://<tenant>.console.ves.volterra.io` (or just `<tenant>`) |

If a variable is missing the driver aborts with a clear message. User-scope variables only reach processes started after they were set; if the session was opened earlier, inject them for the call instead of asking the user to paste the token.

## Usage

```bash
D=~/.claude/skills/f5xc-waf-inspect/f5xc_waf.py
python $D namespaces                          # list namespaces
python $D lbs -n <ns>                         # HTTP LBs + vh_name for --lb
python $D events --hours 24                   # blocks, all namespaces
python $D events -n <ns> --lb ves-io-http-loadbalancer-<lb> --hours 6
python $D events --src-ip 1.2.3.4 --action all
python $D events --hours 168 --all --host "*.example.com,api.example.org" > out.tsv
python $D top --hours 24                      # top src_ip, LB, country, bot, risk, signatures, path
python $D top --by signatures,src_ip -n <ns>
python $D report --hours 168 --all --host "*.example.com" --out rel.csv --xlsx rel.xlsx
python $D access -n <ns> --host "*.example.com" --status 5xx --hours 6      # access_log: requests + status codes
python $D access -n <ns> --status 403,429 --method POST --path "/api/*"     # 403/429 on POST /api/*
python $D access --req-id <uuid> --hours 24                                 # one request by id
python $D access-top -n <ns> --host "*.example.com" --status 4xx,5xx --limit 500   # top rsp_code/host/path/IP/country/details
python $D events --raw --limit 5              # raw JSON (inspect real fields)
python $D events --dry-run -n <ns>            # show the request, do not send
```

`events` output: `time | action | ns | authority | vh_name | src_ip | country | method | path | rsp_code | sec_event_name | signatures | violations | bot | risk reasons`. Totals go to stderr (`total_hits` vs sample).

`access` queries the **access log** (`/access_logs`, one line per request that reached the LB) and prints: `time | rsp_code | method | authority | path | src_ip | country | rsp_code_details | waf_action | sec_event_type | duration | vh_name | ns | req_id`. `--status` takes `403`, `403,429`, `4xx`/`5xx` (class) or a regex like `4..`; `--method`, `--path` (glob), `--host`, `--src-ip`, `--req-id`, `--lb` narrow further. `access --all` aborts when more than `--max-events` (default 20000) requests match: the access log is huge (millions per hour), always filter.

`report` writes one row per (host, source IP, rule): host, namespace, IP, country, city, ASN/org, blocks, max/avg score (`risk_score_info.score`), risk, attack type, rule violated (`SIG <id> name` / `VIOL` / `BOT` / `CAMPAIGN`), reason (`req_risk_reasons`, the F5 AI verdict), context, WAF policy, mode, first/last seen, methods, response codes, top paths. CSV is `;`-separated utf-8-sig (Excel). `--xlsx` adds a Summary sheet (totals, rankings, top IPs, false-positive candidates) and a Report sheet (filter, frozen header, score >= 90 red, FP/score < 30 yellow). `matching_info` (payload excerpt, may contain personal data) is never exported; only `events --raw` shows it.

## Investigation flow

1. `top` to see concentration (IP, signature, path).
2. `events` filtered by LB/host/IP; `--raw` for the full signature/violation.
3. Classify each rule: real attack (keep blocked) vs false positive (candidate for exclusion). The AI verdict and a low score are hints, not proof.
4. A WAF bypass applies to ALL traffic reaching that endpoint, not only the caller: only request it for signatures the application owner attested the app is immune to. Exclusions are configured in the console / by the security team, never by this skill.
5. Report evidence (hits, window, IPs) and state what was not verified.

## Gotchas

- `top` aggregates over the fetched sample (`--limit`, max 500 per namespace); `total_hits` is the real total. For big windows narrow with `--host`/`--lb` or use `--all`.
- `--host` (glob, comma-separated) filters server-side via `authority=~"..."` regex and again client-side. `--all` paginates via scroll (`/app_security/events/scroll`).
- `--all` with `top` over 7 days can take > 2 minutes: run in the background, or dump with `events` and aggregate afterwards.
- `--ns all` iterates every namespace; ones the token cannot read (HTTP 403) are skipped with a warning on stderr.
- **WAF-blocked requests did not show up in the access log**: in a check of 8 blocked events, none of their `req_id`s were in `access_logs` (5 of those had complete, non-truncated lists for the same IP/host). Use `events` for WAF blocks and `access` for what the LB served. Do not infer "no block" from an empty `access` result.
- A 403 in the access log is not necessarily a WAF block: `rsp_code_details=ext_authz_denied` is a service-policy/authorization denial. Blocked WAF events themselves can carry `rsp_code` 200.
- `access` total_hits is the real total (millions/hour without filters); `access-top` aggregates only the fetched sample (`--limit`, max 500) — filter first.
- Heavy access-log queries (24 h with broad filters) can return HTTP 504 `upstream request timeout`; the driver retries once on 502/503/504, then asks to narrow `--hours`/`--host`/`--status`.
- A load balancer's `vh_name` may not match the domain: filter by `authority`, not by LB.
- `sec_event_type=waf_sec_event` also contains bot-defense blocks (`bot_info` set, `signatures` empty).
- `total_hits` comes back as a string; the driver casts it.
- In PowerShell, python's stderr shows as `NativeCommandError`; redirect `2>&1` to a file or use a POSIX shell.
- Event JSON can contain control characters in paths (attack payloads); the XLSX writer strips them because Excel rejects them.

## Verification status

Verified against a real tenant: `namespaces`, `lbs`, `events` (incl. `--raw`, `--host`, `--all`), `top`, `report` (CSV and `--xlsx`), `access` (`--status` as code/list/class/regex, `--method`, `--path`, `--host`, `--lb`, `--req-id`, `--src-ip`, `--raw`, `--max-events` guard), `access-top`. Not exercised: `--action all`, `access --all` below the guard.
