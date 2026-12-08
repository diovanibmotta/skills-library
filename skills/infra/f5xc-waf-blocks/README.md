# f5xc-waf-blocks

Read-only inspection of WAF blocks in **F5 Distributed Cloud (F5XC / Volterra)**: list blocked security events, rank top IPs/signatures/paths/countries, filter by namespace, HTTP load balancer, domain or source IP, and export a consolidated **host × IP × rule** report (CSV/XLSX) with location, risk score and the rule that caused each block.

Typical use: understand why legitimate traffic is being blocked and build the evidence needed to request a WAF bypass (or to confirm a block is a real attack).

## Trigger

```
/f5xc-waf-blocks
```

Also auto-loads on requests such as "see WAF blocks", "top blocked IPs", "investigate an F5XC false positive".

## Installation

The skill is a `SKILL.md` plus a Python driver. Copy both into the same folder:

```bash
mkdir -p ~/.claude/skills/f5xc-waf-blocks
cp f5xc-waf-blocks.md ~/.claude/skills/f5xc-waf-blocks/SKILL.md
cp f5xc_waf.py        ~/.claude/skills/f5xc-waf-blocks/
```

Windows (PowerShell):

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills\f5xc-waf-blocks" | Out-Null
Copy-Item f5xc-waf-blocks.md "$HOME\.claude\skills\f5xc-waf-blocks\SKILL.md"
Copy-Item f5xc_waf.py        "$HOME\.claude\skills\f5xc-waf-blocks\"
```

Requirements: Python 3.8+ (stdlib only). `openpyxl` is optional, needed only for `--xlsx`.

## Configuration

Two environment variables, read at every call (no config file, nothing is persisted):

| Variable | Value |
|---|---|
| `F5XC_TOKEN` | F5XC API token. Sent as `Authorization: APIToken $F5XC_TOKEN`. Needs read access to the namespaces you want to inspect. |
| `F5XC_TENANT` | `https://<tenant>.console.ves.volterra.io`, or just `<tenant>`. |

Set them as user-level variables so every session sees them:

```powershell
[Environment]::SetEnvironmentVariable('F5XC_TENANT','https://<tenant>.console.ves.volterra.io','User')
[Environment]::SetEnvironmentVariable('F5XC_TOKEN','<token>','User')
```

```bash
export F5XC_TENANT="https://<tenant>.console.ves.volterra.io"
export F5XC_TOKEN="<token>"
```

Processes started before the variables were set do not see them; restart the terminal/app. The token is never printed or logged (`--dry-run` masks it).

## Behavior

All commands are read-only (`GET` for namespaces/LBs, `POST` for the security-events query).

| Command | What it does |
|---|---|
| `namespaces` | Lists tenant namespaces. |
| `lbs [-n ns]` | Lists HTTP load balancers and their `vh_name`. |
| `events` | Lists events, newest first: `time \| action \| ns \| authority \| vh_name \| src_ip \| country \| method \| path \| rsp_code \| sec_event_name \| signatures \| violations \| bot \| risk reasons`. |
| `top` | Counts the top 10 values per field (`src_ip, vh_name, country, bot, risk, signatures, req_path, app_firewall_name` by default; any event key via `--by`). |
| `report` | One row per (host, source IP, rule) as CSV, optionally XLSX. |

Options:

| Flag | Meaning |
|---|---|
| `-n, --ns` | Namespace, or `all` (default). Namespaces the token cannot read (HTTP 403) are skipped with a warning. |
| `--hours` | Time window, default 24. |
| `--action` | `block` (default), `allow`, `report`, `all`. |
| `--lb` | Filter by `vh_name`. |
| `--host` | Filter by `authority`, glob, comma-separated (`"*.example.com,api.example.org"`). Applied server-side (regex) and client-side. |
| `--src-ip` | Filter by source IP. |
| `--limit` | Events per namespace per page (max 500). |
| `--all` | Paginate via scroll until every event in the window is fetched. |
| `--by` | Fields for `top`. |
| `--raw` | Print raw event JSON (includes `matching_info`, the payload excerpt). |
| `--out`, `--xlsx` | `report` outputs. |
| `--dry-run` | Print the request (token masked) without sending. |

### `report` output

Columns: `host, namespace, src_ip, country, city, asn_org, blocks, score_max, score_avg, risk, attack_type, rule_violated, reason, context, waf_policy, mode, first_seen, last_seen, methods, rsp_code, top_paths`.

- `rule_violated`: `SIG <id> <name>`, `VIOL <name>`, `BOT <name> (<classification>)`, `CAMPAIGN <name>`; multiple matches joined by ` ; `.
- `score_*`: F5 `risk_score_info.score` (0–100).
- `reason`: the F5 AI verdict (`req_risk_reasons`), e.g. "triggered signatures are false positives".
- CSV: `;` separator, UTF-8 with BOM (opens in Excel).
- XLSX: `Summary` sheet (totals, rankings by host/attack type/country/rule, top 15 IPs, false-positive candidates) and `Report` sheet (filters, frozen header, score ≥ 90 in red, AI-FP or score < 30 in yellow).
- The payload excerpt (`matching_info`) is deliberately **not** exported, since it can contain personal data.

```bash
python ~/.claude/skills/f5xc-waf-blocks/f5xc_waf.py report \
  --hours 168 --all --host "*.example.com,api.example.org" \
  --out waf.csv --xlsx waf.xlsx
```

## Notes and limits

- `top` aggregates the fetched sample; without `--all` it is capped at `--limit` per namespace. `total_hits` (stderr) is the real total.
- `--all` over long windows is slow (minutes); run it in the background.
- A WAF **bypass applies to all traffic** reaching the endpoint, not just your client. Request it only for signatures the application owner attested the app is not vulnerable to. This skill gathers evidence; it never changes WAF configuration.
- `sec_event_type=waf_sec_event` also includes bot-defense blocks (`signatures` empty, `bot_info` set).
- The driver sends tenant data only to the tenant URL you configure.

## Verification

Exercised against a real tenant: `namespaces`, `lbs`, `events` (`--raw`, `--host`, `--all`), `top`, `report` (CSV and `--xlsx`). Not exercised: `--lb`, `--src-ip`, `--action all`.
