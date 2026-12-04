"""
main.py - FastAPI backend for the Multi-Tenant SaaS prototype (Case 1).

Run:  uvicorn main:app --reload --port 8000   (from the backend/ folder)
Needs Floci (DynamoDB) on AWS_ENDPOINT_URL (default http://localhost:4566).

Isolation layers implemented here:
  1. Identity  - tenant comes from the API key, never from the request.
  2. Guard     - any request naming another tenant is rejected with 403 and audited.
  3. Data key  - tenant_id is the DynamoDB partition key; every read/write is keyed
                 by the caller's tenant, so another tenant's partition is unreachable.
  4. Re-check  - items read back are verified to belong to the caller (defence in depth).
Kubernetes namespace isolation is REPRESENTED (see k8s/ and /api/topology), not deployed.
"""
import random
import time
import uuid
from decimal import Decimal
from pathlib import Path

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import aws_client
from tenancy import TENANTS, TenantAccessDenied, TenantContext, assert_same_tenant, current_tenant

RECORDS_TABLE = "saas_records"
AUDIT_TABLE = "saas_audit"

app = FastAPI(title="Multi-Tenant SaaS - tenant-isolated records (Case 1)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

ddb = aws_client.client("dynamodb")          # control plane: create/list tables
_dynamo = aws_client.resource("dynamodb")    # data plane: put/get/query items


def table(name):
    return _dynamo.Table(name)


# ---------------------------------------------------------------- models
class RecordIn(BaseModel):
    customer: str = Field(min_length=2, max_length=60)
    amount: float = Field(gt=0, le=1_000_000)
    status: str = Field(default="OPEN", pattern="^(OPEN|PAID|OVERDUE)$")
    tenant_id: str | None = None      # accepted only so a spoofing attempt can be detected


# ---------------------------------------------------------------- helpers
def to_json(item: dict) -> dict:
    return {k: float(v) if isinstance(v, Decimal) else v for k, v in item.items()}


def audit(actor: str, target: str, action: str, outcome: str, detail: str = ""):
    """Write the audit event into the actor's partition - and into the target's
    partition too when it was a cross-tenant attempt, so the victim can see it."""
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    for owner in {actor, target} if target in TENANTS else {actor}:
        table(AUDIT_TABLE).put_item(Item={
            "tenant_id": owner, "event_id": f"{ts}#{uuid.uuid4().hex[:6]}", "ts": ts,
            "actor_tenant": actor, "target_tenant": target, "action": action,
            "outcome": outcome, "detail": detail})


def new_record(tenant_id: str, customer: str, amount: float, status: str) -> dict:
    return {"tenant_id": tenant_id, "record_id": f"INV-{uuid.uuid4().hex[:8].upper()}",
            "customer": customer, "amount": Decimal(str(round(amount, 2))), "status": status,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}


FAKE_CUSTOMERS = {
    "tenant-acme": ["Northwind Freight", "Blue Harbor Ports", "Sahyadri Movers", "Coastal Cargo", "RapidRail"],
    "tenant-globex": ["Urban Threads", "Pixel Mart", "Chai & Co", "Mega Basket", "Saffron Home"],
}


@app.exception_handler(TenantAccessDenied)
def on_denied(_: Request, exc: TenantAccessDenied):
    audit(exc.caller, exc.target, exc.action, "DENIED", "cross-tenant access blocked by tenant guard")
    return JSONResponse(status_code=403, content={
        "error": "TENANT_ACCESS_DENIED",
        "message": f"Access denied: {exc.caller} tried to {exc.action} belonging to {exc.target}.",
        "caller_tenant": exc.caller, "requested_tenant": exc.target})


# ---------------------------------------------------------------- bootstrap
@app.on_event("startup")
def bootstrap():
    existing = ddb.list_tables()["TableNames"]
    for name, sk in ((RECORDS_TABLE, "record_id"), (AUDIT_TABLE, "event_id")):
        if name not in existing:
            ddb.create_table(TableName=name, BillingMode="PAY_PER_REQUEST",
                             AttributeDefinitions=[{"AttributeName": "tenant_id", "AttributeType": "S"},
                                                   {"AttributeName": sk, "AttributeType": "S"}],
                             KeySchema=[{"AttributeName": "tenant_id", "KeyType": "HASH"},
                                        {"AttributeName": sk, "KeyType": "RANGE"}])
            ddb.get_waiter("table_exists").wait(TableName=name)
    rng = random.Random(5)
    for tid in TENANTS:
        if table(RECORDS_TABLE).query(KeyConditionExpression=Key("tenant_id").eq(tid), Limit=1)["Count"] == 0:
            for c in FAKE_CUSTOMERS[tid]:
                table(RECORDS_TABLE).put_item(Item=new_record(
                    tid, c, rng.uniform(500, 90000), rng.choice(["OPEN", "PAID", "OVERDUE"])))


# ---------------------------------------------------------------- public endpoints
@app.get("/api/health")
def health():
    try:
        names = ddb.list_tables()["TableNames"]
        ok = RECORDS_TABLE in names and AUDIT_TABLE in names
    except Exception:
        ok = False
    return {"endpoint": aws_client.ENDPOINT_URL, "emulator": aws_client.EMULATOR_NAME,
            "tables_ok": ok, "tables": [RECORDS_TABLE, AUDIT_TABLE]}


@app.get("/api/topology")
def topology():
    """SIMULATED Kubernetes isolation model (represented, not deployed)."""
    return {"simulated": True, "cluster": "saas-prod (not deployed)", "tenants": [
        {"tenant_id": tid, "name": t["name"], "namespace": t["k8s_namespace"],
         "service_account": f"{tid}-api", "network_policy": "deny-cross-namespace",
         "resource_quota": "cpu 2 / mem 4Gi", "dynamodb_partition": f"tenant_id = {tid}"}
        for tid, t in TENANTS.items()]}


# ---------------------------------------------------------------- tenant-scoped endpoints
@app.get("/api/me")
def me(ctx: TenantContext = Depends(current_tenant)):
    return {"tenant_id": ctx.tenant_id, "name": ctx.name, "namespace": TENANTS[ctx.tenant_id]["k8s_namespace"]}


@app.get("/api/records")
def list_my_records(ctx: TenantContext = Depends(current_tenant)):
    # Query is keyed on the CALLER's partition - other tenants' items cannot be returned.
    items = table(RECORDS_TABLE).query(KeyConditionExpression=Key("tenant_id").eq(ctx.tenant_id))["Items"]
    assert all(i["tenant_id"] == ctx.tenant_id for i in items)   # defence in depth
    return sorted((to_json(i) for i in items), key=lambda r: r["created_at"], reverse=True)


@app.get("/api/tenants/{tenant_id}/records")
def list_records_of(tenant_id: str, ctx: TenantContext = Depends(current_tenant)):
    """The endpoint used for the required test: tenant A asking for tenant B's records."""
    assert_same_tenant(ctx, tenant_id, "read records")
    return list_my_records(ctx)


@app.get("/api/records/{record_id}")
def get_record(record_id: str, ctx: TenantContext = Depends(current_tenant)):
    item = table(RECORDS_TABLE).get_item(Key={"tenant_id": ctx.tenant_id, "record_id": record_id}).get("Item")
    if item is None:
        # Same answer whether the id does not exist or belongs to another tenant -> no existence leak.
        audit(ctx.tenant_id, ctx.tenant_id, f"get {record_id}", "NOT_FOUND", "id not in caller partition")
        raise HTTPException(404, {"error": "RECORD_NOT_FOUND", "message": f"No record {record_id} for {ctx.tenant_id}."})
    return to_json(item)


@app.post("/api/records", status_code=201)
def create_record(body: RecordIn, ctx: TenantContext = Depends(current_tenant)):
    if body.tenant_id is not None:
        assert_same_tenant(ctx, body.tenant_id, "write records")
    item = new_record(ctx.tenant_id, body.customer, body.amount, body.status)
    table(RECORDS_TABLE).put_item(Item=item)
    audit(ctx.tenant_id, ctx.tenant_id, "create record", "ALLOWED", item["record_id"])
    return to_json(item)


@app.post("/api/records/generate", status_code=201)
def generate(count: int = 3, ctx: TenantContext = Depends(current_tenant)):
    rng = random.Random()
    made = []
    for _ in range(max(1, min(count, 20))):
        item = new_record(ctx.tenant_id, rng.choice(FAKE_CUSTOMERS[ctx.tenant_id]),
                          rng.uniform(500, 90000), rng.choice(["OPEN", "PAID", "OVERDUE"]))
        table(RECORDS_TABLE).put_item(Item=item)
        made.append(item["record_id"])
    audit(ctx.tenant_id, ctx.tenant_id, f"generate {len(made)} records", "ALLOWED")
    return {"created": made}


@app.delete("/api/records/{record_id}")
def delete_record(record_id: str, ctx: TenantContext = Depends(current_tenant)):
    try:
        table(RECORDS_TABLE).delete_item(Key={"tenant_id": ctx.tenant_id, "record_id": record_id},
                                         ConditionExpression="attribute_exists(record_id)")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            raise HTTPException(404, {"error": "RECORD_NOT_FOUND", "message": f"No record {record_id} for {ctx.tenant_id}."})
        raise
    audit(ctx.tenant_id, ctx.tenant_id, f"delete {record_id}", "ALLOWED")
    return {"deleted": record_id}


@app.get("/api/audit")
def my_audit(ctx: TenantContext = Depends(current_tenant)):
    items = table(AUDIT_TABLE).query(KeyConditionExpression=Key("tenant_id").eq(ctx.tenant_id),
                                     ScanIndexForward=False, Limit=40)["Items"]
    return items


@app.get("/api/aws-calls")
def aws_calls():
    return list(aws_client.RECENT_CALLS)[:60]


DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="dashboard")
