#!/usr/bin/env python3
"""
NoiseEventLogger — Viewer Access Audit Log Summary CLI (Phase 6)

Fetches server-side `viewer_access.jsonl` records via the admin-only
`GET /api/logs.php?action=audit` endpoint using `.env` (`NOISELOG_URL` +
master admin `NOISELOG_TOKEN`) and prints a concise summary by token label
and grouped session timeline.

Examples:
  python tools/view_audit_log.py
  python tools/view_audit_log.py --label agency_viewer
  python tools/view_audit_log.py --exclude-ip 203.0.113.10
  python tools/view_audit_log.py --since 2026-12-24 --raw
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> Dict[str, str]:
    vals: Dict[str, str] = {}
    if not path.is_file():
        return vals
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def fetch_audit_json(base_url: str, token: str, limit: int) -> Tuple[int, dict]:
    url = f"{base_url.rstrip('/')}/api/logs.php?action=audit&limit={int(limit)}"
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Sync-Token": token,
        "User-Agent": "NoiseEventLogger-AuditCLI/1.0",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body) if body.strip() else {"error": str(exc)}
        except json.JSONDecodeError:
            parsed = {"error": body[:200]}
        return exc.code, parsed


def parse_ts(ts_str: str) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        return datetime.fromisoformat(ts_str)
    except ValueError:
        return None


def short_device(ua: str) -> str:
    if not ua:
        return "Unknown"
    os_name = "Other"
    if "iPhone" in ua:
        m = re.search(r"iPhone OS (\d+_\d+)", ua)
        ver = f" iOS {m.group(1).replace('_', '.')}" if m else ""
        os_name = f"iPhone{ver}"
    elif "iPad" in ua:
        os_name = "iPad"
    elif "Android" in ua:
        m = re.search(r"Android ([\d.]+)", ua)
        os_name = f"Android {m.group(1)}" if m else "Android"
    elif "Windows NT" in ua:
        os_name = "Windows"
    elif "Macintosh" in ua or "Mac OS X" in ua:
        os_name = "macOS"
    elif "Linux" in ua:
        os_name = "Linux"

    browser = ""
    if "Line/" in ua:
        browser = "LINE In-App"
    elif "Edg/" in ua:
        m = re.search(r"Edg/(\d+)", ua)
        browser = f"Edge {m.group(1)}" if m else "Edge"
    elif "CriOS/" in ua:
        m = re.search(r"CriOS/(\d+)", ua)
        browser = f"Chrome {m.group(1)}" if m else "Chrome"
    elif "Chrome/" in ua:
        m = re.search(r"Chrome/(\d+)", ua)
        browser = f"Chrome {m.group(1)}" if m else "Chrome"
    elif "Firefox/" in ua:
        m = re.search(r"Firefox/(\d+)", ua)
        browser = f"Firefox {m.group(1)}" if m else "Firefox"
    elif "Safari/" in ua:
        browser = "Safari"
    elif "curl/" in ua:
        browser = "curl"
    elif "Python" in ua or "NoiseEventLogger" in ua:
        browser = ua.split()[0]

    return f"{os_name} / {browser}" if browser else os_name


def fmt_short_ts(ts_str: str) -> str:
    dt = parse_ts(ts_str)
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ts_str[:19]


def format_date_list(files: List[str]) -> str:
    if not files:
        return "(list only)"
    seen = []
    for f in files:
        short = f[:-4] if f.endswith(".csv") else f
        if short not in seen:
            seen.append(short)
    if len(seen) <= 5:
        return ", ".join(seen)
    return f"{len(seen)} days: {seen[0]} .. {seen[-1]}"


def group_sessions(records: List[dict], gap_mins: float = 10.0) -> List[dict]:
    sessions: List[dict] = []
    for rec in records:
        dt = parse_ts(str(rec.get("ts", "")))
        label = str(rec.get("label", ""))
        ip = str(rec.get("ip", ""))
        dev = short_device(str(rec.get("user_agent", "")))
        action = str(rec.get("action", ""))
        date_req = rec.get("date_requested")
        status = int(rec.get("status", 0))

        merged = False
        if sessions and dt is not None:
            prev = sessions[-1]
            if (
                prev["label"] == label
                and prev["ip"] == ip
                and prev["device"] == dev
                and prev["last_dt"] is not None
                and abs((dt - prev["last_dt"]).total_seconds()) <= gap_mins * 60.0
            ):
                prev["end_ts"] = str(rec.get("ts", ""))
                prev["last_dt"] = dt
                prev["count"] += 1
                if action == "view_csv" and date_req:
                    prev["viewed"].append(str(date_req))
                elif action == "download_csv" and date_req:
                    prev["downloaded"].append(str(date_req))
                elif status >= 400:
                    prev["errors"].append(f"{action}({status})")
                merged = True

        if not merged:
            sess = {
                "start_ts": str(rec.get("ts", "")),
                "end_ts": str(rec.get("ts", "")),
                "last_dt": dt,
                "label": label,
                "ip": ip,
                "device": dev,
                "count": 1,
                "viewed": [str(date_req)] if (action == "view_csv" and date_req) else [],
                "downloaded": [str(date_req)] if (action == "download_csv" and date_req) else [],
                "errors": [f"{action}({status})"] if status >= 400 else [],
            }
            sessions.append(sess)
    return sessions


def main() -> int:
    env_file = load_dotenv(ROOT / ".env")
    default_url = os.environ.get("NOISELOG_URL") or env_file.get("NOISELOG_URL") or ""
    default_tok = os.environ.get("NOISELOG_TOKEN") or env_file.get("NOISELOG_TOKEN") or ""

    p = argparse.ArgumentParser(description="View NoiseEventLogger Read-Only Viewer Access Audit Summary")
    p.add_argument("--url", default=default_url, help="Base web URL (default: NOISELOG_URL in .env)")
    p.add_argument("--token", default=default_tok, help="Master admin token (default: NOISELOG_TOKEN in .env)")
    p.add_argument("--limit", type=int, default=500, help="Max recent records to fetch from server (default: 500, 0=all)")
    p.add_argument("--label", default=None, help="Filter by viewer token label (e.g. agency_viewer)")
    p.add_argument("--since", default=None, help="Only include records on/after YYYY-MM-DD")
    p.add_argument("--exclude-ip", action="append", default=[], help="Exclude own IP(s); repeatable or comma-separated")
    p.add_argument("--raw", action="store_true", help="Print individual raw events instead of grouped sessions")
    p.add_argument("--json", action="store_true", dest="as_json", help="Print filtered JSON records")
    args = p.parse_args()

    if not args.url or not args.token:
        print("[ERROR] Missing NOISELOG_URL or NOISELOG_TOKEN (set in .env or pass --url/--token).", file=sys.stderr)
        return 2

    status, payload = fetch_audit_json(args.url, args.token, args.limit)
    if status != 200 or not payload.get("ok"):
        print(f"[ERROR] Audit fetch failed (HTTP {status}): {payload}", file=sys.stderr)
        return 1

    records: List[dict] = payload.get("records", [])
    total_server = int(payload.get("total", len(records)))

    excl_ips = set()
    for item in args.exclude_ip:
        for ip_s in item.split(","):
            if ip_s.strip():
                excl_ips.add(ip_s.strip())

    filtered: List[dict] = []
    for rec in records:
        if args.label and str(rec.get("label", "")) != args.label:
            continue
        if excl_ips and str(rec.get("ip", "")) in excl_ips:
            continue
        if args.since and str(rec.get("ts", ""))[:10] < args.since:
            continue
        filtered.append(rec)

    if args.as_json:
        print(json.dumps(filtered, ensure_ascii=False, indent=2))
        return 0

    print(f"=== NoiseEventLogger Viewer Access Audit Log (server total: {total_server}, shown: {len(filtered)}) ===")
    if not filtered:
        print("No matching audit records.")
        return 0

    # 1. Per-token summary table
    by_label: Dict[str, List[dict]] = defaultdict(list)
    for rec in filtered:
        by_label[str(rec.get("label", "unknown"))].append(rec)

    print("\n[Summary by Token Label]")
    hdr = f"{'Label':<18} {'Reqs':>5} {'IPs':>4} {'Views':>6} {'DLs':>4} {'Err':>4} | {'First Seen':<19} -> {'Last Seen':<19}"
    print(hdr)
    print("-" * len(hdr))
    for lbl in sorted(by_label):
        recs = by_label[lbl]
        ips = {str(r.get("ip", "")) for r in recs}
        views = sum(1 for r in recs if r.get("action") == "view_csv" and int(r.get("status", 0)) == 200)
        dls = sum(1 for r in recs if r.get("action") == "download_csv" and int(r.get("status", 0)) == 200)
        errs = sum(1 for r in recs if int(r.get("status", 0)) >= 400)
        print(
            f"{lbl:<18} {len(recs):>5} {len(ips):>4} {views:>6} {dls:>4} {errs:>4} | "
            f"{fmt_short_ts(str(recs[0].get('ts', ''))):<19} -> {fmt_short_ts(str(recs[-1].get('ts', ''))):<19}"
        )

    # 2. Raw or grouped session timeline
    if args.raw:
        print("\n[Raw Audit Events]")
        rhdr = f"{'Timestamp (+07:00)':<19} {'Label':<16} {'Action':<14} {'St':>3} {'IP':<16} {'Device':<22} File"
        print(rhdr)
        print("-" * len(rhdr))
        for r in filtered:
            print(
                f"{fmt_short_ts(str(r.get('ts', ''))):<19} "
                f"{str(r.get('label', '')):<16} "
                f"{str(r.get('action', '')):<14} "
                f"{int(r.get('status', 0)):>3} "
                f"{str(r.get('ip', '')):<16} "
                f"{short_device(str(r.get('user_agent', ''))):<22} "
                f"{str(r.get('date_requested') or '-')}"
            )
    else:
        sessions = group_sessions(filtered)
        print(f"\n[Grouped Sessions ({len(sessions)} sessions, 10-min gap)]")
        shdr = f"{'Time Window (+07:00)':<28} {'Label':<15} {'IP':<16} {'Device':<22} Activity"
        print(shdr)
        print("-" * len(shdr))
        for s in sessions:
            t_start = fmt_short_ts(s["start_ts"])
            t_end = fmt_short_ts(s["end_ts"])
            win = t_start if t_start == t_end else f"{t_start}..{t_end[11:]}"
            parts = []
            if s["viewed"]:
                parts.append(f"view[{format_date_list(s['viewed'])}]")
            if s["downloaded"]:
                parts.append(f"DL[{format_date_list(s['downloaded'])}]")
            if s["errors"]:
                parts.append(f"ERR[{', '.join(s['errors'])}]")
            if not parts:
                parts.append("list only")
            print(
                f"{win:<28} {s['label']:<15} {s['ip']:<16} {s['device']:<22} {'; '.join(parts)}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
