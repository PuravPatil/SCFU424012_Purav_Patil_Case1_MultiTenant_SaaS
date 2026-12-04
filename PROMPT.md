# Original AI prompt (given to the AI coding agent – Google Antigravity)

> Case 1 – Multi-Tenant SaaS Architecture on Kubernetes · SC3436 Cloud Computing · Purav Patil (SCFU424012)

---

**Role:** You are a senior SaaS security engineer. Build a small but working **local prototype** of a multi-tenant SaaS backend where two enterprise customers share one platform and one database table, but can **never** access each other's records. Use only synthetic data and a local AWS emulator. Do not create any paid AWS resources.

## 1. Tech stack (must use)
- **Backend:** Python 3.11+, FastAPI, boto3 (low-level client for table management, `resource("dynamodb").Table` for items).
- **Cloud emulation:** Floci DynamoDB on `http://localhost:4566`, region `us-east-1`, dummy credentials `test` / `test`, endpoint taken from `AWS_ENDPOINT_URL`.
- **Frontend:** React 18 + Vite. The dev server proxies `/api` to `http://localhost:8000`.
- **Kubernetes:** do NOT deploy a cluster. Represent the isolation model in the architecture diagram, in `k8s/` manifests (Namespace, ServiceAccount, ResourceQuota, NetworkPolicy per tenant), and in a `/api/topology` endpoint. Label all of it **SIMULATED**.

## 2. Tenants and identity
- Two synthetic tenants: `tenant-acme` (Acme Logistics, Tenant A) and `tenant-globex` (Globex Retail, Tenant B). Each has a demo API key (sent in the `X-Api-Key` header; it stands in for a real login).
- The server resolves **API key → tenant_id**. The tenant must NEVER be taken from the URL or the body to choose data.
- Missing key → 401 `MISSING_API_KEY`; unknown key → 401 `INVALID_API_KEY`.

## 3. Data model (DynamoDB)
- `saas_records`: partition key `tenant_id`, sort key `record_id` (`INV-xxxxxxxx`). Attributes: customer, amount (Decimal), status (`OPEN|PAID|OVERDUE`), created_at. Seed 5 synthetic invoices per tenant on startup if the partition is empty.
- `saas_audit`: partition key `tenant_id`, sort key `event_id` (`<timestamp>#<rand>`). Attributes: actor_tenant, target_tenant, action, outcome (`ALLOWED|DENIED|NOT_FOUND`), detail.
- Both tables `PAY_PER_REQUEST`, created on startup if missing.

## 4. Isolation rules (implement all)
1. Every read/write uses the **caller's** `tenant_id` as the partition key (`Query` with `KeyConditionExpression`, `GetItem`/`DeleteItem` with the full key).
2. A single guard `assert_same_tenant(ctx, target, action)` is called whenever a request names a tenant. On mismatch it raises an exception that a FastAPI exception handler turns into **403 `TENANT_ACCESS_DENIED`** and writes a DENIED audit event into **both** the attacker's and the victim's audit partitions.
3. Fetching or deleting another tenant's record by ID returns **404** (same as "does not exist" – no existence leak).
4. A create request whose body contains `tenant_id` of another tenant → 403 and nothing is written.
5. Defence in depth: after a list query, assert that all items belong to the caller.
6. The audit log endpoint is itself tenant-scoped.

## 5. API
`GET /api/health`, `GET /api/topology`, `GET /api/me`, `GET /api/records`, `GET /api/tenants/{tenant_id}/records`, `GET /api/records/{record_id}`, `POST /api/records`, `POST /api/records/generate?count=3`, `DELETE /api/records/{record_id}` (conditional delete), `GET /api/audit`, `GET /api/aws-calls`.
- Log **every AWS API call** via botocore `before-call`/`after-call` hooks to `evidence/aws_api_calls.jsonl` and to an in-memory list.
- If `frontend/dist` exists, serve it at `/`.

## 6. Dashboard (React) – separate view per tenant
- Tenant switcher (Tenant A / Tenant B); the whole UI re-themes to the tenant colour and loads only that tenant's data.
- "Signed in as" card (tenant_id, namespace, partition, masked key), new-record form, "+3 synthetic" button.
- Records table for the current tenant only.
- **Cross-tenant access lab** buttons: list other tenant's records (expect 403), fetch other tenant's record by a leaked ID (expect 404), write with spoofed tenant_id (expect 403), no key (401), revoked key (401), and a control call for own records (200). Show the request, HTTP code, "as expected ✅ / UNEXPECTED ❌" and the JSON body.
- Isolation model panel (from `/api/topology`, marked SIMULATED), security audit log table, live AWS API call table.

## 7. Tests – `tests/run_tests.py`
FastAPI `TestClient` against the real emulator, writing `evidence/test_results.csv` and `.json` (`id, test, type, expected, actual, result, detail`). Include at least:
health; A lists own records only; B lists own records only; A creates a record visible to A and not to B; **REQUIRED: A requests B's records → 403 and no B data in the response**; reverse direction B→A → 403; IDOR fetch by ID → 404 for A, 200 for B; spoofed write → 403 and B's count unchanged; cross-tenant delete → 404 and the record survives; no key → 401; bad key → 401; DENIED event present in both audit partitions; audit log tenant-scoped.

## 8. Deliverables
README (setup, run, tests, assumptions, simulated parts), `docker-compose.yml` for Floci, `.env.example` with dummy values, architecture diagram, `k8s/` manifests, `.gitignore` excluding `node_modules`, `dist`, `.env`.

**Expected test result:** all tests pass. Tenant A can never see, change or confirm the existence of Tenant B's data, and every blocked attempt is audited.
