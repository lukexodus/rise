#!/usr/bin/env python3
"""build_system_inventory.py v0.1.0 — RISE system inventory builder (D37).

Scans the repository and emits docs/system-inventory.json: a machine-generated,
checkable inventory of the pipeline estate (scripts + versions + roles), source
manifests (pinned documents), committed data artifacts (SHA-256 + generator +
status), UI routes, test suites and their opt-in environment gates. The
production architecture decision (docs/adr/0002) cites this inventory so its
claims are verifiable rather than narrative.

Stdlib only. Fail closed: expected categories that are missing or empty are
recorded in "gaps" and the exit code is 2 — an incomplete inventory is visible,
never silently partial. Output is deterministic apart from generated_utc
(--generated-utc override for reproducible rebuilds).

Usage:
  python3 scripts/build_system_inventory.py [--repo-root .] [--out docs/system-inventory.json]
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

GENERATOR = "build_system_inventory.py v0.1.0"

VERSION_RX = re.compile(r"\bv(\d+\.\d+\.\d+)\b")
GENERATOR_RX = re.compile(r"^GENERATOR\s*=\s*[\"']([^\"']+)[\"']", re.M)
DOCSTRING_RX = re.compile(r'^"""(.*?)"""', re.S | re.M)
ROUTE_RX = re.compile(r'path="([^"]+)"\s+element=\{?\s*(?:<ErrorBoundary>\s*)?<([A-Za-z]+)', re.S)
ENV_RX = re.compile(r"os\.environ\.get\(\s*[\"'](RISE_[A-Z0-9_]+)[\"']")

SCRIPT_KIND = [
    ("test_", "test_suite"),
    ("verify_", "independent_verifier"),
    ("import_", "ingestion_adapter"),
    ("check_", "guard"),
    ("build_", "artifact_builder"),
    ("download_", "source_acquisition"),
    ("reprovision_", "source_acquisition"),
]

EXPECTED_CATEGORIES = ["scripts", "manifests", "artifacts", "ui_routes", "test_suites"]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def script_version_and_role(path: Path):
    """Extract version + one-line role from a script's GENERATOR constant or
    module docstring first line ('name vX.Y.Z — role')."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None
    m = GENERATOR_RX.search(text)
    if m:
        gen = m.group(1)
        vm = VERSION_RX.search(gen)
        return (vm.group(1) if vm else None), gen
    dm = DOCSTRING_RX.search(text)
    if dm:
        first = dm.group(1).strip().splitlines()[0].strip()
        vm = VERSION_RX.search(first)
        role = first
        if vm:
            role = first[vm.end():].lstrip(" —–-").strip()
        return (vm.group(1) if vm else None), role or None
    return None, None


def script_kind(name: str):
    for prefix, kind in SCRIPT_KIND:
        if name.startswith(prefix):
            return kind
    return "utility"


def build_inventory(repo_root: Path):
    gaps = []
    scripts_dir = repo_root / "scripts"
    data_dir = repo_root / "rise-frontend" / "public" / "data"
    src_dir = repo_root / "rise-frontend" / "src"

    # --- scripts
    scripts = []
    if scripts_dir.is_dir():
        for p in sorted(scripts_dir.glob("*.py")):
            version, role = script_version_and_role(p)
            env_gates = sorted(set(ENV_RX.findall(p.read_text(encoding="utf-8", errors="replace"))))
            scripts.append({
                "path": str(p.relative_to(repo_root)),
                "kind": script_kind(p.name),
                "version": version,
                "role": role,
                "opt_in_env_gates": env_gates,
            })
    if not scripts:
        gaps.append("scripts: no Python scripts found under scripts/")

    # --- manifests
    manifests = []
    if scripts_dir.is_dir():
        for p in sorted(scripts_dir.glob("*manifest*.json")) + sorted(scripts_dir.glob("errata-declared-entries.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                gaps.append(f"manifests: {p.name} unreadable: {e}")
                continue
            docs = data.get("documents") or data.get("sources") or data.get("entries") or []
            # count companion pins too (e.g. the portal manifest v2 pins each
            # document's PDF AND its WP-JSON snapshot: 6 docs -> 12 pinned files)
            companion_fields = ("wp_json_sha256",)
            pinned_files = len(docs) if isinstance(docs, list) else None
            if isinstance(docs, list):
                pinned_files = sum(
                    1 + sum(1 for f in companion_fields if isinstance(d, dict) and d.get(f))
                    for d in docs)
            manifests.append({
                "path": str(p.relative_to(repo_root)),
                "manifest_version": data.get("manifest_version"),
                "pinned_items": pinned_files,
                "item_keys": [d.get("key") or d.get("id") for d in docs][:50] if isinstance(docs, list) else [],
                "sha256": sha256_file(p),
            })
    if not manifests:
        gaps.append("manifests: no source manifests found under scripts/")

    # --- artifacts
    artifacts = []
    if data_dir.is_dir():
        for p in sorted(data_dir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as e:
                gaps.append(f"artifacts: {p.name} unreadable: {e}")
                continue
            gen = data.get("generator")
            prov = data.get("provenance") or {}
            if gen is None:
                gen = prov.get("generator")
            # status lookup order: top-level, provenance, provenance.reconciliation
            status = data.get("status") or prov.get("status") or (prov.get("reconciliation") or {}).get("status")
            artifacts.append({
                "path": str(p.relative_to(repo_root)),
                "bytes": p.stat().st_size,
                "sha256": sha256_file(p),
                "generator": gen,
                "status": status,
                "artifact": data.get("artifact"),
            })
    if not artifacts:
        gaps.append("artifacts: no committed data artifacts under rise-frontend/public/data/")

    # --- UI routes
    ui_routes = []
    app_tsx = src_dir / "App.tsx"
    if app_tsx.exists():
        text = app_tsx.read_text(encoding="utf-8", errors="replace")
        for m in ROUTE_RX.finditer(text):
            ui_routes.append({"path": m.group(1), "element": m.group(2)})
    if not ui_routes:
        gaps.append("ui_routes: no routes found in rise-frontend/src/App.tsx")

    # --- test suites
    test_suites = []
    if scripts_dir.is_dir():
        for p in sorted(scripts_dir.glob("test_*.py")):
            text = p.read_text(encoding="utf-8", errors="replace")
            test_suites.append({
                "path": str(p.relative_to(repo_root)),
                "opt_in_env_gates": sorted(set(ENV_RX.findall(text))),
                "has_real_mode": "REAL" in text and "skipUnless" in text,
            })
    if not test_suites:
        gaps.append("test_suites: no test_*.py suites found under scripts/")

    inventory = {
        "artifact": "system-inventory",
        "generator": GENERATOR,
        "repo_root_note": "paths are relative to the repository root",
        "counts": {
            "scripts": len(scripts),
            "manifests": len(manifests),
            "artifacts": len(artifacts),
            "ui_routes": len(ui_routes),
            "test_suites": len(test_suites),
        },
        "scripts": scripts,
        "manifests": manifests,
        "artifacts": artifacts,
        "ui_routes": ui_routes,
        "test_suites": test_suites,
        "gaps": gaps,
    }
    return inventory


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--out", default=None)
    ap.add_argument("--generated-utc", default=None)
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    inventory = build_inventory(repo_root)
    inventory["generated_utc"] = args.generated_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    out = Path(args.out) if args.out else repo_root / "docs" / "system-inventory.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inventory, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    c = inventory["counts"]
    print(f"[inventory] scripts={c['scripts']} manifests={c['manifests']} artifacts={c['artifacts']} "
          f"routes={c['ui_routes']} suites={c['test_suites']} gaps={len(inventory['gaps'])}", file=sys.stderr)
    for g in inventory["gaps"]:
        print(f"[inventory] GAP: {g}", file=sys.stderr)
    print(f"[inventory] -> {out}", file=sys.stderr)
    return 2 if inventory["gaps"] else 0


if __name__ == "__main__":
    sys.exit(main())
