"""Device hub: deny-by-default, simulated first. Pipeline: allowlist -> kill switch/e-stop -> schema -> limits + digital-twin
dry-run -> heartbeat -> APPROVAL (always for actuators) -> execute -> verify state -> audit.

* Locks, heaters, ovens, high-power relays, motors and similar need a SECOND explicit confirmation (separate approval).
* Safety-critical classes (medical, vehicle, life-support, ...) are refused outright: JARVIS never controls them.
* /estop (or /stop) blocks every command; a missing heartbeat is treated as "stopped".
* Real hardware is reached only through adapters: http / Home Assistant (REST), mqtt (optional library) and a LOCAL BRIDGE
  that connects outward (no inbound ports). Only the simulated adapter is verified in this repository.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

from core.governance import Governance
from core.simulation import twin_predict
from core.tool_registry import REGISTRY, Tool

ROOT = Path(__file__).resolve().parents[1]
DOUBLE_CONFIRM = {"lock", "heater", "oven", "relay_high_power", "motor", "gas_valve", "garage_door"}
REFUSED = {"medical", "vehicle", "life_support", "aircraft", "pacemaker", "insulin_pump", "brake", "steering", "firearm"}
EVENT_RETENTION = 50


def load_manifests() -> dict[str, dict]:
    out = {}
    for f in sorted((ROOT / "data" / "devices").glob("*.json")):
        for d in json.loads(f.read_text(encoding="utf-8")).get("devices", []):
            out[d["id"]] = d
    return out


class DeviceHub:
    def __init__(self, store: Any, http: Any = None, clock=time.time, mqtt_publish=None) -> None:
        self.store, self.http, self._clock, self.mqtt_publish = store, http, clock, mqtt_publish
        self.gov = Governance(store)
        self.manifests = load_manifests()

    # ---- allowlist / state
    def allowed(self, did: str) -> bool:
        return bool(self.store.kv_get(f"device_allow:{did}"))

    def set_allowed(self, did: str, allow: bool, by: str) -> bool:
        if did not in self.manifests:
            return False
        if self.manifests[did]["class"] in REFUSED:
            return False
        self.store.kv_set(f"device_allow:{did}", allow)
        self.gov.audit(by, "device:allow" if allow else "device:deny", did)
        return True

    def state(self, did: str) -> dict:
        return self.store.kv_get(f"device_state:{did}") or dict(self.manifests[did].get("state", {}))

    def _heartbeat(self, did: str) -> None:
        self.store.kv_set(f"device_seen:{did}", self._clock())

    def alive(self, did: str) -> bool:
        seen = self.store.kv_get(f"device_seen:{did}")
        if seen is None:                         # never seen: simulated devices count as alive on first contact
            return self.manifests[did]["adapter"] == "sim"
        return self._clock() - seen <= self.manifests[did].get("heartbeat_timeout_s", 300)

    def needs_double(self, did: str) -> bool:
        return self.manifests[did]["class"] in DOUBLE_CONFIRM

    # ---- read-only
    def read(self, did: str) -> dict:
        m = self.manifests.get(did)
        if m is None or not self.allowed(did):
            return {"ok": False, "reason": "unknown or not allowed (deny by default): /devices allow <id>"}
        if m["class"] in REFUSED:
            return {"ok": False, "reason": "this device class is never controlled by JARVIS"}
        if not self.alive(did):
            return {"ok": False, "reason": "heartbeat lost: treated as stopped"}
        self._heartbeat(did)
        return {"ok": True, "device": did, "state": self.state(did)}

    def record_event(self, did: str, value: Any) -> bool:
        """Sensor event: rate limited, bounded retention."""
        key, now = f"device_events:{did}", self._clock()
        ev = self.store.kv_get(key) or []
        if ev and now - ev[-1]["t"] < 60 / max(1, self.manifests[did].get("rate_limit_per_min", 6)):
            return False
        self.store.kv_set(key, (ev + [{"t": now, "v": value}])[-EVENT_RETENTION:])
        return True

    # ---- dry run (no side effects)
    def dry_run(self, did: str, name: str, args: dict) -> dict:
        m = self.manifests[did]
        if m.get("commands", {}).get(name, {}).get("kind") == "move":      # robot: predict the new cell
            st = self.state(did)
            nx, ny = st["x"] + args.get("dx", 0), st["y"] + args.get("dy", 0)
            lim = m["limits"]
            bad = [] if 0 <= nx <= lim["x"]["max"] and 0 <= ny <= lim["y"]["max"] else [f"move to ({nx},{ny}) leaves the 0..{lim['x']['max']} grid"]
            if abs(args.get("dx", 0)) + abs(args.get("dy", 0)) == 0:
                bad.append("no movement requested")
            return {"ok": not bad, "violations": bad, "state": {**st, "x": nx, "y": ny, "moving": True}}
        return twin_predict(m, self.state(did), {"name": name, "args": args})

    # ---- the full pipeline (called ONLY by the device.command tool after approval)
    async def execute(self, did: str, name: str, args: dict, second_confirm: bool = False) -> dict:
        m = self.manifests.get(did)
        if self.gov.kill_state():
            return {"ok": False, "reason": "e-stop / kill switch engaged: all device commands are blocked"}
        if m is None or not self.allowed(did):
            return {"ok": False, "reason": "unknown or not allowed (deny by default)"}
        if m["class"] in REFUSED:
            return {"ok": False, "reason": "this device class is never controlled by JARVIS"}
        if not self.alive(did):
            return {"ok": False, "reason": "heartbeat lost: the device is treated as stopped"}
        rate = f"device_rate:{did}:{int(self._clock() // 60)}"
        if (self.store.kv_get(rate) or 0) >= m.get("rate_limit_per_min", 6):
            return {"ok": False, "reason": "rate limit for this device reached"}
        pred = self.dry_run(did, name, args)
        if not pred["ok"]:
            return {"ok": False, "reason": "dry-run refused: " + "; ".join(pred["violations"]), "stage": "dry_run"}
        if self.needs_double(did) and not second_confirm:
            return {"ok": False, "needs_second_confirmation": True, "predicted": pred["state"],
                    "reason": f"{m['class']} devices need a second, separate confirmation"}
        self.store.kv_set(rate, (self.store.kv_get(rate) or 0) + 1)
        result = await self._adapter(m, name, args, pred["state"])
        if not result["ok"]:
            self.gov.audit("device_hub", "device:failed", f"{did} {name} {result.get('reason', '')[:60]}")
            return result
        self._heartbeat(did)
        actual = self.state(did)
        verified = all(actual.get(k) == v for k, v in pred["state"].items())
        self.gov.audit("device_hub", "device:command", f"{did} {name} verified={verified} second_confirm={second_confirm}")
        return {"ok": verified, "device": did, "command": name, "predicted": pred["state"], "actual": actual, "verified": verified,
                "reason": "" if verified else "the device state did not match the prediction after the command"}

    async def _adapter(self, m: dict, name: str, args: dict, predicted: dict) -> dict:
        kind = m["adapter"]
        if kind == "sim":
            self.store.kv_set(f"device_state:{m['id']}", predicted)
            return {"ok": True}
        if kind in ("http", "homeassistant"):
            from core.tool_adapters import ssrf_blocked, web_off

            if web_off():
                return {"ok": False, "reason": "live web access is off (JARVIS_ENABLE_WEB=0)"}
            url = m["url"].replace("{command}", name)
            why = ssrf_blocked(url) if os.getenv("JARVIS_ALLOW_PRIVATE_HTTP") != "1" else None
            if why:
                return {"ok": False, "reason": f"blocked: {why} (home devices on a LAN need JARVIS_ALLOW_PRIVATE_HTTP=1 on local-full)"}
            headers = {n: os.environ[e] for n, e in (m.get("header_env") or {}).items() if os.getenv(e)}
            resp = await self.http.post(url, json={"command": name, **args}, headers=headers, timeout=10.0)
            if resp.status_code >= 400:
                return {"ok": False, "reason": f"device endpoint returned {resp.status_code}"}
            self.store.kv_set(f"device_state:{m['id']}", predicted)
            return {"ok": True}
        if kind == "mqtt":
            if self.mqtt_publish is None:
                return {"ok": False, "reason": "MQTT needs the optional paho-mqtt library and a broker (local-full). UNVERIFIED adapter."}
            await self.mqtt_publish(m["topic"], json.dumps({"command": name, **args}))
            self.store.kv_set(f"device_state:{m['id']}", predicted)
            return {"ok": True}
        if kind == "bridge":
            return {"ok": False, "reason": "bridge devices are executed by your LOCAL worker through the job queue (X5); see docs/DEVICE_HUB.md"}
        return {"ok": False, "reason": f"unknown adapter {kind!r}"}


# ------------------------------------------------------------------ tools
async def _device_command(args: dict, ctx) -> dict:
    hub = DeviceHub(ctx.store, ctx.extra.get("http"))
    return await hub.execute(args["device"], args["command"], args.get("args", {}), bool(args.get("second_confirm")))


async def _device_read(args: dict, ctx) -> dict:
    return DeviceHub(ctx.store, ctx.extra.get("http")).read(args["device"])


def register(registry=REGISTRY) -> None:
    if registry.get("device.command"):
        return
    ident = {"type": "string", "maxLength": 40}
    registry.register(Tool("device.read", "Read a device's state (read-only)", _device_read,
                           {"type": "object", "required": ["device"], "additionalProperties": False, "properties": {"device": ident}}, risk="read"))
    registry.register(Tool("device.command", "Send a command to a device (always needs your approval; locks, heaters, ovens, relays and motors need a second confirmation)",
                           _device_command, {"type": "object", "required": ["device", "command"], "additionalProperties": False,
                                             "properties": {"device": ident, "command": ident, "args": {"type": "object"}, "second_confirm": {"type": "boolean"}}},
                           risk="high", tags=frozenset({"actuator"}), timeout_s=20))
