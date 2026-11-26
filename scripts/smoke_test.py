"""Run every sample through the real pipeline and assert the expected decision.

    python scripts/smoke_test.py            # local extractor
    python scripts/smoke_test.py claude     # Claude extractor (needs ANTHROPIC_API_KEY)
    python scripts/smoke_test.py openai     # OpenAI extractor (needs OPENAI_API_KEY)

Uses a throwaway database so it never touches demo data.
"""
from __future__ import annotations

import os
import sys
import tempfile
import time

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="matchbook-test-")
os.environ.setdefault("STAGE_MIN_MS", "0")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db, pipeline  # noqa: E402
from app.main import manifest  # noqa: E402
from app.config import SAMPLES_DIR  # noqa: E402

EXPECTED = {
    "happy": ("approved", set()),
    "ec1": ("on_hold", {"OVER_PO_BALANCE", "LINE_NOT_ON_PO"}),
    "ec2": ("rejected", {"DUPLICATE"}),
    "ec3": ("on_hold", {"PO_INFERRED"}),
    "ec4": ("on_hold", {"BANK_MISMATCH"}),
    "scan": ("approved", {"WITHIN_TOLERANCE"}),
    "math": ("rejected", {"MATH_TOTAL"}),
}


def wait(run_id: str) -> dict:
    while not (pipeline.live(run_id) or {}).get("done"):
        time.sleep(0.05)
    return db.get_run(run_id)


def main():
    engine = sys.argv[1] if len(sys.argv) > 1 else "local"
    db.init(reset=True)
    failures = 0
    for s in manifest():
        rid = pipeline.start("sample", s["tag"], s["file"], str(SAMPLES_DIR / s["file"]), engine)
        r = wait(rid)
        codes = {f["code"] for f in r.get("findings") or []}
        want_dec, want_codes = EXPECTED[s["id"]]
        ok = r["decision"] == want_dec and want_codes <= codes
        failures += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {s['id']:<6} {r['extractor']:<7} {r['decision']:<9} "
              f"{(r['duration_ms'] or 0) / 1000:5.1f}s  {r['headline']}")
        print(f"        findings: {sorted(codes) or '-'}")
        if not ok:
            print(f"        expected {want_dec} with {sorted(want_codes)}")
            print("        extracted:", {k: v for k, v in (r.get("extracted") or {}).items() if k != "line_items"})
    # statefulness: the happy-path invoice sent a second time must be caught as a duplicate
    s = manifest()[0]
    r = wait(pipeline.start("sample", s["tag"], s["file"], str(SAMPLES_DIR / s["file"]), engine))
    ok = r["decision"] == "rejected"
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  rerun  happy path again -> {r['decision']}: {r['headline']}")
    print("\nall passed" if not failures else f"\n{failures} failure(s)")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
