"""Offline unit tests; do not contact a camera or MQTT broker."""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Substitute only missing modules for offline tests; production uses real dependencies.
paho = types.ModuleType("paho")
paho_mqtt = types.ModuleType("paho.mqtt")
paho_client = types.ModuleType("paho.mqtt.client")
paho_client.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
paho_client.Client = object
paho.mqtt = paho_mqtt
paho_mqtt.client = paho_client
sys.modules["paho"] = paho
sys.modules["paho.mqtt"] = paho_mqtt
sys.modules["paho.mqtt.client"] = paho_client
imou = types.ModuleType("imou_dvrip")
imou.DvripClient = object
sys.modules["imou_dvrip"] = imou
spec = importlib.util.spec_from_file_location("spotlight_controller", ROOT / "controller.py")
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

SCHEME = {"table": [{"LightingMode": "InfraredMode"}] * 3}

class FakeDriver:
    instances = {}
    def __init__(self, ip, username, password, timeout=5):
        self.ip = ip
        self.applied = []
        FakeDriver.instances[ip] = self
    def read_original(self):
        return json.loads(json.dumps(SCHEME))
    def apply(self, wire):
        self.applied.append(wire)

class FakeMQTT:
    def __init__(self):
        self.published = []
    def username_pw_set(self, *args):
        pass
    def will_set(self, *args, **kwargs):
        pass
    def publish(self, topic, payload, **kwargs):
        self.published.append((topic, payload))

class SpotlightTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.now = 100.0
        self.cfg = {
            "mqtt": {"host":"127.0.0.1"},
            "settings": {"manual_seconds":10, "off_delay_seconds":3,
                         "max_on_seconds":20, "stale_event_seconds":15,
                         "retry_seconds":1, "state_file":str(pathlib.Path(self.dir.name)/"state.json")},
            "cameras": [{"id":"gate","ip":"192.168.65.95",
                         "frigate_camera":"gate_entrance", "zones":["porch"],
                         "auto_enabled":False}],
        }
        FakeDriver.instances.clear()
        self.mqtt = FakeMQTT()
        with patch.dict(os.environ, {"CAMERA_PASSWORD":"test"}):
            self.ctl = module.Controller(self.cfg, driver_factory=FakeDriver,
                                         mqtt_client=self.mqtt, clock=lambda:self.now)
        self.driver = FakeDriver.instances["192.168.65.95"]
        self.cam = self.ctl.cameras["gate"]
    def event(self, event_type, event_id, zone="porch"):
        return json.dumps({"type":event_type,"after": {
            "id":event_id,"camera":"gate_entrance","label":"person",
            "false_positive":False,"current_zones":[zone],
            "end_time":(1.0 if event_type=="end" else None)}})
    def tick(self):
        self.ctl.tick(self.now)
    def test_wire_payload(self):
        self.assertEqual(module.white_profiles(SCHEME)[0][0]["LightingMode"], "WhiteMode")
        self.assertEqual(SCHEME["table"][0]["LightingMode"], "InfraredMode")
    def test_manual_on_times_out_and_restores(self):
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON", self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.assertFalse(self.cam.restore_pending)
        self.assertEqual(self.driver.applied[-1][0][0]["LightingMode"], "WhiteMode")
        self.now += 11
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.assertEqual(self.driver.applied[-1][0][0]["LightingMode"], "InfraredMode")
    def test_auto_zone_person_and_end_delay(self):
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON",self.now)
        self.ctl.handle_event(self.event("new","p1", "street"),self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.ctl.handle_event(self.event("new","p1", "porch"),self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.ctl.handle_event(self.event("end","p1"),self.now)
        self.now += 2
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.now += 2
        self.tick()
        self.assertFalse(self.cam.light_on)
    def test_any_zone_follows_new_and_renamed_frigate_zones(self):
        """The wildcard uses live current_zones, never a cached zone list."""
        self.cam.zones = {"*"}
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON", self.now)
        self.ctl.handle_event(self.event("new", "p1", "old_zone"), self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.ctl.handle_event(self.event("update", "p1", "renamed_zone"), self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.ctl.handle_event(self.event("end", "p1"), self.now)
        self.now += 4
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.ctl.handle_event(self.event("new", "p2", "newly_added_zone"), self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)

    def test_any_zone_requires_a_current_zone_and_respects_exit_delay(self):
        self.cam.zones = {"*"}
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON", self.now)
        self.ctl.handle_event(self.event("new", "p1", ""), self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.ctl.handle_event(self.event("update", "p1", "walkway"), self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
        exit_event = json.loads(self.event("update", "p1", "walkway"))
        exit_event["after"]["current_zones"] = []
        self.ctl.handle_event(json.dumps(exit_event), self.now)
        self.now += 2
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.now += 2
        self.tick()
        self.assertFalse(self.cam.light_on)

    def test_any_zone_ignores_invalid_frigate_zone_payload(self):
        self.cam.zones = {"*"}
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON", self.now)
        payload = json.loads(self.event("new", "p1"))
        payload["after"]["current_zones"] = "not-a-list"
        with self.assertLogs("imou-spotlight", level="WARNING"):
            self.ctl.handle_event(json.dumps(payload), self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)

    def test_wildcard_zone_config_must_be_unambiguous(self):
        self.cfg["cameras"][0]["zones"] = ["*", "porch"]
        with patch.dict(os.environ, {"CAMERA_PASSWORD": "test"}):
            with self.assertRaisesRegex(ValueError, "wildcard zone"):
                module.Controller(self.cfg, driver_factory=FakeDriver,
                                  mqtt_client=FakeMQTT(), clock=lambda: self.now)

    def test_manual_off_overrides_current_track(self):
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON",self.now)
        self.ctl.handle_event(self.event("new","p1"),self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.ctl.handle_command("imou_spotlight/gate/light/set", "OFF",self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.ctl.handle_event(self.event("update","p1"),self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.ctl.handle_event(self.event("new","p2"),self.now)
        self.tick()
        self.assertTrue(self.cam.light_on)
    def test_manual_off_stays_off_when_suppressed_person_exits(self):
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON",self.now)
        self.ctl.handle_event(self.event("new","p1"),self.now)
        self.tick()
        self.ctl.handle_command("imou_spotlight/gate/light/set", "OFF",self.now)
        self.tick()
        self.ctl.handle_event(self.event("end","p1"),self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.assertEqual(self.cam.auto_hold_until, 0)

    def test_max_on_suppresses_existing_person(self):
        self.ctl.handle_command("imou_spotlight/gate/auto/set", "ON",self.now)
        self.ctl.handle_event(self.event("new","p1"),self.now)
        self.tick()
        self.now += 21
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.ctl.handle_event(self.event("update","p1"),self.now)
        self.tick()
        self.assertFalse(self.cam.light_on)
    def test_restart_recovers_saved_lighting(self):
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON",self.now)
        self.tick()
        with patch.dict(os.environ, {"CAMERA_PASSWORD":"test"}):
            restored = module.Controller(self.cfg, driver_factory=FakeDriver,
                                         mqtt_client=FakeMQTT(),clock=lambda:self.now)
        self.assertIsNotNone(restored.cameras["gate"].original)
        restored.restore_pending()
        self.assertIsNone(restored.cameras["gate"].original)
        self.assertFalse(restored.cameras["gate"].restore_pending)
        self.assertEqual(FakeDriver.instances["192.168.65.95"].applied[-1][0][0]["LightingMode"], "InfraredMode")
    def test_failed_light_command_does_not_destroy_original(self):
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON",self.now)
        original_apply = self.driver.apply
        def fail_first(wire):
            self.driver.apply = original_apply
            raise OSError("simulated failure after write")
        self.driver.apply = fail_first
        self.tick()
        self.assertIsNotNone(self.cam.original)
        self.now += 2
        self.tick()  # restore pending original, rather than overwriting it
        self.assertIsNone(self.cam.original)
        self.assertEqual(self.driver.applied[-1][0][0]["LightingMode"], "InfraredMode")

    def test_restore_failure_preserves_snapshot_and_retries(self):
        """An unreachable camera cannot erase the only recovery data."""
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON", self.now)
        self.tick()
        original_apply = self.driver.apply
        def fail_restore(wire):
            if wire[0][0]["LightingMode"] == "InfraredMode":
                raise ConnectionError("camera temporarily unreachable")
            return original_apply(wire)
        self.driver.apply = fail_restore
        self.now += 11
        with self.assertLogs("imou-spotlight", level="ERROR"):
            self.tick()
        self.assertTrue(self.cam.light_on)
        self.assertIsNotNone(self.cam.original)
        self.assertTrue(self.cam.restore_pending)
        saved = json.loads(pathlib.Path(self.cfg["settings"]["state_file"]).read_text())
        self.assertIsNotNone(saved["cameras"]["gate"]["pending_restore"])
        self.assertIn(("imou_spotlight/gate/restore_pending/state", "ON"), self.mqtt.published)
        self.driver.apply = original_apply
        self.now += 2
        self.tick()
        self.assertFalse(self.cam.light_on)
        saved = json.loads(pathlib.Path(self.cfg["settings"]["state_file"]).read_text())
        self.assertIsNone(saved["cameras"]["gate"]["pending_restore"])
        self.assertEqual(self.mqtt.published[-1], ("imou_spotlight/gate/restore_pending/state", "OFF"))

    def test_broker_disconnect_does_not_prevent_timeout_restore(self):
        """MQTT drives commands; the local tick handles timeouts autonomously."""
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON", self.now)
        self.tick()
        self.ctl._on_disconnect(None, None, None, "simulated offline", None)
        self.now += 11
        self.tick()
        self.assertFalse(self.cam.light_on)
        self.assertIsNone(self.cam.original)
        self.assertEqual(self.driver.applied[-1][0][0]["LightingMode"], "InfraredMode")

    def test_failed_activation_reports_pending_restore(self):
        """A potentially partial ON write must remain visible for recovery."""
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON", self.now)
        original_apply = self.driver.apply
        def fail_after_write(wire):
            original_apply(wire)
            raise TimeoutError("reply lost after camera applied the write")
        self.driver.apply = fail_after_write
        with self.assertLogs("imou-spotlight", level="ERROR"):
            self.tick()
        self.assertFalse(self.cam.light_on)  # physical state is unknown
        self.assertIsNotNone(self.cam.original)
        self.assertTrue(self.cam.restore_pending)
        self.assertIn(("imou_spotlight/gate/restore_pending/state", "ON"), self.mqtt.published)
        # A fresh process reads the durable snapshot and restores before new commands.
        self.driver.apply = original_apply
        with patch.dict(os.environ, {"CAMERA_PASSWORD": "test"}):
            restarted = module.Controller(self.cfg, driver_factory=FakeDriver,
                                          mqtt_client=FakeMQTT(), clock=lambda: self.now)
        restarted.restore_pending()
        self.assertIsNone(restarted.cameras["gate"].original)
        self.assertEqual(FakeDriver.instances["192.168.65.95"].applied[-1][0][0]["LightingMode"], "InfraredMode")

    def test_camera_offline_during_activation_retries_after_reconnect(self):
        """Connection failure during ON does not corrupt state or block retries."""
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON", self.now)
        original_read = self.driver.read_original
        count = [0]
        def offline_read():
            count[0] += 1
            raise ConnectionError("camera offline")
        self.driver.read_original = offline_read
        with self.assertLogs("imou-spotlight", level="ERROR"):
            self.tick()
        self.assertEqual(count[0], 1)
        self.assertIsNone(self.cam.original)
        self.assertFalse(self.cam.light_on)
        self.now += 0.5
        self.tick()
        self.assertEqual(count[0], 1)  # backoff enforced
        self.driver.read_original = original_read
        self.now += 1
        self.tick()
        self.assertTrue(self.cam.light_on)
        self.assertIsNotNone(self.cam.original)

    def test_restart_camera_offline_preserves_snapshot_until_recovered(self):
        """Failed startup recovery retains persisted data for later retry."""
        self.ctl.handle_command("imou_spotlight/gate/light/set", "ON", self.now)
        self.tick()
        with patch.dict(os.environ, {"CAMERA_PASSWORD": "test"}):
            restarted = module.Controller(self.cfg, driver_factory=FakeDriver,
                                          mqtt_client=FakeMQTT(), clock=lambda: self.now)
        driver = FakeDriver.instances["192.168.65.95"]
        apply = driver.apply
        def offline_apply(wire):
            raise ConnectionError("camera offline during restart")
        driver.apply = offline_apply
        with self.assertLogs("imou-spotlight", level="ERROR"):
            restarted.restore_pending()
        self.assertIsNotNone(restarted.cameras["gate"].original)
        snapshot = json.loads(pathlib.Path(self.cfg["settings"]["state_file"]).read_text())
        self.assertIsNotNone(snapshot["cameras"]["gate"]["pending_restore"])
        driver.apply = apply
        self.now += 2
        restarted.tick(self.now)
        self.assertIsNone(restarted.cameras["gate"].original)
        snapshot = json.loads(pathlib.Path(self.cfg["settings"]["state_file"]).read_text())
        self.assertIsNone(snapshot["cameras"]["gate"]["pending_restore"])
        self.assertEqual(driver.applied[-1][0][0]["LightingMode"], "InfraredMode")

    def test_discovery_includes_restoration_diagnostic(self):
        self.ctl._discovery()
        configs = {topic: json.loads(value) for topic, value in self.mqtt.published}
        key = "homeassistant/binary_sensor/imou_spotlight_gate_restore_pending/config"
        self.assertEqual(configs[key]["device_class"], "problem")
        self.assertEqual(configs[key]["state_topic"], "imou_spotlight/gate/restore_pending/state")

if __name__ == "__main__":
    unittest.main()
