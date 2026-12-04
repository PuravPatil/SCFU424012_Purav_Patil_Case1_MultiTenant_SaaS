# 🧠 Code explanation + live-modification prep – Case 1

## Selected code block: tenant identity + guard + partition-keyed access

```python
# tenancy.py
def current_tenant(x_api_key: str | None = Header(default=None)) -> TenantContext:
    if not x_api_key:
        raise HTTPException(401, {"error": "MISSING_API_KEY", ...})          # (A)
    tenant_id = _KEY_TO_TENANT.get(x_api_key)
    if tenant_id is None:
        raise HTTPException(401, {"error": "INVALID_API_KEY", ...})
    return TenantContext(tenant_id, TENANTS[tenant_id]["name"])

def assert_same_tenant(ctx, target_tenant, action):                         # (B)
    if target_tenant != ctx.tenant_id:
        raise TenantAccessDenied(ctx.tenant_id, target_tenant, action)

# main.py
@app.get("/api/tenants/{tenant_id}/records")
def list_records_of(tenant_id: str, ctx = Depends(current_tenant)):
    assert_same_tenant(ctx, tenant_id, "read records")                      # (B)
    return list_my_records(ctx)

def list_my_records(ctx = Depends(current_tenant)):
    items = table("saas_records").query(
        KeyConditionExpression=Key("tenant_id").eq(ctx.tenant_id))["Items"]  # (C)
    assert all(i["tenant_id"] == ctx.tenant_id for i in items)              # (D)
    ...

@app.exception_handler(TenantAccessDenied)
def on_denied(_, exc):
    audit(exc.caller, exc.target, exc.action, "DENIED", ...)                # (E)
    return JSONResponse(status_code=403, content={"error": "TENANT_ACCESS_DENIED", ...})
```

**How it works**

- **(A) Who is calling?** `current_tenant` is a FastAPI *dependency*, so every tenant endpoint gets `ctx` automatically. The tenant comes **only** from the API key, looked up on the server. The client cannot pick its tenant by changing a URL or a JSON field.
- **(B) The guard.** When a request *names* a tenant (path `tenant_id` or body `tenant_id`), it is compared with `ctx.tenant_id`. A mismatch raises `TenantAccessDenied`. That is how the required test, **Tenant A asking for Tenant B's records**, is rejected before any database call.
- **(C) The data layer cannot cross tenants.** `tenant_id` is the DynamoDB **partition key**. The query is built from `ctx.tenant_id`, never from user input, so DynamoDB only ever returns items from the caller's partition. For `GET /api/records/{id}` the key is `{tenant_id: caller, record_id: id}`. A leaked ID from tenant B therefore finds nothing and returns **404** (the same reply as a non-existent ID, so nothing leaks).
- **(D) Defence in depth.** Even if a future bug changed the query, the assertion stops foreign items from being returned.
- **(E) Audit.** The exception handler writes a `DENIED` event into **both** tenants' audit partitions: the attacker's (accountability) and the victim's (visibility). It then returns a clean 403 JSON body.

**Why 403 in one case and 404 in the other?** For the path `/tenants/B/records` the caller openly asks for another tenant, so the request is *forbidden* (403). For `/records/<id>` the caller only has an ID; answering 403 would confirm that the ID exists somewhere, so the API answers 404.

**How Kubernetes fits (represented):** each tenant's API runs in its own namespace (`tenant-acme`, `tenant-globex`) with its own ServiceAccount, a ResourceQuota (noisy-neighbour control) and a `deny-cross-namespace` NetworkPolicy. In EKS, the ServiceAccount's IAM role would carry `dynamodb:LeadingKeys = <tenant>`, the infrastructure version of layer (C). See `k8s/`.

---

## Likely viva questions

| Question | Answer |
|---|---|
| Where is DynamoDB used? | `aws_client.client("dynamodb")` for `ListTables`/`CreateTable`; `aws_client.resource("dynamodb").Table` for `PutItem`, `GetItem`, `Query`, `DeleteItem` (conditional). |
| Pooled or silo model? | Pooled: one table shared by all tenants, isolated by partition key. Silo would be one table or account per tenant (stronger, costlier). |
| What stops a tenant from putting another tenant_id in the body? | `create_record` calls `assert_same_tenant` when `tenant_id` is present (403), and it always writes with `ctx.tenant_id` anyway. |
| Why is `Scan` never used? | A Scan reads every partition. Tenant code only uses `Query`/`GetItem`, keyed by the caller's partition. |
| Is the audit log isolated too? | Yes: `/api/audit` queries the caller's audit partition (test T13). |
| What is simulated? | Kubernetes, IAM, and real authentication (demo keys). The isolation logic and the DynamoDB calls are real. |

---

## Live modification – predict, then demonstrate

### 1. "Add a third tenant"
- **Edit:** add `"tenant-initech": {...}` to `TENANTS` in `tenancy.py`, a customer list in `FAKE_CUSTOMERS` (`main.py`), and an entry in `frontend/src/tenants.js`. Restart the backend.
- **Prediction:** startup seeds 5 records in a new partition `tenant_id = tenant-initech`. Initech sees only its own 5 records; any cross-tenant request among the 3 tenants returns 403. No code change is needed in the guard.

### 2. "Return 403 instead of 404 when fetching another tenant's record ID"
- **Edit:** in `get_record`, when the item is `None`, look the ID up with a GSI or a scan and raise `TenantAccessDenied` if it exists elsewhere.
- **Prediction:** the fetch-by-ID attack shows 403 and is audited as DENIED. **Trade-off:** this now leaks that the ID exists, which is why the original design uses 404.

### 3. "Add a read-only key for Tenant A"
- **Edit:** give `TENANTS` entries a `role`, return it in `TenantContext`, and in `create_record`/`delete_record` raise 403 `READ_ONLY` if `role == "viewer"`.
- **Prediction:** with the viewer key, GET returns 200, POST/DELETE return 403, and the data is unchanged.

### 4. "Limit the amount to ₹ 5,00,000"
- **Edit:** `RecordIn.amount: float = Field(gt=0, le=500_000)`.
- **Prediction:** creating a record with amount 600000 returns **422** (Pydantic validation); nothing is written to DynamoDB, so no `PutItem` appears in the AWS call log.

### 5. "Block a revoked key without restarting"
- **Edit:** keep a `REVOKED = set()` in `tenancy.py`, check it in `current_tenant`, and add `POST /api/keys/revoke`.
- **Prediction:** after revoking, the same key returns 401 `INVALID_API_KEY`.
