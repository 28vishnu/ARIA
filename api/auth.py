"""Owner authentication routes extracted from main.py.

Delegates to main's helpers at call time so existing monkeypatches and
security-storage bindings continue to behave identically.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

logger = logging.getLogger("aria")

router = APIRouter(tags=["JARVIS auth"])

# Long-lived owner session: sign in once per device; sessions survive app restarts.
APP_TOKEN_TTL_SECONDS = 365 * 24 * 60 * 60


class OwnerLoginRequest(BaseModel):
    telegram_id: str
    secret: str
    device_id: str


class OwnerLoginResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int = APP_TOKEN_TTL_SECONDS


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class RevokeDeviceRequest(BaseModel):
    device_id: str


@router.post("/app/login", response_model=OwnerLoginResponse)
async def app_owner_login(credentials: OwnerLoginRequest, request: Request):
    import main

    expected_id = os.getenv(main.OWNER_ID_ENV, "").strip()
    initial_password = os.getenv(main.OWNER_SECRET_ENV, "")
    token_secret = os.getenv(main.TOKEN_SECRET_ENV, "")
    device_id = str(credentials.device_id).strip()
    if not expected_id or not initial_password or len(token_secret) < 32:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "Private JARVIS sign-in is not configured. Set the owner ID, initial app password, and a 32+ character token-signing secret."
            },
        )
    if not device_id or len(device_id) > 128:
        return JSONResponse(status_code=400, content={"detail": "A valid device identifier is required."})

    client_key = main._login_client_key(request)
    retry_after = await main._login_retry_after(client_key)
    if retry_after:
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many failed sign-in attempts. Try again later."},
            headers={"Retry-After": str(retry_after)},
        )

    if not hmac.compare_digest(str(credentials.telegram_id).strip(), expected_id):
        await main._record_login_failure(client_key)
        return JSONResponse(status_code=401, content={"detail": "Invalid owner credentials."})
    collection = main._security_collection(request)
    if collection is None:
        return JSONResponse(
            status_code=503,
            content={"detail": "Persistent security storage is required. Configure MONGODB_URI and redeploy."},
        )
    try:
        record = await collection.find_one({"_id": expected_id})
        if record and record.get("password_hash"):
            valid = main._password_matches(str(credentials.secret), record)
        else:
            valid = hmac.compare_digest(str(credentials.secret), initial_password)
            if valid:
                salt, digest = main._password_hash(str(credentials.secret))
                await collection.update_one(
                    {"_id": expected_id},
                    {
                        "$set": {
                            "password_salt": salt,
                            "password_hash": digest,
                            "token_version": int((record or {}).get("token_version", 1)),
                            "created_at": int((record or {}).get("created_at", time.time())),
                        }
                    },
                    upsert=True,
                )
                record = await collection.find_one({"_id": expected_id})
        if not valid:
            await main._record_login_failure(client_key)
            return JSONResponse(status_code=401, content={"detail": "Invalid owner credentials."})
        await main._clear_login_failures(client_key)
        record = record or await collection.find_one({"_id": expected_id}) or {"token_version": 1}
        version = int(record.get("token_version", 1))
        token = main._make_owner_token(expected_id, device_id, version)
        await collection.update_one(
            {"_id": expected_id},
            {
                "$set": {
                    f"devices.{hashlib.sha256(device_id.encode()).hexdigest()[:32]}": {
                        "device_id": device_id,
                        "last_sign_in": int(time.time()),
                        "revoked": False,
                    }
                }
            },
            upsert=True,
        )
        return OwnerLoginResponse(access_token=token)
    except Exception:
        logger.exception("JARVIS owner sign-in failed due to persistent security storage error")
        return JSONResponse(
            status_code=503,
            content={"detail": "Could not complete secure sign-in. Check database connectivity."},
        )


@router.post("/app/change-password")
async def app_change_password(payload: ChangePasswordRequest, request: Request):
    import main

    owner_id = os.getenv(main.OWNER_ID_ENV, "").strip()
    collection = main._security_collection(request)
    if not owner_id or collection is None:
        return JSONResponse(
            status_code=503,
            content={"detail": "Persistent private-app security storage is unavailable."},
        )
    current = str(payload.current_password)
    new = str(payload.new_password)
    if not current or not new:
        return JSONResponse(status_code=400, content={"detail": "Current and new passwords are required."})
    if len(new) < 8:
        return JSONResponse(status_code=400, content={"detail": "New password must be at least 8 characters."})
    if len(new) > 1024:
        return JSONResponse(status_code=400, content={"detail": "New password is too long."})
    try:
        record = await collection.find_one({"_id": owner_id})
        if not record or not main._password_matches(current, record):
            return JSONResponse(status_code=401, content={"detail": "Current password is incorrect."})
        salt, digest = main._password_hash(new)
        await collection.update_one(
            {"_id": owner_id},
            {
                "$set": {
                    "password_salt": salt,
                    "password_hash": digest,
                    "token_version": int(record.get("token_version", 1)) + 1,
                    "password_changed_at": int(time.time()),
                }
            },
        )
        await main._clear_login_failures(main._login_client_key(request))
        return {"success": True, "message": "Password changed. Sign in again on your devices."}
    except Exception:
        logger.exception("JARVIS owner password change failed")
        return JSONResponse(
            status_code=503,
            content={"detail": "Could not save the new password. Try again later."},
        )


@router.post("/app/devices/revoke")
async def app_revoke_device(payload: RevokeDeviceRequest, request: Request):
    """Individually revoke a single device's access token without invalidating other devices."""
    import main

    owner_id = os.getenv(main.OWNER_ID_ENV, "").strip()
    collection = main._security_collection(request)
    device_id = str(payload.device_id or "").strip()
    if not device_id or len(device_id) > 128:
        return JSONResponse(status_code=400, content={"detail": "A valid device identifier is required."})
    if not owner_id or collection is None:
        return JSONResponse(
            status_code=503,
            content={"detail": "Persistent private-app security storage is unavailable."},
        )
    device_key = hashlib.sha256(device_id.encode()).hexdigest()[:32]
    try:
        await collection.update_one(
            {"_id": owner_id},
            {
                "$set": {
                    f"devices.{device_key}.device_id": device_id,
                    f"devices.{device_key}.revoked": True,
                    f"devices.{device_key}.revoked_at": int(time.time()),
                }
            },
            upsert=True,
        )
        return {"success": True, "revoked_device_id": device_id}
    except Exception:
        logger.exception("JARVIS device revocation failed")
        return JSONResponse(status_code=503, content={"detail": "Could not revoke device."})


@router.post("/app/token/rotate", response_model=OwnerLoginResponse)
async def app_rotate_token(request: Request):
    """Rotate the current owner token by bumping token_version and issuing a fresh token."""
    import main

    owner_id = getattr(request.state, "aria_owner", "") or os.getenv(main.OWNER_ID_ENV, "").strip()
    device_id = getattr(request.state, "aria_device_id", "") or "rotated-device"
    collection = main._security_collection(request)
    if not owner_id or collection is None:
        return JSONResponse(
            status_code=503,
            content={"detail": "Persistent private-app security storage is unavailable."},
        )
    try:
        record = await collection.find_one({"_id": owner_id}) or {}
        new_version = int(record.get("token_version", 1)) + 1
        await collection.update_one(
            {"_id": owner_id},
            {"$set": {"token_version": new_version, "rotated_at": int(time.time())}},
            upsert=True,
        )
        token = main._make_owner_token(owner_id, device_id, new_version)
        return OwnerLoginResponse(access_token=token)
    except Exception:
        logger.exception("JARVIS token rotation failed")
        return JSONResponse(status_code=503, content={"detail": "Could not rotate token."})
