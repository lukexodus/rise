#!/usr/bin/env python3
"""Provision the pinned PhilGEPS extracts listed in the reviewed manifest.

Reads scripts/philgeps-source-manifest.json, downloads each pinned extract
from its public Google Drive URL into --data-dir, and verifies SHA-256 and
byte size against the manifest, failing loudly on any mismatch. Standard
library only (urllib + http.cookiejar); the importer is never imported.

Drive download method (validated against the live service): GET the
download/warning page with a cookie jar, extract the download-form action and
its hidden inputs (id / export / confirm / uuid — the uuid is session-bound,
hence the cookie jar), then GET that action URL with those parameters; the
response streams the file. If the first GET already returns the file
(application/octet-stream) it is streamed directly. Plain usercontent links
can return HTTP 500 and form POST returns 400, so the form-action GET is the
working path. Existing files are verified against the manifest and skipped
when they match; a mismatched existing file fails loudly (delete it to
re-download) rather than being silently overwritten.

Usage:
  python scripts/download_philgeps_sources.py --data-dir /tmp
  python scripts/download_philgeps_sources.py --data-dir /tmp --only 2025-q1,2026-q3
  python scripts/download_philgeps_sources.py --dry-run     # print planned URLs only

Exit codes: 0 = every selected pinned extract present and verified;
2 = hash/bytes mismatch or download verification failure (fail loudly);
1 = usage / IO error (bad manifest, network failure, ...).
"""
from __future__ import annotations

import argparse
import hashlib
import html
import http.cookiejar
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_MANIFEST = Path(__file__).resolve().parent / "philgeps-source-manifest.json"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) rise-philgeps-provisioner/1.0"
MANIFEST_SHA_RE = re.compile(r"[0-9a-f]{64}")

# <form id="download-form" action="..."> (attribute order varies), with a
# generic fallback to the first form action on the page.
FORM_RE = re.compile(
    r'<form[^>]*id="download-form"[^>]*action="([^"]+)"'
    r'|<form[^>]*action="([^"]+)"[^>]*id="download-form"'
    r'|<form[^>]*action="([^"]+)"')
INPUT_RE = re.compile(r"<input[^>]*>", re.IGNORECASE)
NAME_RE = re.compile(r'name="([^"]+)"')
VALUE_RE = re.compile(r'value="([^"]*)"')
TYPE_HIDDEN_RE = re.compile(r'type="hidden"', re.IGNORECASE)


def log(message: str) -> None:
    print(message, flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Load the pinned manifest; returns (entries, error)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"cannot read manifest {path}: {exc}"
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list) or not sources:
        return None, f"manifest {path} has no non-empty sources list"
    entries: list[dict[str, Any]] = []
    problems: list[str] = []
    for index, entry in enumerate(sources):
        if not isinstance(entry, dict):
            problems.append(f"entry #{index} is not an object")
            continue
        key, file_name = entry.get("key"), entry.get("file")
        sha, nbytes = entry.get("sha256"), entry.get("bytes")
        if not all(isinstance(x, str) and x for x in (key, file_name)):
            problems.append(f"entry #{index} missing key/file")
            continue
        if not isinstance(sha, str) or not MANIFEST_SHA_RE.fullmatch(sha):
            problems.append(f"entry {key}: sha256 is not 64 lowercase hex")
            continue
        if not isinstance(nbytes, int) or isinstance(nbytes, bool) or nbytes <= 0:
            problems.append(f"entry {key}: bytes is not a positive integer")
            continue
        if not (isinstance(entry.get("url"), str) or isinstance(entry.get("download_url"), str)):
            problems.append(f"entry {key}: no download URL pinned")
            continue
        entries.append(entry)
    if problems:
        return None, "; ".join(problems)
    return entries, None


def extract_download_url(page_html: str) -> str | None:
    """Extract the download-form action plus its hidden inputs from a Drive
    warning page, returning the full GET URL (action + query). Returns None
    when no download form is present."""
    match = FORM_RE.search(page_html)
    if not match:
        return None
    action = html.unescape(next(group for group in match.groups() if group))
    hidden: dict[str, str] = {}
    for tag in INPUT_RE.findall(page_html):
        if not TYPE_HIDDEN_RE.search(tag):
            continue
        name = NAME_RE.search(tag)
        value = VALUE_RE.search(tag)
        if name and value:
            hidden[html.unescape(name.group(1))] = html.unescape(value.group(1))
    if not hidden:
        return None
    query = urllib.parse.urlencode(hidden)
    separator = "&" if "?" in action else "?"
    return action + separator + query


def open_with_cookies() -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def fetch(opener: urllib.request.OpenerDirector, url: str, timeout: int = 60):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return opener.open(request, timeout=timeout)


def download_entry(entry: dict[str, Any], data_dir: Path,
                   opener: urllib.request.OpenerDirector) -> bool:
    """Download (or verify) one pinned extract. Returns True when the target
    file is present and matches the manifest exactly."""
    target = data_dir / str(entry["file"])
    if target.exists():
        actual_sha = sha256_file(target)
        actual_bytes = target.stat().st_size
        if actual_sha == entry["sha256"] and actual_bytes == entry["bytes"]:
            log(f"[skip] {entry['key']}: {entry['file']} already present and verified "
                f"({actual_bytes} bytes)")
            return True
        log(f"[FAIL] {entry['key']}: existing {entry['file']} does NOT match the manifest "
            f"(sha256 {actual_sha[:12]}…/{actual_bytes} vs pinned "
            f"{str(entry['sha256'])[:12]}…/{entry['bytes']}); delete it to re-download")
        return False
    entry_url = entry.get("url") or entry.get("download_url")
    log(f"[get] {entry['key']}: {entry_url}")
    response = fetch(opener, str(entry_url))
    content_type = response.headers.get("Content-Type", "")
    if "text/html" in content_type:
        # Warning page: extract the download-form action + hidden inputs and
        # GET that action (the uuid is session-bound to the cookie jar).
        page = response.read(2_000_000).decode("utf-8", "replace")
        response.close()
        file_url = extract_download_url(page)
        if not file_url:
            log(f"[FAIL] {entry['key']}: no download form found in the warning page")
            return False
        log(f"[get] {entry['key']}: following download form -> {file_url[:110]}…")
        response = fetch(opener, file_url)
        content_type = response.headers.get("Content-Type", "")
    disposition = response.headers.get("Content-Disposition", "")
    if disposition:
        log(f"[info] {entry['key']}: server filename {disposition[:80]}")
    partial = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    total = 0
    try:
        with open(partial, "wb") as out:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                total += len(chunk)
                out.write(chunk)
    finally:
        response.close()
    actual_sha = digest.hexdigest()
    if actual_sha != entry["sha256"] or total != entry["bytes"]:
        partial.unlink(missing_ok=True)
        log(f"[FAIL] {entry['key']}: downloaded file failed manifest verification "
            f"(sha256 {actual_sha[:12]}…/{total} vs pinned "
            f"{str(entry['sha256'])[:12]}…/{entry['bytes']}); partial file removed")
        return False
    partial.replace(target)
    log(f"[ok] {entry['key']}: {entry['file']} downloaded and verified "
        f"({total} bytes, sha256 {actual_sha[:12]}…, content-type {content_type})")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST),
                        help="pinned manifest JSON (default: scripts/philgeps-source-manifest.json)")
    parser.add_argument("--data-dir", default="/tmp",
                        help="target directory for the pinned extracts (default: /tmp)")
    parser.add_argument("--only", help="comma-separated source keys to provision (default: all pinned)")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the planned download URLs without downloading")
    args = parser.parse_args(argv)

    entries, error = load_manifest(Path(args.manifest))
    if error:
        log(f"[fatal] {error}")
        return 1
    assert entries is not None
    selected = set(args.only.split(",")) if args.only else None
    chosen = [entry for entry in entries if selected is None or entry["key"] in selected]
    if not chosen:
        log("[fatal] no sources selected")
        return 1
    data_dir = Path(args.data_dir)
    if args.dry_run:
        for entry in chosen:
            log(f"{entry['key']}: {entry.get('url') or entry.get('download_url')} "
                f"-> {data_dir / str(entry['file'])}")
        return 0
    data_dir.mkdir(parents=True, exist_ok=True)
    opener = open_with_cookies()
    ok = True
    for entry in chosen:
        try:
            if not download_entry(entry, data_dir, opener):
                ok = False
        except Exception as exc:  # network / IO errors fail loudly, never silently
            log(f"[FAIL] {entry['key']}: {type(exc).__name__}: {exc}")
            ok = False
    log("RESULT: " + ("PASS — all selected pinned extracts present and verified"
                      if ok else "FAIL — see errors above"))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
