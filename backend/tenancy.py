"""
tenancy.py - tenant identity and the isolation guard.

The tenant is ALWAYS derived from the caller's API key on the server.
Anything the client sends that names a tenant (URL path, JSON body) is only
compared against that identity - it is never trusted to choose the data.

The API keys below are SYNTHETIC demo keys for a local prototype (they stand in
for a real login / JWT). They protect nothing real.
"""
from dataclasses import dataclass

from fastapi import Header, HTTPException

TENANTS = {
    "tenant-acme": {"name": "Acme Logistics", "api_key": "demo-key-acme-7f3a", "color": "#38bdf8",
                    "k8s_namespace": "tenant-acme"},
    "tenant-globex": {"name": "Globex Retail", "api_key": "demo-key-globex-91c2", "color": "#f472b6",
                      "k8s_namespace": "tenant-globex"},
}
_KEY_TO_TENANT = {t["api_key"]: tid for tid, t in TENANTS.items()}


@dataclass(frozen=True)
class TenantContext:
    tenant_id: str
    name: str


class TenantAccessDenied(Exception):
    def __init__(self, caller: str, target: str, action: str):
        self.caller, self.target, self.action = caller, target, action


def current_tenant(x_api_key: str | None = Header(default=None)) -> TenantContext:
    """FastAPI dependency: resolve the API key to exactly one tenant, or 401."""
    if not x_api_key:
        raise HTTPException(401, {"error": "MISSING_API_KEY", "message": "Send X-Api-Key header."})
    tenant_id = _KEY_TO_TENANT.get(x_api_key)
    if tenant_id is None:
        raise HTTPException(401, {"error": "INVALID_API_KEY", "message": "Unknown or revoked API key."})
    return TenantContext(tenant_id, TENANTS[tenant_id]["name"])


def assert_same_tenant(ctx: TenantContext, target_tenant: str, action: str):
    """The single isolation check every tenant-named request goes through."""
    if target_tenant != ctx.tenant_id:
        raise TenantAccessDenied(ctx.tenant_id, target_tenant, action)
