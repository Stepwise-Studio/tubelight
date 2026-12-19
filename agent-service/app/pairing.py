"""Short-lived, single-use device pairing for the shared server API.

Pairing links an already authenticated account session to a device identifier. It
does not mint credentials or replace the configured identity provider.
"""
import hashlib
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from psycopg import AsyncConnection

from . import config
from .auth import current_user

router = APIRouter(prefix="/v1/pairing", tags=["pairing"])
PAIRING_TTL_SECONDS = 300


def _instance_id() -> UUID:
    value = config.env("TL_INSTANCE_ID")
    try:
        if not value:
            raise ValueError
        return UUID(value)
    except ValueError:
        raise HTTPException(503, "This server has no configured instance identity.") from None


def _code_hash(code: str) -> bytes:
    return hashlib.sha256(code.encode("utf-8")).digest()


async def _connect():
    if not config.SUPABASE_DB_URL:
        raise HTTPException(503, "Pairing requires the shared server database.")
    return await AsyncConnection.connect(config.SUPABASE_DB_URL, connect_timeout=5)


class RedeemRequest(BaseModel):
    code: str
    device_id: UUID
    device_name: str = ""


@router.post("")
async def create_pairing(user=Depends(current_user)):
    """Create a five-minute code for another authenticated device of this owner."""
    instance_id = _instance_id()
    code = secrets.token_urlsafe(24)
    async with await _connect() as conn:
        row = await (await conn.execute(
            "INSERT INTO langgraph.tubelight_device_pairings (instance_id, owner_id, code_hash, expires_at) "
            "VALUES (%s, %s, %s, now() + (%s * interval '1 second')) "
            "RETURNING id, expires_at",
            (instance_id, UUID(str(user["id"])), _code_hash(code), PAIRING_TTL_SECONDS),
        )).fetchone()
    return {"pairing_id": str(row[0]), "code": code, "expires_at": row[1]}


@router.post("/redeem")
async def redeem_pairing(body: RedeemRequest, user=Depends(current_user)):
    """Consume a code only from an authenticated session for the same owner."""
    instance_id = _instance_id()
    if len(body.code) > 128:
        raise HTTPException(400, "Invalid or expired pairing code.")
    async with await _connect() as conn:
        async with conn.transaction():
            row = await (await conn.execute(
                "UPDATE langgraph.tubelight_device_pairings SET redeemed_at = now(), device_id = %s, "
                "device_name = %s WHERE instance_id = %s AND owner_id = %s AND code_hash = %s "
                "AND redeemed_at IS NULL AND revoked_at IS NULL AND expires_at > now() "
                "RETURNING id, expires_at",
                (body.device_id, body.device_name[:120], instance_id,
                 UUID(str(user["id"])), _code_hash(body.code)),
            )).fetchone()
    if row is None:
        raise HTTPException(404, "Invalid or expired pairing code.")
    return {"pairing_id": str(row[0]), "device_id": str(body.device_id), "expires_at": row[1]}


@router.delete("/{pairing_id}", status_code=204)
async def revoke_pairing(pairing_id: UUID, user=Depends(current_user)):
    """Revoke a pairing record owned by the authenticated owner on this server."""
    instance_id = _instance_id()
    async with await _connect() as conn:
        row = await (await conn.execute(
            "UPDATE langgraph.tubelight_device_pairings SET revoked_at = now() "
            "WHERE id = %s AND instance_id = %s AND owner_id = %s AND revoked_at IS NULL "
            "RETURNING id",
            (pairing_id, instance_id, UUID(str(user["id"]))),
        )).fetchone()
    if row is None:
        raise HTTPException(404, "Pairing record not found.")
    return None
