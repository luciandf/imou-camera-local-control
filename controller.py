#!/usr/bin/env python3
"""Frigate MQTT -> Imou DVRIP spotlight bridge.

The bundled imou_dvrip.py implements the locally verified IPC-F42FE transport.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import queue
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
from imou_dvrip import DvripClient

LOG = logging.getLogger("imou-spotlight")


def as_bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"Expected a Boolean, got {value!r}")
    return value


def to_wire_profiles(config: dict) -> list[list[dict]]:
    """The tested setTemporaryConfig expects [[profile0, profile1, ...]]."""
    profiles = config.get("table")
    if not isinstance(profiles, list) or not profiles:
        raise ValueError("LightingScheme is missing its profile table")
    if not all(isinstance(p, dict) and "LightingMode" in p for p in profiles):
        raise ValueError("Unexpected LightingScheme profile structure")
    return [copy.deepcopy(profiles)]


def white_profiles(config: dict) -> list[list[dict]]:
    wire = to_wire_profiles(config)
    for profile in wire[0]:
        profile["LightingMode"] = "WhiteMode"
    return wire


def validate_brightness(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("illumination brightness must be an integer from 1 to 100")
    return value


def validate_lighting_v2(table: Any) -> None:
    """Validate the observed [channel][profile][light] layout; never guess."""
    if not isinstance(table, list) or not table:
        raise ValueError("Unexpected Lighting_V2 channel layout")
    for channel in table:
        if not isinstance(channel, list) or not channel:
            raise ValueError("Unexpected Lighting_V2 profile layout")
        for profile in channel:
            if not isinstance(profile, list) or not profile or not all(
                isinstance(light, dict) and isinstance(light.get("LightType"), str)
                for light in profile
            ):
                raise ValueError("Unexpected Lighting_V2 light layout")
            white = [light for light in profile if light["LightType"] == "WhiteLight"]
            if len(white) != 1 or not isinstance(white[0].get("Mode"), str):
                raise ValueError("Expected one WhiteLight entry per Lighting_V2 profile")


def illumination_profiles(table: Any, mode: str, brightness: int) -> list:
    validate_lighting_v2(table)
    if mode not in {"manual", "auto"}:
        raise ValueError("Invalid illumination override mode")
    validate_brightness(brightness)
    wire = copy.deepcopy(table)
    for channel in wire:
        for profile in channel:
            for light in profile:
                if light["LightType"] != "WhiteLight":
                    continue
                light["Mode"] = "Manual" if mode == "manual" else "Auto"
                if mode == "manual":
                    near = light.get("NearLight")
                    if not isinstance(near, list) or len(near) != 1 or not isinstance(
                        near[0], dict
                    ) or "Light" not in near[0]:
                        raise ValueError("Unsupported WhiteLight NearLight layout")
                    # Preserve angle, brightness cap, and every unrelated field.
                    near[0]["Light"] = brightness
    return wire


class DvripSpotlight:
    def __init__(self, ip: str, user: str, password: str, timeout: int = 5):
        self.ip, self.user, self.password, self.timeout = ip, user, password, timeout

    def _client(self):
        return DvripClient(self.ip, self.user, self.password, timeout=self.timeout)

    def read_original(self) -> dict:
        client = self._client()
        try:
            client.login()
            response = client.rpc("configManager.getConfig", {"name": "LightingScheme"})
            if response.get("result") is not True:
                raise RuntimeError(f"LightingScheme getConfig failed: {response}")
            table = response["params"]["table"]
            to_wire_profiles(table)  # validate before persisting
            return table
        finally:
            client.close()

    def read_lighting_v2(self) -> list:
        client = self._client()
        try:
            client.login()
            response = client.rpc("configManager.getConfig", {"name": "Lighting_V2"})
            if response.get("result") is not True:
                raise RuntimeError(f"Lighting_V2 getConfig failed: {response}")
            table = response["params"]["table"]
            validate_lighting_v2(table)
            return table
        finally:
            client.close()

    @staticmethod
    def _write(client, name: str, table: list) -> None:
        response = client.rpc(
            "configManager.setTemporaryConfig", {"name": name, "table": table}
        )
        if response.get("result") is not True:
            raise RuntimeError(f"{name} setTemporaryConfig failed: {response}")

    def apply(self, wire_profiles: list[list[dict]]) -> None:
        client = self._client()
        try:
            client.login()
            self._write(client, "LightingScheme", wire_profiles)
        finally:
            client.close()

    def apply_pair(self, scheme: list, lighting_v2: list, *, restoring: bool = False) -> None:
        """Use one authenticated session for the experimentally verified sequence."""
        validate_lighting_v2(lighting_v2)
        client = self._client()
        try:
            client.login()
            if restoring:
                # Restore the scheme first to extinguish the white light.
                # Even if the first write fails, attempt the second; the caller
                # retains BOTH snapshots on any error and retries the pair.
                try:
                    self._write(client, "LightingScheme", scheme)
                finally:
                    self._write(client, "Lighting_V2", lighting_v2)
            else:
                self._write(client, "Lighting_V2", lighting_v2)
                self._write(client, "LightingScheme", scheme)
        finally:
            client.close()


@dataclass
class Camera:
    key: str
    ip: str
    frigate_id: str
    zones: set[str]
    auto_enabled: bool = False
    original: dict | None = None
    original_v2: list | None = None
    illumination_mode: str = "default"
    brightness: int = 50
    applied_brightness: int | None = None
    light_on: bool = False
    restore_pending: bool = False  # interrupted or failed write/restore, not normal illumination
    manual_until: float = 0
    auto_hold_until: float = 0
    first_on_at: float = 0
    active_ids: dict[str, float] = field(default_factory=dict)
    suppressed_ids: set[str] = field(default_factory=set)
    retry_after: float = 0
    last_command_error: str = ""


class Controller:
    def __init__(self, config: dict, *, driver_factory=DvripSpotlight, mqtt_client=None, clock=time.monotonic):
        self.cfg = config
        self.clock = clock
        self.stop_requested = False
        self.events: queue.Queue[tuple[str, str, bool]] = queue.Queue()
        self.state_path = Path(config["settings"].get("state_file", "/data/state.json"))
        self.prefix = config["mqtt"].get("topic_prefix", "imou_spotlight").rstrip("/")
        self.frigate_topic = config["mqtt"].get("frigate_events_topic", "frigate/events")
        self.mqtt_cfg = config["mqtt"]
        s = config["settings"]
        self.manual_seconds = float(s.get("manual_seconds", 60))
        self.off_delay = float(s.get("off_delay_seconds", 60))
        self.max_on = float(s.get("max_on_seconds", 300))
        self.stale_after = float(s.get("stale_event_seconds", 300))
        self.retry_seconds = float(s.get("retry_seconds", 10))
        self.tick_seconds = float(s.get("tick_seconds", 0.5))
        for k in ("manual_seconds", "off_delay_seconds", "max_on_seconds", "stale_event_seconds", "retry_seconds", "tick_seconds"):
            if float(s.get(k, 1)) <= 0:
                raise ValueError(f"{k} must be positive")
        if self.manual_seconds > self.max_on:
            raise ValueError("manual_seconds must be <= max_on_seconds")

        self.cameras: dict[str, Camera] = {}
        self.drivers = {}
        password = os.environ.get("CAMERA_PASSWORD", "")
        if not password:
            raise ValueError("CAMERA_PASSWORD must be set")
        for entry in config["cameras"]:
            key = entry["id"]
            if key in self.cameras:
                raise ValueError(f"Duplicate camera ID {key}")
            if "/" in key or not key or " " in key:
                raise ValueError(f"Invalid camera ID {key!r}")
            zone_names = entry.get("zones", [])
            if not isinstance(zone_names, list) or not all(
                isinstance(zone, str) and zone for zone in zone_names
            ):
                raise ValueError(f"{key}: zones must be a list of non-empty strings")
            if "*" in zone_names and len(zone_names) != 1:
                raise ValueError(f"{key}: wildcard zone '*' must be used alone")
            illumination = entry.get("illumination", {})
            if not isinstance(illumination, dict):
                raise ValueError(f"{key}: illumination must be an object")
            mode = illumination.get("mode", "default")
            if mode not in ("default", "manual", "auto"):
                raise ValueError(f"{key}: illumination mode must be default, manual, or auto")
            brightness = validate_brightness(illumination.get("brightness", 50))
            camera = Camera(
                key=key, ip=entry["ip"], frigate_id=entry["frigate_camera"],
                zones=set(zone_names),
                auto_enabled=as_bool(entry.get("auto_enabled", False)),
                illumination_mode=mode, brightness=brightness,
            )
            self.cameras[key] = camera
            self.drivers[key] = driver_factory(
                camera.ip, entry.get("username", "admin"), password,
                timeout=int(entry.get("timeout", 5)),
            )
        self.frigate_to_key = {c.frigate_id: c.key for c in self.cameras.values()}
        if len(self.frigate_to_key) != len(self.cameras):
            raise ValueError("Each Frigate camera ID must map to exactly one physical camera")

        self._load_state()
        self.mqtt = mqtt_client or mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id="imou-frigate-spotlight",
            clean_session=True,
        )
        username = os.environ.get("MQTT_USERNAME", "")
        if username:
            self.mqtt.username_pw_set(username, os.environ.get("MQTT_PASSWORD", ""))
        self.mqtt.will_set(f"{self.prefix}/availability", "offline", qos=1, retain=True)
        self.mqtt.on_connect = self._on_connect
        self.mqtt.on_message = self._on_message
        self.mqtt.on_disconnect = self._on_disconnect

    def _load_state(self) -> None:
        if not self.state_path.exists():
            return
        raw = json.loads(self.state_path.read_text())
        for key, entry in raw.get("cameras", {}).items():
            if key not in self.cameras:
                continue
            cam = self.cameras[key]
            cam.auto_enabled = bool(entry.get("auto_enabled", cam.auto_enabled))
            if cam.illumination_mode == "manual" and "brightness" in entry:
                cam.brightness = validate_brightness(entry["brightness"])
            original = entry.get("pending_restore")
            if original is not None:
                # Legacy snapshots directly contain {"table": [...]}.
                # A pair deliberately uses a distinct structure so an older
                # controller fails validation instead of discarding Lighting_V2.
                if isinstance(original, dict) and "LightingScheme" in original:
                    cam.original = original["LightingScheme"]
                    cam.original_v2 = original["Lighting_V2"]
                    validate_lighting_v2(cam.original_v2)
                else:
                    cam.original = original
                to_wire_profiles(cam.original)
                cam.light_on = True  # must restore before accepting new actions
                cam.restore_pending = True  # recovered snapshot means interruption
                cam.first_on_at = self.clock()
        LOG.info("Loaded persisted state from %s", self.state_path)

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "cameras": {
                k: {
                    "auto_enabled": c.auto_enabled,
                    "pending_restore": (
                        {"LightingScheme": c.original, "Lighting_V2": c.original_v2}
                        if c.original_v2 is not None else c.original
                    ),
                    **({"brightness": c.brightness}
                       if c.illumination_mode == "manual" else {}),
                }
                for k, c in self.cameras.items()
            }
        }
        temp = self.state_path.with_suffix(".tmp")
        with temp.open("w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, self.state_path)

    def _publish(self, topic: str, value: str, *, retain=True) -> None:
        self.mqtt.publish(topic, value, qos=1, retain=retain)

    def _publish_camera(self, cam: Camera) -> None:
        self._publish(f"{self.prefix}/{cam.key}/light/state", "ON" if cam.light_on else "OFF")
        self._publish(f"{self.prefix}/{cam.key}/auto/state", "ON" if cam.auto_enabled else "OFF")
        if cam.illumination_mode == "manual":
            self._publish(f"{self.prefix}/{cam.key}/brightness/state", str(cam.brightness))
        # Diagnostic reports a failed/interrupted operation that still needs
        # restoration. Normal timed illumination is NOT a fault.
        self._publish(
            f"{self.prefix}/{cam.key}/restore_pending/state",
            "ON" if cam.restore_pending else "OFF",
        )

    def _discovery(self) -> None:
        if not self.cfg["settings"].get("home_assistant_discovery", True):
            return
        for cam in self.cameras.values():
            device = {
                "identifiers": [f"imou-frigate-spotlight-{cam.key}"],
                "name": f"Imou {cam.key.capitalize()}",
                "manufacturer": "Imou",
                "model": "IPC-F42FE (local DVRIP bridge)",
            }
            for kind, name, icon in (
                ("light", "Spotlight (timed)", "mdi:spotlight-beam"),
                ("auto", "Automatic spotlight", "mdi:motion-sensor"),
            ):
                entity = {
                    "name": name,
                    "unique_id": f"imou_spotlight_{cam.key}_{kind}",
                    "command_topic": f"{self.prefix}/{cam.key}/{kind}/set",
                    "state_topic": f"{self.prefix}/{cam.key}/{kind}/state",
                    "availability_topic": f"{self.prefix}/availability",
                    "payload_on": "ON", "payload_off": "OFF",
                    "icon": icon, "device": device,
                }
                self._publish(
                    f"homeassistant/switch/imou_spotlight_{cam.key}_{kind}/config",
                    json.dumps(entity),
                )
            # Brightness is an independent MQTT Number, not a light switch:
            # adjusting it while idle must never activate the spotlight.
            number_topic = f"homeassistant/number/imou_spotlight_{cam.key}_brightness/config"
            if cam.illumination_mode == "manual":
                number = {
                    "name": "Spotlight brightness",
                    "unique_id": f"imou_spotlight_{cam.key}_brightness",
                    "command_topic": f"{self.prefix}/{cam.key}/brightness/set",
                    "state_topic": f"{self.prefix}/{cam.key}/brightness/state",
                    "availability_topic": f"{self.prefix}/availability",
                    "min": 1, "max": 100, "step": 1, "mode": "slider",
                    "unit_of_measurement": "%",
                    "icon": "mdi:brightness-6", "device": device,
                }
                self._publish(number_topic, json.dumps(number))
            else:
                # Clear previous retained discovery if the user disables manual mode.
                self._publish(number_topic, "")
            # Expose failed/interrupted restoration; normal ON does not alarm.
            diagnostic = {
                "name": "Restoration pending",
                "unique_id": f"imou_spotlight_{cam.key}_restore_pending",
                "state_topic": f"{self.prefix}/{cam.key}/restore_pending/state",
                "availability_topic": f"{self.prefix}/availability",
                "payload_on": "ON", "payload_off": "OFF",
                "device_class": "problem",
                "entity_category": "diagnostic",
                "device": device,
            }
            self._publish(
                f"homeassistant/binary_sensor/imou_spotlight_{cam.key}_restore_pending/config",
                json.dumps(diagnostic),
            )

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code != 0:
            LOG.error("MQTT connect failed: %s", reason_code)
            return
        LOG.info("Connected to MQTT")
        self.mqtt.subscribe(self.frigate_topic, qos=1)
        self.mqtt.subscribe(f"{self.prefix}/+/+/set", qos=1)
        self.mqtt.subscribe("homeassistant/status", qos=1)
        self._publish(f"{self.prefix}/availability", "online")
        self._discovery()
        for cam in self.cameras.values():
            self._publish_camera(cam)

    def _on_disconnect(self, client, userdata, disconnect_flags, reason_code, properties) -> None:
        LOG.warning("MQTT disconnected: %s", reason_code)

    def _on_message(self, client, userdata, message) -> None:
        # Never execute network DVRIP calls in the MQTT callback thread.
        try:
            value = message.payload.decode("utf-8")
            if message.topic == "homeassistant/status":
                if value == "online":
                    self.events.put(("discovery", "", False))
                return
            if message.topic == self.frigate_topic:
                if not message.retain:  # no stale activations from retained events
                    self.events.put(("frigate", value, False))
                return
            if message.retain:
                return  # never replay stale manual ON commands
            self.events.put((message.topic, value, False))
        except UnicodeDecodeError:
            LOG.warning("Ignoring invalid MQTT UTF-8 payload")

    def handle_event(self, payload: str, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        try:
            ev = json.loads(payload)
            state = ev.get("after")
            if not isinstance(state, dict):
                return
            key = self.frigate_to_key.get(state.get("camera"))
            if key is None or state.get("label") != "person":
                return
            cam = self.cameras[key]
            event_id = state.get("id")
            if not isinstance(event_id, str) or not event_id:
                return
            ended = ev.get("type") == "end" or state.get("end_time") is not None
            old_eligible = any(
                eid not in cam.suppressed_ids for eid in cam.active_ids
            )
            if ended:
                cam.active_ids.pop(event_id, None)
                cam.suppressed_ids.discard(event_id)
            else:
                reported_zones = state.get("current_zones") or []
                # Frigate publishes a fresh current_zones list on tracking
                # updates, including zone entry/exit. Never cache polygons or
                # assume an unexpected value means a nonempty zone.
                if not isinstance(reported_zones, list) or not all(
                    isinstance(zone, str) and bool(zone) for zone in reported_zones
                ):
                    LOG.warning("Ignoring invalid current_zones for %s", key)
                    return
                zones = set(reported_zones)
                relevant = (not cam.zones or (
                    cam.zones == {"*"} and bool(zones)
                ) or bool(cam.zones & zones))
                if cam.auto_enabled and not state.get("false_positive", False) and relevant:
                    cam.active_ids[event_id] = now
                else:
                    cam.active_ids.pop(event_id, None)
            new_eligible = any(
                eid not in cam.suppressed_ids for eid in cam.active_ids
            )
            if old_eligible and not new_eligible:
                cam.auto_hold_until = now + self.off_delay
            elif new_eligible:
                cam.auto_hold_until = 0
        except (ValueError, TypeError) as exc:
            LOG.warning("Ignoring malformed Frigate event: %s", exc)

    def handle_command(self, topic: str, payload: str, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        pieces = topic.split("/")
        if len(pieces) != len(self.prefix.split("/")) + 3:
            return
        base = self.prefix.split("/")
        if pieces[:len(base)] != base or pieces[-1] != "set":
            return
        key, kind = pieces[-3], pieces[-2]
        if key not in self.cameras:
            return
        cam = self.cameras[key]
        if kind == "brightness":
            if cam.illumination_mode != "manual":
                return
            try:
                # MQTT Number may emit an integral decimal such as "50.0".
                value = float(payload)
                if not value.is_integer() or not 1 <= value <= 100:
                    raise ValueError("out of range")
                brightness = validate_brightness(int(value))
            except (ValueError, OverflowError):
                LOG.warning("%s ignoring invalid brightness %r", key, payload)
                return
            previous = cam.brightness
            cam.brightness = brightness
            try:
                self._save_state()
            except Exception:
                cam.brightness = previous
                LOG.exception("%s could not persist brightness", key)
                self._publish_camera(cam)
                return
            self._publish_camera(cam)
            LOG.info("%s requested brightness %s%%", key, brightness)
            return
        if kind not in {"auto", "light"} or payload not in {"ON", "OFF"}:
            return
        if kind == "auto":
            cam.auto_enabled = payload == "ON"
            if not cam.auto_enabled:
                cam.active_ids.clear()
                cam.suppressed_ids.clear()
                cam.auto_hold_until = 0
            self._save_state()
            self._publish_camera(cam)
            LOG.info("%s automatic control %s", key, payload)
        elif payload == "ON":
            cam.manual_until = now + self.manual_seconds
            LOG.info("%s manual ON for %ss", key, self.manual_seconds)
        else:
            cam.manual_until = 0
            cam.auto_hold_until = 0
            # OFF overrides tracked objects already in progress, but a newly
            # tracked person can still trigger automatic mode.
            cam.suppressed_ids.update(cam.active_ids)
            LOG.info("%s manual OFF", key)

    def _turn_on(self, cam: Camera, now: float) -> None:
        driver = self.drivers[cam.key]
        original = driver.read_original()
        scheme = white_profiles(original)
        original_v2 = None
        override = None
        if cam.illumination_mode != "default":
            original_v2 = driver.read_lighting_v2()
            override = illumination_profiles(original_v2, cam.illumination_mode, cam.brightness)
        # Persist all restoration data BEFORE either temporary write.
        cam.original = original
        cam.original_v2 = original_v2
        try:
            self._save_state()
        except Exception:
            # No camera write has occurred; never activate without a durable snapshot.
            cam.original = None
            cam.original_v2 = None
            raise
        cam.restore_pending = False
        self._publish_camera(cam)
        if override is not None:
            driver.apply_pair(scheme, override)
        else:
            driver.apply(scheme)
        cam.light_on = True
        cam.applied_brightness = cam.brightness if cam.illumination_mode == "manual" else None
        cam.first_on_at = now
        LOG.info("%s spotlight ON (illumination=%s%s)", cam.key, cam.illumination_mode,
                 f", brightness={cam.brightness}%" if cam.illumination_mode == "manual" else "")
        self._publish_camera(cam)

    def _refresh_brightness(self, cam: Camera) -> None:
        # Never replace the original snapshots or extend an activation timer.
        if cam.original is None or cam.original_v2 is None:
            raise RuntimeError("Cannot adjust brightness without both original snapshots")
        override = illumination_profiles(cam.original_v2, "manual", cam.brightness)
        self.drivers[cam.key].apply_pair(white_profiles(cam.original), override)
        cam.applied_brightness = cam.brightness
        LOG.info("%s applied brightness %s%%", cam.key, cam.brightness)

    def _turn_off(self, cam: Camera) -> None:
        if cam.original is None:
            LOG.error("%s has no saved original configuration; cannot safely restore", cam.key)
            return
        driver = self.drivers[cam.key]
        scheme = to_wire_profiles(cam.original)
        if cam.original_v2 is not None:
            driver.apply_pair(scheme, cam.original_v2, restoring=True)
        else:
            driver.apply(scheme)
        # Do not discard either snapshot if a write or the state commit fails.
        original, original_v2 = cam.original, cam.original_v2
        cam.original = None
        cam.original_v2 = None
        try:
            self._save_state()
        except Exception:
            cam.original, cam.original_v2 = original, original_v2
            raise
        cam.light_on = False
        cam.applied_brightness = None
        cam.restore_pending = False
        LOG.info("%s spotlight restored", cam.key)
        self._publish_camera(cam)

    def restore_pending(self) -> None:
        """Restore snapshots left by an interrupted controller run."""
        for cam in self.cameras.values():
            if cam.original is None:
                continue
            LOG.warning("Recovering pending spotlight state: %s", cam.key)
            try:
                self._turn_off(cam)
            except Exception:
                LOG.exception("Unable to restore %s; will retry", cam.key)
                cam.retry_after = self.clock() + self.retry_seconds

    def tick(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        for cam in self.cameras.values():
            # No object update is guaranteed for a stationary person; stale
            # event cutoff and max_on are both defensive safety limits.
            for event_id, updated_at in list(cam.active_ids.items()):
                if now - updated_at >= self.stale_after:
                    cam.active_ids.pop(event_id, None)
                    # A stale ID must not re-arm on a delayed update.
                    # Wait for its end event; a new track gets a new ID.
                    cam.suppressed_ids.add(event_id)
                    if not cam.active_ids:
                        cam.auto_hold_until = now + self.off_delay

            auto_present = cam.auto_enabled and any(
                event_id not in cam.suppressed_ids for event_id in cam.active_ids
            )
            wants_on = bool(now < cam.manual_until or auto_present or (
                cam.auto_enabled and now < cam.auto_hold_until
            ))

            if cam.light_on and cam.first_on_at and now - cam.first_on_at >= self.max_on:
                cam.manual_until = 0
                cam.auto_hold_until = 0
                cam.suppressed_ids.update(cam.active_ids)
                wants_on = False
                LOG.warning("%s max-on timeout reached; forcing restore", cam.key)

            if now < cam.retry_after:
                continue
            try:
                if cam.original is not None and (cam.restore_pending or not cam.light_on):
                    # An interrupted activation or partial restoration must be
                    # resolved before any new activation, even if a person remains.
                    self._turn_off(cam)
                elif cam.light_on and not wants_on:
                    self._turn_off(cam)
                elif not cam.light_on and wants_on:
                    self._turn_on(cam, now)
                elif cam.light_on and cam.illumination_mode == "manual" and (
                    cam.applied_brightness != cam.brightness
                ):
                    self._refresh_brightness(cam)
            except Exception as exc:
                cam.last_command_error = str(exc)
                if cam.original is not None:
                    cam.restore_pending = True
                LOG.exception("DVRIP operation failed for %s", cam.key)
                cam.retry_after = now + self.retry_seconds
                self._publish_camera(cam)

    def run(self) -> None:
        def stop(signum, frame):
            LOG.info("Received signal %s", signum)
            self.stop_requested = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        self.restore_pending()
        host = self.mqtt_cfg["host"]
        if not host or host == "MQTT_BROKER_IP":
            raise ValueError("Set the real MQTT broker address in config.json")
        self.mqtt.connect_async(host, int(self.mqtt_cfg.get("port", 1883)), keepalive=60)
        self.mqtt.loop_start()
        LOG.info("Started; automatic mode initially follows configured/persisted settings")
        try:
            while not self.stop_requested:
                try:
                    action, value, _ = self.events.get(timeout=self.tick_seconds)
                    if action == "frigate":
                        self.handle_event(value)
                    elif action == "discovery":
                        self._discovery()
                        for cam in self.cameras.values():
                            self._publish_camera(cam)
                    else:
                        self.handle_command(action, value)
                except queue.Empty:
                    pass
                self.tick()
        finally:
            for cam in self.cameras.values():
                # Also handle a partially failed ON request: the snapshot may
                # exist even though light_on was never set to True.
                if cam.original is not None:
                    try:
                        self._turn_off(cam)
                    except Exception:
                        LOG.exception("Shutdown: cannot restore %s; state remains on disk", cam.key)
            self._publish(f"{self.prefix}/availability", "offline")
            self.mqtt.disconnect()
            self.mqtt.loop_stop()


def main():
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    with open(os.environ.get("CONFIG_PATH", "/app/config.json"), encoding="utf-8") as f:
        config = json.load(f)
    Controller(config).run()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError) as exc:
        LOG.critical("Configuration error: %s", exc)
        sys.exit(2)
