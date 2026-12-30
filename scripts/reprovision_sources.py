#!/usr/bin/env python3
"""reprovision_sources.py v0.2.0 — re-provision pinned raw sources from committed manifests (D37/D38).

The raw data directories under /tmp are ephemeral (a /tmp wipe between sessions
destroyed all of them on 2026-12-28). Every source is fully specified by a
committed manifest (URL + SHA-256 + bytes), so this script re-provisions them
with ONE committed command and proves byte-identity against the pins.

Safety properties (fail-closed, no bypass):
- ALLOWLIST ONLY: a URL is fetched only if it appears in a committed source
  manifest with a sha256 pin. Anything else is refused.
- PIN VERIFICATION: a downloaded file is moved into the data dir ONLY if its
  SHA-256 and byte size match the pin exactly. Mismatches are deleted and
  reported; exit code 2 if any requested file fails.
- NO WAF/CAPTCHA BYPASS: fetch uses a plain HTTP/1.1 GET with a browser
  user-agent (the measured working method per provider, docs/adr/0002 L1).
  On failure the script records the failure and stops — it never retries with
  evasion, never solves CAPTCHAs, never uses headless browsers.
- Raw files land in local data dirs only; nothing here commits them.

Usage:
  python3 scripts/reprovision_sources.py --data-root /tmp                 # all providers
  python3 scripts/reprovision_sources.py --data-root /tmp --only dbm-nta # subset
  python3 scripts/reprovision_sources.py --data-root /tmp --verify-only  # check existing files vs pins, no network
  python3 scripts/reprovision_sources.py --data-root /tmp --report /tmp/reprovision-report.json

Exit codes: 0 = every requested file present and pin-verified; 2 = at least one failure.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

GENERATOR = "reprovision_sources.py v0.2.0"
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"

# manifest file -> (collection key, url field, file field, sha field, bytes field, default dir name)
# dir name may be overridden per document by host routing (see route_dir).
# A provider entry may carry a SECONDARY pin tuple (url_f, file_f, sha_f, bytes_f)
# for per-document companion files (e.g. the portal's WP-JSON post snapshots,
# pinned in manifest v2 after the D38 /tmp-wipe gap).
PROVIDERS = [
    ("dbm-nta-source-manifest.json", "documents", "pdf_url", "file", "sha256", "bytes", "dbm-nta-raw", None),
    ("blgf-sre-source-manifest.json", "documents", "url", "file", "sha256", "bytes", "blgf-raw", None),
    ("batac-city-source-manifest.json", "sources", "url", "file", "sha256", "bytes", "batac-city-raw", None),
    ("philgeps-source-manifest.json", "sources", "download_url", "file", "sha256", "bytes", "philgeps-raw", None),
    ("batac-portal-source-manifest.json", "documents", "pdf_url", "pdf_file", "pdf_sha256", "pdf_bytes",
     "batac-portal-raw", ("wp_json_url", "wp_json_file", "wp_json_sha256", "wp_json_bytes")),
    ("mphilgeps-source-manifest.json", "sources", "download_url", "file", "sha256", "bytes", "mphilgeps-raw", None),
]


def route_dir(default_dir: str, url: str) -> str:
    """BLGF workbooks pinned inside the batac-city manifest live in blgf-raw,
    because the D32 verifier reads them from --blgf-dir."""
    if "blgf.gov.ph" in url:
        return "blgf-raw"
    return default_dir


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_pins(only: set[str] | None, scripts_dir: Path = SCRIPTS) -> list[dict]:
    """Read every committed manifest and return the pinned download list.

    Fail-closed: a manifest that is missing, unreadable, or has a document
    without url/sha/file raises — we would rather refuse than fetch unpinned
    content.
    """
    pins = []
    for entry in PROVIDERS:
        manifest_name, coll, url_f, file_f, sha_f, bytes_f, default_dir = entry[:7]
        secondary = entry[7] if len(entry) > 7 else None
        key = manifest_name.replace("-source-manifest.json", "").replace(".json", "")
        if only and key not in only and manifest_name not in only:
            continue
        path = scripts_dir / manifest_name
        if not path.exists():
            raise SystemExit(f"FAIL-CLOSED: committed manifest missing: {path}")
        data = json.loads(path.read_text())
        docs = data.get(coll)
        if isinstance(docs, dict):
            docs = list(docs.values())
        if not docs:
            raise SystemExit(f"FAIL-CLOSED: manifest {manifest_name} has no '{coll}' entries")
        for doc in docs:
            url = doc.get(url_f)
            fname = doc.get(file_f)
            sha = doc.get(sha_f)
            nbytes = doc.get(bytes_f)
            if not url or not fname or not sha:
                raise SystemExit(
                    f"FAIL-CLOSED: {manifest_name} doc {doc.get('key','?')} lacks url/file/sha pin")
            pins.append({
                "manifest": manifest_name,
                "key": doc.get("key", fname),
                "url": url,
                "file": fname,
                "sha256": sha,
                "bytes": nbytes,
                "dir": route_dir(default_dir, url),
            })
            if secondary:
                s_url_f, s_file_f, s_sha_f, s_bytes_f = secondary
                s_url = doc.get(s_url_f)
                s_fname = doc.get(s_file_f)
                s_sha = doc.get(s_sha_f)
                s_nbytes = doc.get(s_bytes_f)
                if s_url or s_fname or s_sha:
                    # companion pins are all-or-nothing: a partial pin set is a
                    # manifest error, not a reason to fetch unpinned content
                    if not (s_url and s_fname and s_sha):
                        raise SystemExit(
                            f"FAIL-CLOSED: {manifest_name} doc {doc.get('key','?')} has a partial "
                            f"companion pin set ({s_url_f}/{s_file_f}/{s_sha_f})")
                    pins.append({
                        "manifest": manifest_name,
                        "key": f"{doc.get('key', s_fname)}:companion",
                        "url": s_url,
                        "file": s_fname,
                        "sha256": s_sha,
                        "bytes": s_nbytes,
                        "dir": route_dir(default_dir, s_url),
                    })
    return pins


def fetch(url: str, dest: Path, timeout: int = 120) -> tuple[bool, str]:
    """Plain HTTP/1.1 GET with browser UA via curl. No evasion, no retries.
    file:// URLs are accepted for offline tests (curl exit 0 == success)."""
    cmd = [
        "curl", "-sS", "--http1.1", "-L",
        "-A", BROWSER_UA,
        "--max-time", str(timeout),
        "-o", str(dest),
        "-w", "%{http_code}",
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    http_code = proc.stdout.strip()
    if proc.returncode != 0:
        return False, f"curl exit {proc.returncode}: {proc.stderr.strip()[:200]}"
    if url.startswith("file://"):
        return True, "file:// copy ok"
    if http_code != "200":
        return False, f"HTTP {http_code}"
    return True, f"HTTP {http_code}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data-root", default="/tmp",
                    help="root under which per-provider data dirs are created (default /tmp)")
    ap.add_argument("--only", action="append", default=None,
                    help="restrict to a provider key, e.g. --only dbm-nta (repeatable)")
    ap.add_argument("--verify-only", action="store_true",
                    help="check existing files against pins; no network")
    ap.add_argument("--report", default=None, help="write a JSON re-provision report here")
    ap.add_argument("--timeout", type=int, default=120, help="per-file curl timeout seconds")
    ap.add_argument("--scripts-dir", default=str(SCRIPTS),
                    help="directory containing the source manifests (default: repo scripts/)")
    args = ap.parse_args()

    only = set(args.only) if args.only else None
    try:
        pins = collect_pins(only, Path(args.scripts_dir))
    except SystemExit as e:
        print(str(e), file=sys.stderr)
        return 2

    data_root = Path(args.data_root)
    report = {
        "generator": GENERATOR,
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mode": "verify-only" if args.verify_only else "fetch",
        "data_root": str(data_root),
        "files": [],
    }
    failures = 0
    for pin in pins:
        dest_dir = data_root / pin["dir"]
        dest = dest_dir / pin["file"]
        entry = {**pin, "status": None, "detail": ""}
        if args.verify_only or dest.exists():
            if not dest.exists():
                entry["status"] = "missing"
                entry["detail"] = "file not present and --verify-only set"
                failures += 1
            else:
                actual_sha = sha256_of(dest)
                actual_bytes = dest.stat().st_size
                ok = actual_sha == pin["sha256"] and (pin["bytes"] is None or actual_bytes == pin["bytes"])
                entry["actual_sha256"] = actual_sha
                entry["actual_bytes"] = actual_bytes
                if ok:
                    entry["status"] = "ok"
                    entry["detail"] = "pin verified (existing file)"
                else:
                    entry["status"] = "MISMATCH"
                    entry["detail"] = "existing file does not match pin"
                    failures += 1
        else:
            dest_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=dest_dir, suffix=".part", delete=False) as tf:
                tmp_path = Path(tf.name)
            ok_fetch, detail = fetch(pin["url"], tmp_path, timeout=args.timeout)
            if not ok_fetch:
                tmp_path.unlink(missing_ok=True)
                entry["status"] = "fetch-failed"
                entry["detail"] = detail + " (no bypass attempted; recorded as blocker evidence)"
                failures += 1
            else:
                actual_sha = sha256_of(tmp_path)
                actual_bytes = tmp_path.stat().st_size
                entry["actual_sha256"] = actual_sha
                entry["actual_bytes"] = actual_bytes
                if actual_sha == pin["sha256"] and (pin["bytes"] is None or actual_bytes == pin["bytes"]):
                    tmp_path.rename(dest)
                    entry["status"] = "ok"
                    entry["detail"] = "downloaded and pin-verified"
                else:
                    tmp_path.unlink(missing_ok=True)
                    entry["status"] = "MISMATCH"
                    entry["detail"] = ("downloaded bytes do not match pin; file discarded. "
                                       "Source may have changed — human review required, "
                                       "do not update the pin automatically.")
                    failures += 1
        report["files"].append(entry)
        mark = "OK  " if entry["status"] == "ok" else f"FAIL:{entry['status']}"
        print(f"[{mark}] {pin['dir']}/{pin['file']}  {entry['detail'][:110]}")

    ok_count = sum(1 for f in report["files"] if f["status"] == "ok")
    report["summary"] = {"requested": len(pins), "ok": ok_count, "failed": failures}
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=1))
    print(f"\n{ok_count}/{len(pins)} pin-verified; {failures} failed")
    if failures:
        print("EXIT 2 — fail-closed: fix the failed pins before running real-mode gates", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
