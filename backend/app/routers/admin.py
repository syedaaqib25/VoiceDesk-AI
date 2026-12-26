"""Platform-only workspace inspection and provisioning."""

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request

from app.db import utc_now_iso
from app.models import AdminTenantOut, TenantPatch
from app.services.auth import require_access, require_platform

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(require_access), Depends(require_platform)],
)


@router.get("/tenants")
def tenants(request: Request) -> list[AdminTenantOut]:
    with request.app.state.database.connect() as conn:
        return [
            AdminTenantOut(**dict(row)) for row in conn.execute("SELECT * FROM tenants ORDER BY id")
        ]


@router.patch("/tenants/{tenant}/telephony")
@router.put("/tenants/{tenant}/telephony")
@router.patch("/tenants/{tenant}")
def patch_tenant(tenant: str, payload: TenantPatch, request: Request) -> AdminTenantOut:
    fields = payload.model_dump(exclude_unset=True)
    if not fields or any(v is None and k != "managed_did_number" for k, v in fields.items()):
        raise HTTPException(422, "Supply valid provisioning fields.")
    with request.app.state.database.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        column = "id" if tenant.isdecimal() else "slug"
        row = conn.execute(
            f"SELECT id,billing_mode FROM tenants WHERE {column}=?", (tenant,)
        ).fetchone()
        if not row:
            raise HTTPException(404, "Workspace not found.")
        if fields.get("managed_did_number") and row["billing_mode"] != "managed":
            raise HTTPException(409, "Managed numbers require a managed workspace.")
        # Only closed TenantPatch field names can reach the assignment list.
        assignments = ", ".join(f"{key}=?" for key in fields)
        try:
            updated = conn.execute(
                f"UPDATE tenants SET {assignments},updated_at=? WHERE id=? RETURNING *",
                (*fields.values(), utc_now_iso(), row["id"]),
            ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "Number already assigned.") from exc
        return AdminTenantOut(**dict(updated))
