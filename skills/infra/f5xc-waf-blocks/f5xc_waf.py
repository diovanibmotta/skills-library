#!/usr/bin/env python3
"""Inspect WAF blocks in F5 Distributed Cloud (F5XC). Read-only. Stdlib only (openpyxl only for --xlsx).

Env: F5XC_TOKEN (API token), F5XC_TENANT (https://<tenant>.console.ves.volterra.io or just the tenant name).
"""
import argparse, collections, json, os, sys, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone


def tenant_url():
    t = os.environ.get("F5XC_TENANT", "").strip().rstrip("/")
    if not t:
        sys.exit("ERROR: set F5XC_TENANT (e.g. https://<tenant>.console.ves.volterra.io)")
    if not t.startswith("http"):
        t = f"https://{t}.console.ves.volterra.io"
    return t


def call(method, path, body=None, dry=False):
    url = tenant_url() + path
    data = json.dumps(body).encode() if body is not None else None
    if dry:
        print(f"{method} {url}\nAuthorization: APIToken ***\n{json.dumps(body, indent=2) if body else ''}")
        return None
    tok = os.environ.get("F5XC_TOKEN")
    if not tok:
        sys.exit("ERROR: set F5XC_TOKEN")
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"APIToken {tok}", "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} on {method} {path}: {e.read().decode(errors='replace')[:400]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Network/VPN/proxy error on {url}: {e.reason}")


def namespaces(dry=False):
    r = call("GET", "/api/web/namespaces", dry=dry)
    return [i["name"] for i in (r or {}).get("items", [])]


def fetch_events(ns, a, dry=False):
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=a.hours)
    labels = ['sec_event_type="waf_sec_event"']
    if a.action != "all":
        labels.append(f'action="{a.action}"')
    if a.lb:
        labels.append(f'vh_name="{a.lb}"')
    if a.src_ip:
        labels.append(f'src_ip="{a.src_ip}"')
    hosts = [h for h in (a.host or "").split(",") if h]
    if hosts:
        import re
        rx = "|".join(re.escape(h).replace(r"\*", ".*") for h in hosts)
        labels.append('authority=~"' + rx + '"')
    body = {"namespace": ns, "query": "{" + ", ".join(labels) + "}",
            "start_time": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_time": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "limit": a.limit, "scroll": bool(a.all)}
    r = call("POST", f"/api/data/namespaces/{ns}/app_security/events", body, dry)
    if r is None:
        return 0, []
    evs, total = [], int(r.get("total_hits") or 0)
    while True:
        for e in r.get("events", []):
            try:
                evs.append(json.loads(e) if isinstance(e, str) else e)
            except ValueError:
                pass
        sid = r.get("scroll_id")
        if not (a.all and sid and r.get("events")) or len(evs) >= total:
            break
        r = call("POST", f"/api/data/namespaces/{ns}/app_security/events/scroll",
                 {"namespace": ns, "scroll_id": sid})
    if hosts:
        import fnmatch
        evs = [e for e in evs if any(fnmatch.fnmatch((e.get("authority") or e.get("domain") or "").lower(), h.lower()) for h in hosts)]
    return total or len(evs), evs


def names(lst):
    out = []
    for x in lst or []:
        out.append(x.get("name") or x.get("id") or str(x) if isinstance(x, dict) else str(x))
    return ",".join(out)


def line(e, ns):
    return " | ".join(str(x) for x in [
        e.get("time", ""), e.get("action", ""), ns, e.get("authority", ""), e.get("vh_name", ""), e.get("src_ip", ""),
        e.get("country", ""), e.get("method", ""), (e.get("req_path") or "")[:80], e.get("rsp_code", ""),
        e.get("sec_event_name", ""), names(e.get("signatures")), names(e.get("violations")),
        (e.get("bot_info") or {}).get("name", ""), ",".join(e.get("req_risk_reasons") or [])])


def rules_of(e):
    r = []
    for x in e.get("signatures") or []:
        r.append(f"SIG {x.get('id','')} {x.get('name','')}".strip())
    for x in e.get("violations") or []:
        r.append(f"VIOL {x.get('name','')}")
    b = e.get("bot_info") or {}
    if b:
        r.append(f"BOT {b.get('name','')} ({b.get('classification','')})")
    for x in e.get("threat_campaigns") or []:
        r.append(f"CAMPAIGN {x.get('name','') if isinstance(x, dict) else x}")
    return r or [(e.get("risk_score_info") or {}).get("source") or e.get("sec_event_name", "?")]


def write_report(allev, out, xlsx=None):
    """One row per (host, src_ip, rule). CSV utf-8-sig (Excel). Never includes payload (matching_info)."""
    import csv
    g = {}
    for ns, e in allev:
        rules = rules_of(e)
        k = (e.get("authority", ""), e.get("src_ip", ""), " ; ".join(sorted(rules)))
        d = g.setdefault(k, {"n": 0, "sc": [], "t": [], "paths": collections.Counter(), "m": set(), "e": e, "ns": ns,
                             "reasons": collections.Counter(), "ctx": set(), "at": set(), "rsp": collections.Counter()})
        d["n"] += 1
        sc = (e.get("risk_score_info") or {}).get("score")
        if sc is not None:
            d["sc"].append(float(sc))
        d["t"].append(e.get("time", ""))
        d["paths"][e.get("req_path", "")] += 1
        d["m"].add(e.get("method", ""))
        d["rsp"][str(e.get("rsp_code", ""))] += 1
        for x in e.get("req_risk_reasons") or []:
            d["reasons"][x] += 1
        for x in (e.get("signatures") or []) + (e.get("violations") or []):
            if x.get("context"):
                d["ctx"].add(x["context"])
        for x in e.get("attack_types") or []:
            d["at"].add((x.get("name") or "").replace("ATTACK_TYPE_", ""))
    cols = ["host", "namespace", "src_ip", "country", "city", "asn_org", "blocks", "score_max", "score_avg",
            "risk", "attack_type", "rule_violated", "reason", "context", "waf_policy", "mode", "first_seen",
            "last_seen", "methods", "rsp_code", "top_paths"]
    rows = []
    for (host, ip, rule), d in g.items():
        e = d["e"]
        rows.append([host, d["ns"], ip, e.get("country", ""), e.get("city", ""), e.get("asn", ""), d["n"],
                     max(d["sc"]) if d["sc"] else "", round(sum(d["sc"]) / len(d["sc"]), 1) if d["sc"] else "",
                     e.get("req_risk", ""), ",".join(sorted(d["at"])), rule,
                     " | ".join(r for r, _ in d["reasons"].most_common(3)), ",".join(sorted(d["ctx"])),
                     e.get("app_firewall_name", ""), e.get("waf_mode", ""), min(d["t"]), max(d["t"]),
                     ",".join(sorted(d["m"])), ",".join(f"{k}:{v}" for k, v in d["rsp"].most_common(3)),
                     " ; ".join(f"{p} ({n})" for p, n in d["paths"].most_common(3))])
    rows.sort(key=lambda r: -r[6])
    if xlsx:
        write_xlsx(cols, rows, xlsx)
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(cols)
        w.writerows(rows)
    print(f"# {len(rows)} rows (host x ip x rule) from {len(allev)} events -> {out}", file=sys.stderr)


def write_xlsx(cols, rows, path):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        sys.exit("ERROR: --xlsx needs openpyxl (pip install openpyxl)")
    import re
    bad = re.compile("[" + "".join(chr(c) for c in list(range(0, 9)) + [11, 12] + list(range(14, 32))) + "]")
    clean = lambda v: bad.sub("", v) if isinstance(v, str) else v
    ix = {c: i for i, c in enumerate(cols)}
    rows = [[clean(v) for v in r] for r in rows]
    hf, H = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864")
    yel, red = PatternFill("solid", fgColor="FFF2CC"), PatternFill("solid", fgColor="F8CBAD")

    wb = Workbook()
    rs = wb.active
    rs.title = "Summary"
    ws = wb.create_sheet("Report")
    ws.append(cols)
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.fill, c.font, c.alignment = H, hf, Alignment(vertical="center")
    width = {"host": 32, "namespace": 10, "src_ip": 16, "country": 6, "city": 16, "asn_org": 28, "blocks": 10,
             "score_max": 9, "score_avg": 10, "risk": 8, "attack_type": 26, "rule_violated": 60, "reason": 60,
             "context": 16, "waf_policy": 14, "mode": 7, "first_seen": 24, "last_seen": 24, "methods": 10,
             "rsp_code": 12, "top_paths": 60}
    for i, c in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(i)].width = width.get(c, 14)
    ws.freeze_panes, ws.auto_filter.ref = "A2", ws.dimensions
    for row in ws.iter_rows(min_row=2):
        sc = row[ix["score_max"]].value
        if "false positives" in (row[ix["reason"]].value or "") or (sc != "" and sc is not None and sc < 30):
            row[ix["reason"]].fill = row[ix["score_max"]].fill = yel
        elif sc not in ("", None) and sc >= 90:
            row[ix["score_max"]].fill = red

    def agg(key):
        c = collections.defaultdict(lambda: [0, set(), 0.0])
        for r in rows:
            v = c[r[ix[key]]]
            v[0] += r[ix["blocks"]]
            v[1].add(r[ix["src_ip"]])
            v[2] = max(v[2], r[ix["score_max"]] or 0)
        return [(k, v[0], len(v[1]), v[2]) for k, v in sorted(c.items(), key=lambda kv: -kv[1][0])]

    def block(title, head, items):
        rs.append([title])
        rs.cell(rs.max_row, 1).font = Font(bold=True, size=12)
        rs.append(head)
        for c in rs[rs.max_row]:
            if c.value is not None:
                c.fill, c.font = H, hf
        for it in items:
            rs.append(list(it))
        rs.append([])

    rs.append(["F5XC WAF blocks (generated by f5xc_waf.py report)"])
    rs["A1"].font = Font(bold=True, size=14)
    rs.append(["Total blocks", sum(r[ix["blocks"]] for r in rows)])
    rs.append(["Rows (host x IP x rule)", len(rows)])
    rs.append(["Period (first/last event)", min(r[ix["first_seen"]] for r in rows), max(r[ix["last_seen"]] for r in rows)])
    rs.append([])
    hd = ["", "Blocks", "Unique IPs", "Max score"]
    block("By host", ["Host"] + hd[1:], agg("host")[:20])
    block("By attack type", ["Type"] + hd[1:], agg("attack_type")[:15])
    block("By country", ["Country"] + hd[1:], agg("country")[:10])
    block("By rule violated (top 15)", ["Rule"] + hd[1:], agg("rule_violated")[:15])
    ips, meta = collections.defaultdict(int), {}
    for r in rows:
        ips[r[ix["src_ip"]]] += r[ix["blocks"]]
        meta[r[ix["src_ip"]]] = (r[ix["country"]], r[ix["city"]], r[ix["asn_org"]])
    block("Top 15 IPs", ["IP", "Blocks", "Country", "City", "ASN/Org"],
          [(k, v) + meta[k] for k, v in sorted(ips.items(), key=lambda kv: -kv[1])[:15]])
    fp = collections.defaultdict(int)
    for r in rows:
        sc = r[ix["score_max"]]
        if "false positives" in r[ix["reason"]] or (sc not in ("", None) and sc < 30):
            fp[(r[ix["host"]], r[ix["rule_violated"]][:90])] += r[ix["blocks"]]
    block("False-positive candidates (AI says FP or score<30)", ["Host", "Rule", "Blocks"],
          [(k[0], k[1], v) for k, v in sorted(fp.items(), key=lambda kv: -kv[1])[:15]])
    rs.column_dimensions["A"].width = 46
    for c in "BCDE":
        rs.column_dimensions[c].width = 16
    wb.save(path)
    print(f"# xlsx -> {path}", file=sys.stderr)


def main():
    try:
        _main()
    except RuntimeError as ex:
        sys.exit(str(ex))


def _main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd", choices=["namespaces", "lbs", "events", "top", "report"])
    p.add_argument("-n", "--ns", default="all", help="namespace or 'all' (default)")
    p.add_argument("--hours", type=float, default=24)
    p.add_argument("--action", default="block", choices=["block", "allow", "report", "all"])
    p.add_argument("--lb", help="HTTP LB vh_name (e.g. ves-io-http-loadbalancer-<name>)")
    p.add_argument("--src-ip")
    p.add_argument("--host", help="authority/domain, glob, comma-separated (e.g. '*.example.com,api.example.org')")
    p.add_argument("--all", action="store_true", help="paginate via scroll until all events are fetched")
    p.add_argument("--limit", type=int, default=200, help="events per namespace (max 500)")
    p.add_argument("--by", default="src_ip,vh_name,country,bot,risk,signatures,req_path,app_firewall_name", help="fields for 'top'")
    p.add_argument("--out", default="waf-report.csv", help="CSV file written by 'report'")
    p.add_argument("--xlsx", help="also write 'report' as XLSX (Summary + Report sheets; needs openpyxl)")
    p.add_argument("--raw", action="store_true", help="print raw event JSON")
    p.add_argument("--dry-run", action="store_true", help="show the request without sending")
    a = p.parse_args()

    if a.cmd == "namespaces":
        print("\n".join(namespaces(a.dry_run)))
        return
    if a.cmd == "lbs":
        for ns in ([a.ns] if a.ns != "all" else namespaces(a.dry_run)):
            try:
                r = call("GET", f"/api/config/namespaces/{ns}/http_loadbalancers", dry=a.dry_run) or {}
            except RuntimeError as ex:
                print(f"# {ns}: skipped ({ex})", file=sys.stderr)
                continue
            for i in r.get("items", []):
                print(f"{ns} | {i.get('name')} | vh_name=ves-io-http-loadbalancer-{i.get('name')}")
        return

    nss = [a.ns] if a.ns != "all" else (namespaces(a.dry_run) if not a.dry_run else ["<ns>"])
    allev, total = [], 0
    for ns in nss:
        try:
            t, evs = fetch_events(ns, a, a.dry_run)
        except RuntimeError as ex:
            print(f"# {ns}: skipped ({ex})", file=sys.stderr)
            continue
        if evs:
            print(f"# {ns}: {t} hits, {len(evs)} returned", file=sys.stderr)
        total += t
        allev += [(ns, e) for e in evs]
    if a.dry_run:
        return
    print(f"# window={a.hours}h action={a.action} total_hits={total} sample={len(allev)}", file=sys.stderr)
    if a.cmd == "events":
        for ns, e in sorted(allev, key=lambda x: x[1].get("time", ""), reverse=True):
            print(json.dumps(e) if a.raw else line(e, ns))
        return
    if a.cmd == "report":
        write_report(allev, a.out, a.xlsx)
        return
    for f in a.by.split(","):
        c = collections.Counter()
        for ns, e in allev:
            v = e.get(f)
            if f in ("signatures", "violations"):
                v = names(e.get(f))
            elif f == "bot":
                v = (e.get("bot_info") or {}).get("name")
            elif f == "risk":
                v = ",".join(e.get("req_risk_reasons") or [])
            if v:
                c[str(v)] += 1
        print(f"\n== top {f}")
        for k, n in c.most_common(10):
            print(f"{n:6d}  {k}")


if __name__ == "__main__":
    main()
