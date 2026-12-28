#!/usr/bin/env python3
"""Guard against stale or contradictory PhilGEPS artifacts (review finding P0).

Checks that the committed frontend artifact was produced by the CURRENT
importer, that its provenance status agrees with its own scope gates, that
non-PASS scopes carry no headline totals, and that dist/ (when present) is
byte-identical to public/. It then runs the FULL independent audit
(scripts/verify_philgeps_independent.py, which does not import the importer):
every finding is recomputed from its published raw rows, and each scope's
unresolved count, notice statuses, gate and withheld headlines are DERIVED
from the findings for both scopes — so a zeroed count or a flipped gate cannot
hide unresolved findings behind a complete headline. Exit 0 = consistent;
exit 2 = stale/contradictory.

Usage: python scripts/check_procurement_artifact.py [--require-artifact]
Without --require-artifact a missing artifact is reported as SKIP (exit 0) so
the check can run before the first reviewed import is committed.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "rise-frontend" / "public" / "data" / "philgeps-batac.json"
DIST = ROOT / "rise-frontend" / "dist" / "data" / "philgeps-batac.json"


def load_importer_version() -> str:
    spec = importlib.util.spec_from_file_location("import_philgeps", ROOT / "scripts" / "import_philgeps.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SCRIPT_VERSION


def load_auditor():
    """The independent auditor (deliberately does not import the importer)."""
    spec = importlib.util.spec_from_file_location(
        "verify_philgeps_independent", ROOT / "scripts" / "verify_philgeps_independent.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def expected_status(data: dict) -> str:
    gates = {data[scope].get("gate_status") for scope in ("city_lgu", "location_context")}
    if "FAIL" in gates:
        return "FAIL"
    if "REVIEW" in gates:
        return "REVIEW"
    return "PASS"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-artifact", action="store_true", help="exit 2 when the artifact is missing")
    parser.add_argument("--data-dir", default=None,
                        help="raw source directory; when set, also run the independent raw-CSV "
                             "re-derivation (scripts/verify_philgeps_raw.py) as a release gate")
    args = parser.parse_args()
    problems: list[str] = []
    if not PUBLIC.exists():
        message = f"artifact missing: {PUBLIC}"
        if args.require_artifact:
            print(f"FAIL {message}")
            return 2
        print(f"SKIP {message} (no reviewed import committed yet)")
        return 0
    data = json.loads(PUBLIC.read_text(encoding="utf-8"))
    version = load_importer_version()
    generator = data.get("provenance", {}).get("generator", "")
    if generator != f"scripts/import_philgeps.py v{version}":
        problems.append(f"generator {generator!r} does not match current importer v{version}")
    status = data.get("provenance", {}).get("status")
    expected = expected_status(data)
    if status != expected:
        problems.append(f"provenance status {status!r} contradicts scope gates ({expected!r})")
    for scope in ("city_lgu", "location_context"):
        aggregate = data[scope]
        gate = aggregate.get("gate_status")
        if gate != "PASS":
            if aggregate.get("abc_total_php") is not None or aggregate.get("abc_total_status") != "withheld":
                problems.append(f"{scope}: gate {gate} but ABC headline is not withheld")
            if aggregate.get("contract_total_php") is not None or aggregate.get("contract_total_status") != "withheld":
                problems.append(f"{scope}: gate {gate} but contract headline is not withheld")
            if aggregate.get("top_notices") or not aggregate.get("top_notices_withheld"):
                problems.append(f"{scope}: gate {gate} but rankings are not withheld")
            for field in ("by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity"):
                for row in aggregate.get(field, []):
                    if row.get("abc_php") is not None or row.get("abc_complete") or not row.get("abc_withheld"):
                        problems.append(f"{scope}.{field}: row not marked withheld: {row}")
        if aggregate.get("abc_unresolved_count") and gate == "PASS":
            problems.append(f"{scope}: {aggregate['abc_unresolved_count']} unresolved notices but gate is PASS")
    # Full independent audit: findings recomputed from raw rows and every
    # gate/count/headline derived from the findings for both scopes.
    try:
        load_auditor().check_artifact(data)
    except AssertionError as error:
        problems.append(f"independent audit rejected the artifact: {error}")
    if args.data_dir:
        # Release gate: independently re-derive components and the COMPLETE
        # finding set from the SHA-verified raw CSVs, so omitted findings are
        # detected even when every published copy was altered consistently.
        import subprocess
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "verify_philgeps_raw.py"),
             "--json", str(PUBLIC), "--data-dir", args.data_dir],
            capture_output=True, text=True)
        tail = "\n".join((result.stdout or result.stderr).splitlines()[-25:])
        print(tail)
        if result.returncode != 0:
            problems.append(f"independent raw-CSV re-derivation failed (exit {result.returncode})")
    if DIST.exists() and DIST.read_bytes() != PUBLIC.read_bytes():
        problems.append("dist/data/philgeps-batac.json differs from public/data — rebuild dist")
    if problems:
        for problem in problems[:20]:
            print(f"FAIL {problem}")
        return 2
    print(f"OK artifact consistent: generator v{version}, status {status}, gates "
          f"{data['city_lgu'].get('gate_status')}/{data['location_context'].get('gate_status')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
