from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

PERMISSION_LEVELS = (
    "READ",
    "WRITE_FILES",
    "EXEC",
    "NETWORK",
    "DESTRUCTIVE",
    "DEPLOY",
    "CREDENTIALS",
)
APPROVAL_REQUIRED_LEVELS = frozenset({"DESTRUCTIVE", "DEPLOY", "CREDENTIALS"})

_ACTION_LEVELS: dict[str, str] = {}


def declare_action_level(action: str, level: str) -> str:
    norm = str(level or "").strip().upper()
    if norm not in PERMISSION_LEVELS:
        raise ValueError(f"Unknown permission level: {level!r}")
    _ACTION_LEVELS[str(action).strip()] = norm
    return norm


def get_action_level(action: str, default: str = "READ") -> str:
    return _ACTION_LEVELS.get(str(action).strip(), default)


def compute_args_hash(args: Any) -> str:
    encoded = json.dumps(args or {}, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _utc_now() -> str:
    return datetime.now(
        timezone.utc
    ).isoformat()


@dataclass(frozen=True)
class ApprovalRequest:
    request_id: str
    operation: str
    reason: str
    risk_level: str
    created_at: str
    expires_at: str | None = None
    metadata: dict[str, Any] | None = None
    args_hash: str = ""
    permission_level: str = "DESTRUCTIVE"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.request_id,
            "request_id": self.request_id,
            "action": self.operation,
            "operation": self.operation,
            "reason": self.reason,
            "risk_level": self.risk_level,
            "permission_level": self.permission_level,
            "args_hash": self.args_hash,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "metadata": dict(
                self.metadata or {}
            ),
        }


@dataclass(frozen=True)
class ApprovalDecision:
    request_id: str
    approved: bool
    decided_at: str
    decided_by: str
    reason: str
    approver_channel: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.request_id,
            "request_id": self.request_id,
            "approved": self.approved,
            "decided_at": self.decided_at,
            "decided_by": self.decided_by,
            "approver_channel": self.approver_channel,
            "reason": self.reason,
        }


class ApprovalManager:
    """
    Manages human approval requests.

    This component intentionally does not automatically approve
    production operations.

    A future Telegram/UI integration can call approve() or
    reject() after the Master reviews the request.
    """

    def __init__(
        self,
        *,
        request_timeout_seconds: float = 1800.0,
    ) -> None:

        if request_timeout_seconds <= 0:
            raise ValueError(
                "request_timeout_seconds must be positive."
            )

        self.request_timeout_seconds = float(
            request_timeout_seconds
        )

        self._counter = 0

        self._requests_by_id: dict[str, ApprovalRequest] = {}
        self._pending: dict[
            str,
            ApprovalRequest,
        ] = {}

        self._decisions: dict[
            str,
            ApprovalDecision,
        ] = {}

        self._events: dict[
            str,
            asyncio.Event,
        ] = {}

    def _next_id(self) -> str:
        self._counter += 1

        timestamp = datetime.now(
            timezone.utc
        ).strftime(
            "%Y%m%d%H%M%S"
        )

        return (
            f"approval-"
            f"{timestamp}-"
            f"{self._counter:04d}"
        )

    def create_request(
        self,
        *,
        operation: str,
        reason: str,
        risk_level: str,
        metadata: dict[str, Any] | None = None,
        args: Any = None,
        args_hash: str | None = None,
        ttl_seconds: float | None = None,
        permission_level: str = "DESTRUCTIVE",
    ) -> ApprovalRequest:

        operation = operation.strip()
        reason = reason.strip()
        risk_level = risk_level.strip().lower()
        perm = str(permission_level or "DESTRUCTIVE").strip().upper()
        if perm not in PERMISSION_LEVELS:
            raise ValueError(f"Invalid permission level: {permission_level!r}")

        if not operation:
            raise ValueError(
                "operation cannot be empty."
            )

        if not reason:
            raise ValueError(
                "reason cannot be empty."
            )

        if risk_level not in {
            "low",
            "medium",
            "high",
            "critical",
        }:
            raise ValueError(
                "Invalid risk level."
            )

        request_id = self._next_id()
        ttl = float(ttl_seconds) if ttl_seconds is not None else self.request_timeout_seconds
        now_dt = datetime.now(timezone.utc)
        expires_at = (now_dt + timedelta(seconds=ttl)).isoformat()
        computed_hash = args_hash if args_hash is not None else compute_args_hash(args)

        request = ApprovalRequest(
            request_id=request_id,
            operation=operation,
            reason=reason,
            risk_level=risk_level,
            created_at=now_dt.isoformat(),
            expires_at=expires_at,
            metadata=dict(
                metadata or {}
            ),
            args_hash=computed_hash,
            permission_level=perm,
        )

        self._requests_by_id[request_id] = request
        self._pending[
            request_id
        ] = request

        self._events[
            request_id
        ] = asyncio.Event()

        return request

    def approve(
        self,
        request_id: str,
        *,
        decided_by: str = "Master",
        reason: str = "Approved by Master.",
        approver_channel: str = "telegram",
    ) -> ApprovalDecision:

        return self._decide(
            request_id,
            approved=True,
            decided_by=decided_by,
            reason=reason,
            approver_channel=approver_channel,
        )

    def reject(
        self,
        request_id: str,
        *,
        decided_by: str = "Master",
        reason: str = "Rejected by Master.",
        approver_channel: str = "telegram",
    ) -> ApprovalDecision:

        return self._decide(
            request_id,
            approved=False,
            decided_by=decided_by,
            reason=reason,
            approver_channel=approver_channel,
        )

    def _decide(
        self,
        request_id: str,
        *,
        approved: bool,
        decided_by: str,
        reason: str,
        approver_channel: str = "telegram",
    ) -> ApprovalDecision:

        if request_id not in self._pending:
            existing = self._decisions.get(
                request_id
            )

            if existing:
                return existing

            raise KeyError(
                f"Unknown approval request: "
                f"{request_id}"
            )

        decision = ApprovalDecision(
            request_id=request_id,
            approved=approved,
            decided_at=_utc_now(),
            decided_by=decided_by,
            reason=reason.strip()
            or (
                "No reason provided."
            ),
            approver_channel=str(approver_channel or "unknown").strip(),
        )

        self._decisions[
            request_id
        ] = decision

        self._pending.pop(
            request_id,
            None,
        )

        event = self._events.get(
            request_id
        )

        if event:
            event.set()

        return decision

    async def wait_for_decision(
        self,
        request_id: str,
        *,
        timeout_seconds: float | None = None,
    ) -> ApprovalDecision | None:

        if request_id in self._decisions:
            return self._decisions[
                request_id
            ]

        if request_id not in self._pending:
            raise KeyError(
                f"Unknown approval request: "
                f"{request_id}"
            )

        event = self._events[
            request_id
        ]

        timeout = (
            float(timeout_seconds)
            if timeout_seconds is not None
            else self.request_timeout_seconds
        )

        if timeout <= 0:
            raise ValueError(
                "timeout_seconds must be positive."
            )

        try:
            await asyncio.wait_for(
                event.wait(),
                timeout=timeout,
            )

        except asyncio.TimeoutError:
            return None

        return self._decisions.get(
            request_id
        )

    def pending_requests(
        self,
    ) -> list[ApprovalRequest]:

        return list(
            self._pending.values()
        )

    def get_request(
        self,
        request_id: str,
    ) -> ApprovalRequest | None:

        return self._pending.get(
            request_id
        )

    def get_decision(
        self,
        request_id: str,
    ) -> ApprovalDecision | None:

        return self._decisions.get(
            request_id
        )

    def verify_approval(
        self,
        request_id: str,
        *,
        action: str | None = None,
        args: Any = None,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        """Verify an approval is granted, unexpired, and matches action + args_hash."""
        req = self._requests_by_id.get(request_id)
        decision = self._decisions.get(request_id)
        if req is None or decision is None:
            return False, "approval_not_found"
        if not decision.approved:
            return False, "approval_rejected"
        if action is not None and req.operation != action.strip():
            return False, "action_mismatch"
        if req.expires_at:
            current = now or datetime.now(timezone.utc)
            exp = datetime.fromisoformat(req.expires_at)
            if current >= exp:
                return False, "approval_expired"
        if args is not None and req.args_hash:
            if compute_args_hash(args) != req.args_hash:
                return False, "args_hash_mismatch"
        return True, "ok"

    def status(self) -> dict[str, Any]:
        return {
            "pending": [
                request.to_dict()
                for request in self._pending.values()
            ],
            "decisions": [
                decision.to_dict()
                for decision in self._decisions.values()
            ],
        }