#!/usr/bin/env python3
"""
NoiseEventLogger — PC Cloud Sync & Auto-Analyze Tool (Phase 6)

Pulls newly synced or updated daily CSV logs from your personal hosting
(e.g. https://example.com/noiselog) into local `logs/` without removing
the ESP32 MicroSD card, and optionally runs `tools/analyze_noise_log.py`.

Also supports `--push <csv_path>` using the exact same incremental byte-offset
protocol as the ESP32-S3 firmware to backfill historical logs or test upload.php.

Configuration (CLI flags override env vars / .env):
  NOISELOG_URL   (e.g. https://example.com/noiselog)
  NOISELOG_TOKEN (upload_token or viewer_token from web/config.php)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = ""
CHUNK_BYTES = 32768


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


def auth_headers(token: str) -> Dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "X-Sync-Token": token,
        "User-Agent": "NoiseEventLogger-SyncCLI/1.0",
    }


def api_json(url: str, token: str, method: str = "GET", data: Optional[bytes] = None, extra_headers: Optional[Dict[str, str]] = None) -> tuple[int, dict]:
    hdrs = auth_headers(token)
    if extra_headers:
        hdrs.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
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


def pull_logs(base_url: str, token: str, out_dir: Path, device: Optional[str], force: bool, analyze: bool, evening_check: Optional[str]) -> int:
    list_url = f"{base_url.rstrip('/')}/api/logs.php?action=list"
    if device:
        list_url += f"&device={urllib.parse.quote(device)}"

    status, payload = api_json(list_url, token)
    if status != 200 or not payload.get("ok"):
        print(f"[ERROR] Failed to list logs (HTTP {status}): {payload}", file=sys.stderr)
        return 1

    files: List[dict] = payload.get("files", [])
    if not files:
        print("[OK] Server has 0 CSV logs yet.")
        return 0

    devices: List[str] = payload.get("devices", [])
    multi_device = (device is None) and (len(devices) > 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    updated_paths: List[Path] = []
    skipped = 0

    for item in files:
        dev = item["device"]
        fname = item["file"]
        remote_sz = int(item["size_bytes"])
        dst = (out_dir / dev / fname) if multi_device else (out_dir / fname)
        dst.parent.mkdir(parents=True, exist_ok=True)
        local_sz = dst.stat().st_size if dst.is_file() else -1

        if not force and local_sz >= remote_sz:
            skipped += 1
            continue

        dl_url = (
            f"{base_url.rstrip('/')}/api/logs.php?action=download"
            f"&device={urllib.parse.quote(dev)}&file={urllib.parse.quote(fname)}"
        )
        req = urllib.request.Request(dl_url, headers=auth_headers(token))
        tmp = dst.with_suffix(dst.suffix + ".tmp")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
            tmp.write_bytes(raw)
            tmp.replace(dst)
            updated_paths.append(dst)
            delta_s = f"+{len(raw) - max(0, local_sz):,} B" if local_sz >= 0 else f"NEW {len(raw):,} B"
            print(f"[PULL] {dev}/{fname} -> {dst.relative_to(ROOT) if dst.is_relative_to(ROOT) else dst} ({delta_s})")
        except Exception as exc:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            print(f"[ERROR] Download failed for {dev}/{fname}: {exc}", file=sys.stderr)
            return 1

    print(f"[OK] Sync complete: downloaded={len(updated_paths)}, up_to_date={skipped}")

    if analyze and updated_paths:
        analyzer = ROOT / "tools" / "analyze_noise_log.py"
        for csv_path in sorted(updated_paths):
            cmd = [sys.executable, str(analyzer), str(csv_path)]
            if evening_check:
                cmd += ["--evening-check", evening_check]
            print(f"[ANALYZE] Running {analyzer.name} on {csv_path.name}...")
            rc = subprocess.call(cmd)
            if rc != 0:
                print(f"[WARN] Analyzer returned exit code {rc} for {csv_path.name}", file=sys.stderr)
    return 0


def push_csv(base_url: str, token: str, csv_path: Path, device: str) -> int:
    if not csv_path.is_file():
        print(f"[ERROR] File not found: {csv_path}", file=sys.stderr)
        return 1

    upload_url = f"{base_url.rstrip('/')}/api/upload.php"
    fname = csv_path.name
    raw = csv_path.read_bytes()
    if raw and not raw.endswith(b"\n"):
        raw += b"\n"
    total = len(raw)

    q_url = f"{upload_url}?device={urllib.parse.quote(device)}&file={urllib.parse.quote(fname)}"
    st, info = api_json(q_url, token)
    if st != 200 or not info.get("ok"):
        print(f"[ERROR] Query server offset failed (HTTP {st}): {info}", file=sys.stderr)
        return 1

    offset = int(info.get("server_bytes", 0))
    if offset >= total:
        print(f"[SKIP] {device}/{fname} already synced ({offset:,}/{total:,} B)")
        return 0

    sent_total = 0
    while offset < total:
        end = min(total, offset + CHUNK_BYTES)
        if end < total:
            nl = raw.rfind(b"\n", offset, end)
            if nl >= offset:
                end = nl + 1
        chunk = raw[offset:end]
        st, resp = api_json(
            upload_url,
            token,
            method="POST",
            data=chunk,
            extra_headers={
                "Content-Type": "text/csv",
                "X-Device-Id": device,
                "X-Log-File": fname,
                "X-Byte-Offset": str(offset),
            },
        )
        if st == 200 and resp.get("ok"):
            offset = int(resp["server_bytes"])
            sent_total += len(chunk)
        elif st == 409 and "server_bytes" in resp:
            offset = int(resp["server_bytes"])
        else:
            print(f"[ERROR] Upload failed @ {offset} (HTTP {st}): {resp}", file=sys.stderr)
            return 1

    print(f"[PUSH] {device}/{fname}: +{sent_total:,} B synced (server_bytes={offset:,})")
    return 0


def main() -> int:
    env_file = load_dotenv(ROOT / ".env")
    default_url = os.environ.get("NOISELOG_URL") or env_file.get("NOISELOG_URL") or DEFAULT_URL
    default_tok = os.environ.get("NOISELOG_TOKEN") or env_file.get("NOISELOG_TOKEN") or ""

    p = argparse.ArgumentParser(description="Sync NoiseEventLogger CSV logs with personal web hosting")
    p.add_argument("--url", default=default_url, help="Base web URL (or set NOISELOG_URL in .env)")
    p.add_argument("--token", default=default_tok, help="Bearer / X-Sync-Token (or set NOISELOG_TOKEN in .env)")
    p.add_argument("--device", default=None, help="Device ID filter (pull) or target device (push, default rlcd-noise-01)")
    p.add_argument("--out-dir", default=str(ROOT / "logs"), help="Local logs directory (default: logs/)")
    p.add_argument("--force", action="store_true", help="Re-download even if local size >= remote size")
    p.add_argument("--analyze", action="store_true", help="Automatically run tools/analyze_noise_log.py on updated CSVs")
    p.add_argument("--evening-check", default="18:30", help="Optional --evening-check HH:MM passed to analyzer")
    p.add_argument("--push", nargs="+", help="Backfill/upload one or more local CSV files using ESP32 incremental protocol")
    args = p.parse_args()

    if not args.url:
        print("[ERROR] Missing URL. Pass --url <URL> or set NOISELOG_URL in .env", file=sys.stderr)
        return 2
    if not args.token:
        print("[ERROR] Missing token. Pass --token <TOKEN> or set NOISELOG_TOKEN in .env", file=sys.stderr)
        return 2

    if args.push:
        dev = args.device or "rlcd-noise-01"
        for item in args.push:
            rc = push_csv(args.url, args.token, Path(item), dev)
            if rc != 0:
                return rc
        return 0

    return pull_logs(
        base_url=args.url,
        token=args.token,
        out_dir=Path(args.out_dir),
        device=args.device,
        force=args.force,
        analyze=args.analyze,
        evening_check=args.evening_check,
    )


if __name__ == "__main__":
    raise SystemExit(main())
