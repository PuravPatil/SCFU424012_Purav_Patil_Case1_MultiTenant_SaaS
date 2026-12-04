"""
aws_client.py - one place that builds boto3 clients pointed at the LOCAL emulator
(Floci on http://localhost:4566) and records every AWS API call as evidence.

No real AWS account is used. Credentials are dummy values ("test"/"test").
"""
import json
import os
import time
from collections import deque
from pathlib import Path

import boto3
from botocore.config import Config

ENDPOINT_URL = os.getenv("AWS_ENDPOINT_URL", "http://localhost:4566")
REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
EMULATOR_NAME = os.getenv("EMULATOR_NAME", "Floci")

# Evidence file: one JSON line per AWS API call made by the backend.
EVIDENCE_DIR = Path(__file__).resolve().parent.parent / "evidence"
EVIDENCE_DIR.mkdir(exist_ok=True)
CALL_LOG_PATH = EVIDENCE_DIR / "aws_api_calls.jsonl"

RECENT_CALLS: deque = deque(maxlen=200)  # shown live on the dashboard


def _before_call(context, **_):
    context["_t0"] = time.perf_counter()


def _after_call(http_response, model, context, **_):
    entry = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "service": model.service_model.service_name,
        "operation": model.name,
        "endpoint": ENDPOINT_URL,
        "http_status": getattr(http_response, "status_code", None),
        "latency_ms": round((time.perf_counter() - context.get("_t0", time.perf_counter())) * 1000, 2),
    }
    RECENT_CALLS.appendleft(entry)
    with CALL_LOG_PATH.open("a") as f:
        f.write(json.dumps(entry) + "\n")


_KW = dict(
    endpoint_url=ENDPOINT_URL,
    region_name=REGION,
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),        # dummy credentials
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
    config=Config(retries={"max_attempts": 1}, connect_timeout=3, read_timeout=10),
)


def _hook(c):
    c.meta.events.register("before-call.*.*", _before_call)
    c.meta.events.register("after-call.*.*", _after_call)
    return c


def client(service: str):
    """Low-level boto3 client that talks to the local emulator, never to real AWS."""
    return _hook(boto3.client(service, **_KW))


def resource(service: str):
    """High-level boto3 resource (e.g. dynamodb.Table) on the same local endpoint."""
    r = boto3.resource(service, **_KW)
    _hook(r.meta.client)
    return r
