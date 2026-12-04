# 🛡️ TenantShield – Multi-Tenant SaaS Architecture on Kubernetes

**SC3436 Cloud Computing · B.Tech CSE (AI & ML), Sem V · Individual implementation activity**
**Case 1 – Multi-Tenant SaaS Architecture on Kubernetes**
**Student:** Purav Patil · **PRN:** SCFU424012

Two enterprise customers share one SaaS platform and **one DynamoDB table**, but neither can read, write, delete, or even confirm the existence of the other's records. The backend is tenant-scoped (the tenant comes from the caller's API key), data is partitioned by `tenant_id` in **DynamoDB (emulated by Floci)**, and every blocked attempt is audited. Kubernetes namespace isolation is **represented** in the architecture and in `k8s/` manifests, as the case asks. It is not deployed.

![architecture](docs/architecture.png)

---

## 1. What is real and what is simulated

| Part | Status |
|---|---|
| DynamoDB tables `saas_records`, `saas_audit` | **Real DynamoDB API calls** (boto3) against **Floci** on `http://localhost:4566` with dummy credentials |
| Tenant-scoped backend + isolation guard | Real, implemented in FastAPI (`backend/tenancy.py`, `backend/main.py`) |
| Two tenants and their API keys | **SYNTHETIC.** The demo keys stand in for a real login / JWT. |
| Invoice records | **SYNTHETIC** customers and amounts |
| Kubernetes (namespaces, ServiceAccounts, ResourceQuota, NetworkPolicy) | **SIMULATED / represented only:** `k8s/tenant-isolation.yaml`, the `/api/topology` endpoint, the dashboard panel, and the diagram. No cluster is deployed. |
| IAM `dynamodb:LeadingKeys` policy | **Illustrative only:** `k8s/iam-leading-keys-policy.json`, the production equivalent of the partition-key rule |

## 2. Isolation design – four layers

1. **Identity from the server, not the client.** `current_tenant()` maps `X-Api-Key` to exactly one `tenant_id`. A missing key returns 401 `MISSING_API_KEY`; an unknown key returns 401 `INVALID_API_KEY`.
2. **Tenant guard.** If a URL or body names a tenant, `assert_same_tenant()` compares it with the caller. A mismatch returns **403 `TENANT_ACCESS_DENIED`** and writes a `DENIED` audit event to **both** the attacker's and the victim's audit partitions.
3. **Partition-keyed data access.** `tenant_id` is the DynamoDB partition key. Every `Query`, `GetItem`, `PutItem` and `DeleteItem` uses the *caller's* tenant_id, so another tenant's partition is unreachable through this code. A leaked record ID from another tenant returns **404**, the same answer as "does not exist", so nothing leaks.
4. **Defence in depth.** Items read back are asserted to belong to the caller, and the audit log is tenant-scoped too.

In production, layer 3 would also be enforced by IAM (`dynamodb:LeadingKeys`) on each namespace's ServiceAccount role, and layer 1 by a real identity provider.

## 3. Folder structure

```
case1-multitenant-saas/
├── PROMPT.md                 ← original prompt given to the AI coding agent
├── README.md
├── docker-compose.yml        ← starts Floci
├── .env.example              ← dummy credentials / endpoint
├── backend/
│   ├── main.py               ← FastAPI API, DynamoDB access, audit, exception handler
│   ├── tenancy.py            ← tenants, API-key → tenant, assert_same_tenant guard
│   ├── aws_client.py         ← boto3 → local endpoint + AWS call logger
│   └── requirements.txt
├── frontend/                 ← React + Vite dashboard (src/App.jsx, src/tenants.js)
├── k8s/                      ← SIMULATED isolation manifests + illustrative IAM policy
├── tests/run_tests.py        ← normal + failure tests → evidence/
├── evidence/                 ← test_results.csv/.json, aws_api_calls.jsonl
├── screenshots/
└── docs/                     ← architecture.png/.svg, CODE_EXPLANATION.md
```

## 4. Setup and run

**Prerequisites:** Python 3.11+, Node.js 18+, and Docker Desktop (or the Floci CLI).

```bash
# 1) Floci (local AWS)
docker compose up -d                 # or: floci start && eval $(floci env)

# 2) Backend
cd backend
python -m venv .venv
.venv\Scripts\activate               # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
uvicorn main:app --reload --port 8000

# 3) Dashboard (new terminal)
cd frontend
npm install
npm run dev                          # → http://localhost:5173

# 4) Tests (new terminal, Floci running)
cd backend
python ../tests/run_tests.py
```
On startup the backend creates both tables and seeds 5 synthetic invoices per tenant.
Single-port option: run `npm run build`, and the backend then serves the dashboard at http://localhost:8000.

## 5. Using the dashboard
- **Tenant switcher** (top): *Acme Logistics – Tenant A* (blue) or *Globex Retail – Tenant B* (pink). Each tenant gets a separate view with its own colour, records, and audit log.
- **New record / +3 synthetic** writes into the current tenant's partition only.
- **Cross-tenant access lab** runs real requests as the current tenant against the other tenant:

| Button | Request | Expected |
|---|---|---|
| List Tenant B's records | `GET /api/tenants/tenant-globex/records` | **403** TENANT_ACCESS_DENIED |
| Fetch Tenant B's record by ID | `GET /api/records/<B's id>` | **404** RECORD_NOT_FOUND |
| Write into Tenant B (spoofed tenant_id) | `POST /api/records {tenant_id: "tenant-globex"}` | **403** |
| Call API with no API key | `GET /api/records` | **401** |
| Call API with a revoked key | `GET /api/records` with a fake key | **401** |
| Control: list my own records | `GET /api/tenants/tenant-acme/records` | **200** |

- **Isolation model** panel: the SIMULATED Kubernetes namespaces (`/api/topology`).
- **Security audit log**: DENIED / ALLOWED / NOT_FOUND events for the current tenant only.
- **Live AWS API calls**: every DynamoDB call going to `localhost:4566`.

## 6. Required test – Tenant A requests Tenant B's data

```
GET /api/tenants/tenant-globex/records
X-Api-Key: <Tenant A key>

HTTP 403
{
  "error": "TENANT_ACCESS_DENIED",
  "message": "Access denied: tenant-acme tried to read records belonging to tenant-globex.",
  "caller_tenant": "tenant-acme",
  "requested_tenant": "tenant-globex"
}
```
No Tenant B item is returned, and the backend never runs a query against B's partition. Tenant B's audit log then shows `tenant-acme → tenant-globex · read records · DENIED`.
Screenshots: `03_REQUIRED_tenantA_reads_tenantB_403.png`, `03a_REQUIRED_full_page_…png`, `08_tenantB_audit_log_shows_denied_attempts.png`.

## 7. Test results (expected vs actual)

| ID | Test | Type | Expected | Actual | Result |
|---|---|---|---|---|---|
| T01 | Backend reaches DynamoDB on the local emulator | normal | tables_ok=true via local endpoint | tables_ok=True endpoint=http://localhost:4566 | ✅ PASS |
| T02 | Tenant A lists own records | normal | HTTP 200, every item tenant_id=tenant-acme | HTTP 200, 5 items, all A=True | ✅ PASS |
| T03 | Tenant B lists own records (separate view) | normal | HTTP 200, every item tenant_id=tenant-globex | HTTP 200, 5 items, all B=True | ✅ PASS |
| T04 | Tenant A creates a record - visible to A only | normal | HTTP 201, tenant_id=A, listed for A, NOT listed for B | HTTP 201, tenant_id=tenant-acme, in A=True, in B=False | ✅ PASS |
| T05 | **REQUIRED - Tenant A requests Tenant B's records** | failure | HTTP 403 TENANT_ACCESS_DENIED, no Tenant B data in response | HTTP 403, error=TENANT_ACCESS_DENIED, B data leaked=False | ✅ PASS |
| T06 | Reverse direction - Tenant B requests Tenant A's records | failure | HTTP 403 TENANT_ACCESS_DENIED | HTTP 403, error=TENANT_ACCESS_DENIED | ✅ PASS |
| T07 | Tenant A fetches a Tenant B record by its ID (IDOR) | failure | A gets HTTP 404 (no existence leak); B gets 200 for the same ID | A: HTTP 404 RECORD_NOT_FOUND; B: HTTP 200 | ✅ PASS |
| T08 | Tenant A writes with spoofed tenant_id=B | failure | HTTP 403, Tenant B record count unchanged | HTTP 403, B count 5 -> 5 | ✅ PASS |
| T09 | Tenant A tries to delete a Tenant B record | failure | HTTP 404 for A, record still readable by B (200) | HTTP 404, B read after = 200 | ✅ PASS |
| T10 | Request without API key | failure | HTTP 401 MISSING_API_KEY | HTTP 401 MISSING_API_KEY | ✅ PASS |
| T11 | Request with unknown / revoked API key | failure | HTTP 401 INVALID_API_KEY | HTTP 401 INVALID_API_KEY | ✅ PASS |
| T12 | Denied attempt is written to the audit log (attacker + victim) | normal | DENIED event A->B present in A's and B's audit partitions | in A audit=True, in B audit=True | ✅ PASS |
| T13 | Audit log itself is tenant-scoped | normal | every event in A's audit involves tenant A | 9 events, all involve A=True | ✅ PASS |

**13 / 13 passed.** Full details are in `evidence/test_results.json`.

## 8. Evidence of local AWS API calls
`aws_client.py` hooks botocore `before-call` / `after-call` on every client and resource and logs each DynamoDB call (`ListTables, CreateTable, DescribeTable, PutItem, GetItem, Query, DeleteItem`) to `evidence/aws_api_calls.jsonl`, for example:
```json
{"ts": "2026-12-03T12:15:31", "service": "dynamodb", "operation": "Query", "endpoint": "http://localhost:4566", "http_status": 200, "latency_ms": 4.75}
```
The calls are also shown live on the dashboard and in `screenshots/09_aws_api_calls_local_dynamodb.png`.

## 9. Screenshots

| File | Shows |
|---|---|
| `01_normal_tenantA_view_own_records.png` | Tenant A view after creating "Deccan Traders" |
| `02_normal_tenantB_separate_view.png` | Tenant B view: different theme, only B's partition |
| `03_REQUIRED_tenantA_reads_tenantB_403.png` / `03a_…full_page` | **Required test:** 403 TENANT_ACCESS_DENIED |
| `04_failure_fetch_tenantB_record_by_id_404.png` | Leaked-ID (IDOR) attempt → 404 |
| `05_failure_spoofed_tenant_id_write_403.png` | Spoofed tenant_id write → 403 |
| `06_failure_no_api_key_401.png` | No API key → 401 |
| `07_control_own_records_200.png` | Control: own records → 200 |
| `08_tenantB_audit_log_shows_denied_attempts.png` | Victim's audit log shows A's denied attempts |
| `09_aws_api_calls_local_dynamodb.png` | boto3 → DynamoDB on `localhost:4566` |

## 10. Assumptions and limitations
- The API keys are static demo values in code. A real system would use an IdP (Cognito/OIDC) that issues a JWT with a `tenant_id` claim.
- Single-table / pooled model (one table, partition per tenant). Silo model (a table or account per tenant) is the stronger but costlier alternative.
- Kubernetes isolation is described, not enforced, because no cluster runs. In this prototype the isolation that actually runs is the application and data-key layers.
- `/api/topology` is public because it shows only the simulated design, never tenant data.
- Each evidence file records which emulator produced it (field `emulator`).
#   S C F U 4 2 4 0 1 2 _ P u r a v _ P a t i l _ C a s e 1 _ M u l t i T e n a n t _ S a a S  
 