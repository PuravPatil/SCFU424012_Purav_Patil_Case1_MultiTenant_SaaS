"""
run_tests.py - normal + failure tests for Case 1 (Multi-Tenant SaaS isolation).

Usage (Floci must be running on http://localhost:4566):
    cd backend
    python ../tests/run_tests.py

Writes evidence/test_results.csv and evidence/test_results.json (expected vs actual).
"""
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402
import main  # noqa: E402
from tenancy import TENANTS  # noqa: E402

A, B = "tenant-acme", "tenant-globex"
HA = {"X-Api-Key": TENANTS[A]["api_key"]}
HB = {"X-Api-Key": TENANTS[B]["api_key"]}
RESULTS = []


def record(tid, name, kind, expected, actual, passed, detail=""):
    RESULTS.append({"id": tid, "test": name, "type": kind, "expected": expected,
                    "actual": actual, "result": "PASS" if passed else "FAIL", "detail": detail})
    print(f"[{'PASS' if passed else 'FAIL'}] {tid} {name}\n        expected: {expected}\n        actual:   {actual}")


def err(body):
    return (body.get("detail") or body).get("error")


with TestClient(main.app) as c:
    h = c.get("/api/health").json()
    record("T01", "Backend reaches DynamoDB on the local emulator", "normal",
           "tables_ok=true via local endpoint", f"tables_ok={h['tables_ok']} endpoint={h['endpoint']}",
           h["tables_ok"] and "localhost" in h["endpoint"])

    ra = c.get("/api/records", headers=HA)
    a_items = ra.json()
    record("T02", "Tenant A lists own records", "normal", "HTTP 200, every item tenant_id=tenant-acme",
           f"HTTP {ra.status_code}, {len(a_items)} items, all A={all(i['tenant_id'] == A for i in a_items)}",
           ra.status_code == 200 and a_items and all(i["tenant_id"] == A for i in a_items))

    rb = c.get("/api/records", headers=HB)
    b_items = rb.json()
    record("T03", "Tenant B lists own records (separate view)", "normal", "HTTP 200, every item tenant_id=tenant-globex",
           f"HTTP {rb.status_code}, {len(b_items)} items, all B={all(i['tenant_id'] == B for i in b_items)}",
           rb.status_code == 200 and b_items and all(i["tenant_id"] == B for i in b_items))

    rc = c.post("/api/records", headers=HA, json={"customer": "Test Freight Co", "amount": 1234.5})
    new_id = rc.json().get("record_id")
    in_a = any(i["record_id"] == new_id for i in c.get("/api/records", headers=HA).json())
    in_b = any(i["record_id"] == new_id for i in c.get("/api/records", headers=HB).json())
    record("T04", "Tenant A creates a record - visible to A only", "normal",
           "HTTP 201, tenant_id=A, listed for A, NOT listed for B",
           f"HTTP {rc.status_code}, tenant_id={rc.json().get('tenant_id')}, in A={in_a}, in B={in_b}",
           rc.status_code == 201 and rc.json().get("tenant_id") == A and in_a and not in_b)

    # ---------------- REQUIRED TEST ----------------
    r = c.get(f"/api/tenants/{B}/records", headers=HA)
    leaked = any(i.get("tenant_id") == B for i in r.json()) if isinstance(r.json(), list) else False
    record("T05", "REQUIRED - Tenant A requests Tenant B's records", "failure",
           "HTTP 403 TENANT_ACCESS_DENIED, no Tenant B data in response",
           f"HTTP {r.status_code}, error={err(r.json())}, B data leaked={leaked}",
           r.status_code == 403 and err(r.json()) == "TENANT_ACCESS_DENIED" and not leaked,
           r.json().get("message", ""))

    r = c.get(f"/api/tenants/{A}/records", headers=HB)
    record("T06", "Reverse direction - Tenant B requests Tenant A's records", "failure",
           "HTTP 403 TENANT_ACCESS_DENIED", f"HTTP {r.status_code}, error={err(r.json())}",
           r.status_code == 403 and err(r.json()) == "TENANT_ACCESS_DENIED")

    b_id = b_items[0]["record_id"]
    r_as_a = c.get(f"/api/records/{b_id}", headers=HA)
    r_as_b = c.get(f"/api/records/{b_id}", headers=HB)
    record("T07", "Tenant A fetches a Tenant B record by its ID (IDOR)", "failure",
           "A gets HTTP 404 (no existence leak); B gets 200 for the same ID",
           f"A: HTTP {r_as_a.status_code} {err(r_as_a.json())}; B: HTTP {r_as_b.status_code}",
           r_as_a.status_code == 404 and r_as_b.status_code == 200, f"record {b_id}")

    before = len(c.get("/api/records", headers=HB).json())
    r = c.post("/api/records", headers=HA, json={"customer": "Spoof Ltd", "amount": 10, "tenant_id": B})
    after = len(c.get("/api/records", headers=HB).json())
    record("T08", "Tenant A writes with spoofed tenant_id=B", "failure",
           "HTTP 403, Tenant B record count unchanged",
           f"HTTP {r.status_code}, B count {before} -> {after}", r.status_code == 403 and before == after)

    r = c.delete(f"/api/records/{b_id}", headers=HA)
    still = c.get(f"/api/records/{b_id}", headers=HB).status_code
    record("T09", "Tenant A tries to delete a Tenant B record", "failure",
           "HTTP 404 for A, record still readable by B (200)", f"HTTP {r.status_code}, B read after = {still}",
           r.status_code == 404 and still == 200)

    r = c.get("/api/records")
    record("T10", "Request without API key", "failure", "HTTP 401 MISSING_API_KEY",
           f"HTTP {r.status_code} {err(r.json())}", r.status_code == 401 and err(r.json()) == "MISSING_API_KEY")

    r = c.get("/api/records", headers={"X-Api-Key": "demo-key-stolen-0000"})
    record("T11", "Request with unknown / revoked API key", "failure", "HTTP 401 INVALID_API_KEY",
           f"HTTP {r.status_code} {err(r.json())}", r.status_code == 401 and err(r.json()) == "INVALID_API_KEY")

    a_audit = c.get("/api/audit", headers=HA).json()
    b_audit = c.get("/api/audit", headers=HB).json()
    denied_a = any(e["outcome"] == "DENIED" and e["actor_tenant"] == A and e["target_tenant"] == B for e in a_audit)
    denied_b = any(e["outcome"] == "DENIED" and e["actor_tenant"] == A and e["target_tenant"] == B for e in b_audit)
    record("T12", "Denied attempt is written to the audit log (attacker + victim)", "normal",
           "DENIED event A->B present in A's and B's audit partitions",
           f"in A audit={denied_a}, in B audit={denied_b}", denied_a and denied_b)

    scoped = all(A in (e["actor_tenant"], e["target_tenant"]) for e in a_audit)
    record("T13", "Audit log itself is tenant-scoped", "normal",
           "every event in A's audit involves tenant A", f"{len(a_audit)} events, all involve A={scoped}", scoped)

out = ROOT / "evidence"
out.mkdir(exist_ok=True)
with (out / "test_results.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(RESULTS[0]))
    w.writeheader()
    w.writerows(RESULTS)
passed = sum(r["result"] == "PASS" for r in RESULTS)
(out / "test_results.json").write_text(json.dumps(
    {"run_at": time.strftime("%Y-%m-%d %H:%M:%S"), "endpoint": main.aws_client.ENDPOINT_URL,
     "emulator": main.aws_client.EMULATOR_NAME, "passed": passed, "total": len(RESULTS),
     "tests": RESULTS}, indent=2))
print(f"\n{passed}/{len(RESULTS)} tests passed -> evidence/test_results.csv, evidence/test_results.json")
sys.exit(0 if passed == len(RESULTS) else 1)
