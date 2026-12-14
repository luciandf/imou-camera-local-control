# Recovery testing: normal restart, unexpected stop, MQTT outage, camera outage

**Status (2026-12-05):** A live graceful Docker restart (`docker restart -t 60 imou-spotlight`) during manual white-light illumination on the updated GHCR image **successfully restored the original infrared mode**, as reported by the operator. Manual spotlight control and synthetic Frigate MQTT person events were also tested successfully. A subsequent forced-termination (`SIGKILL`) test on Gate confirmed recovery from persisted state: the replacement process logged `Recovering pending spotlight state: gate`, then `gate spotlight restored`, and reconnected to MQTT; physical LED state during this second test was not independently supplied. At the time of those tests, actual camera/broker outages, genuine Frigate person detections, and prolonged power failures remained **unverified on physical cameras**. Offline unit tests cover the corresponding software state transitions.

**14 December follow-up:** the direct temporary manual illumination sequence on
IPC-F42FE has been physically verified by the operator. New dual-table recovery
is covered by offline tests; the live restart/SIGKILL tests above refer to the
older single-table implementation, and must be repeated for manual mode.

## Design and limits

1. The controller reads the camera's current `LightingScheme` (`configManager.getConfig`). For manual or auto illumination overrides it also reads Lighting_V2.
2. **Before** either temporary write, it stores the original table(s) as `cameras.<id>.pending_restore` in persistent `/data/state.json` using a write-to-temp, `fsync`, and atomic replace. A dual-table snapshot remains pending until BOTH restoration commands succeed. Legacy single-table snapshots still load. Do not downgrade while a pair is pending. See [illumination configuration](illumination.md).
3. While running, the controller restores after a manual duration, the last tracked person plus an off-delay, or the maximum activation time.
4. On `SIGTERM`, it attempts to restore every camera with a pending snapshot. Use a Docker/Compose shutdown grace period of **60 seconds** for multiple cameras.
5. After a sudden termination, the new process attempts saved restorations **before** accepting MQTT commands. If restoration fails, the snapshot stays on disk and the service retries every `retry_seconds` (default: 10 s).
6. MQTT connection is needed for commands and HA switches, but **timers and DVRIP recovery run locally** and do not require a live MQTT broker.

The Home Assistant diagnostic binary sensor **Restoration pending** (or the retained topic `imou_spotlight/<id>/restore_pending/state`) is `ON` after a **failed or interrupted** DVRIP operation leaves a saved snapshot requiring recovery. It stays `OFF` during normal timed illumination, even though a snapshot is saved. It is **not** hardware telemetry. During an MQTT outage, HA state may be unavailable or stale. A `setTemporaryConfig` success response does not prove that the LEDs physically changed state.

**No hard real-time fail-safe exists:** if power to the controller fails, the Docker host cannot start, the state volume is lost, or the camera is unreachable, the camera may remain in white-light mode. Restoration only becomes possible when the service and camera are reachable and credentials are valid. Do not promise guaranteed darkness after a power outage.

## Preparation (before every live test)

- Ensure Frigate recording and surveillance are functioning; a controller restart does not need to restart Frigate.
- Disable **Automatic spotlight** for the test camera in Home Assistant, so ongoing person detections do not relight it.
- Check that the **Spotlight (timed)** switch works and goes OFF at the usual 60-second timeout.
- Confirm `/data` is a persistent **writable** bind mount. The application stores `state.json` there, not in the container image. Check permissions and protect the file; it may contain original device settings but no camera passwords.
- Observe the camera visually in Frigate, ideally in darkness. Only a physical LED/video observation verifies actual restoration.
- Keep the camera reachable remotely. Do not block your own SSH, MQTT or Portainer management connections.

## Test A — normal graceful restart (live)

1. With automatic mode OFF, activate the camera's **Spotlight (timed)** switch.
2. While the light is still ON, use **Portainer → Containers → imou-spotlight → Restart**. Alternatively, `docker restart -t 60 imou-spotlight` on its Docker host.
3. Inspect the camera image and the logs: `docker logs --tail 100 imou-spotlight`.
4. Verify the spotlight returns to its original IR mode, the switch becomes OFF, and **Restoration pending** is OFF.
5. Expected normal-shutdown log contains `Received signal`, followed by `<camera> spotlight restored`. A restart might instead leave a pending snapshot to be recovered on startup; both are acceptable if restoration is verified.

**Observed result for Test A (2026-12-05):** Passed on one Imou IPC-F42FE with the updated GHCR controller: white LEDs illuminated before the Docker restart; original infrared lighting resumed afterward. MQTT recovery diagnostics and the exact signal-handler log sequence were not independently reviewed. This does **not** establish recovery after a forced kill or power outage.

## Test B — unexpected termination / crash (live, disruptive to this controller only)

1. Disable automatic mode and activate one camera's timed manual spotlight.
2. While it is ON, on the **spotlight Docker host** (not the Frigate container), run:

   ```bash
   docker kill --signal=KILL imou-spotlight
   # Depending on restart policy, it may restart automatically or remain stopped:
   docker inspect -f '{{.State.Running}} {{.RestartCount}}' imou-spotlight
   # Only if State.Running is false:
   docker start imou-spotlight
   docker logs --tail 100 imou-spotlight
   ```

3. The next process should report `Recovering pending spotlight state: <camera>` and `<camera> spotlight restored`.
4. Verify white LEDs turn OFF, infrared mode resumes, and **Restoration pending** goes OFF. Verify `pending_restore` is `null` in the persisted state.

**Observed result for Test B (2026-12-05):** Log-confirmed PASS on Gate after a forced termination. The controller had previously logged `gate spotlight ON` at 01:03:04; after restart it logged `Loaded persisted state from /data/state.json` at 01:03:43, `Recovering pending spotlight state: gate` at 01:03:43, `gate spotlight restored` at 01:03:44, and `Connected to MQTT` at 01:03:44. No `Received signal 15` appears during this second sequence, unlike the graceful restart at 00:59:02. These logs demonstrate recovery logic and successful DVRIP response, not an independently documented LED-state observation or proof of recovery after hardware power loss.

A forced kill must **never** be performed on Frigate or the shared MQTT broker for this test.

## Test C — camera unavailable during restoration (offline test first)

The unit tests `test_restore_failure_preserves_snapshot_and_retries` and `test_restart_camera_offline_preserves_snapshot_until_recovered` simulate an unreachable camera during OFF and startup recovery. They verify that `pending_restore` is not erased and that the controller retries after connectivity returns. `test_camera_offline_during_activation_retries_after_reconnect` verifies that an unreachable camera during ON is retried while its manual request remains valid.

A real Wi-Fi-disconnection test is optional and should be done only with reliable physical access or an independent recovery route. **Do not disconnect a remotely accessible camera just to test this.** If a camera goes offline naturally, look for `DVRIP operation failed` and `Restoration pending: ON`; when it returns, look for `spotlight restored`.

## Test D — MQTT outage (offline test first)

The unit test `test_broker_disconnect_does_not_prevent_timeout_restore` simulates broker disconnection after lighting is enabled, advances the local clock, and verifies restoration still happens. A real-broker outage is not necessary to validate the controller's local timers and would also disrupt Frigate/HA messaging. Do **not** stop the shared MQTT broker for this test.

## Diagnose and recover manually

```bash
# Current container health and restart history
docker inspect -f '{{.State.Status}} {{.RestartCount}}' imou-spotlight
# Last controller operations
docker logs --since 30m imou-spotlight 2>&1 | grep -Ei 'restore|recover|DVRIP|MQTT|error'
# Stored restore snapshot(s), WITHOUT deleting the state file
sudo python3 - <<'PY'
import json
p = '/opt/imou-frigate-spotlight/data/state.json'  # adapt host path
s = json.load(open(p))
for name, data in s.get('cameras', {}).items():
    print(name, 'pending_restoration=', data.get('pending_restore') is not None)
PY
```

If restoration remains pending: check camera power/network, DVRIP TCP/37777 access, credentials, and container logs. Restore connectivity and let the controller retry. If necessary use the previously verified manual `LightingScheme` recovery procedure from `docs/dvrip-protocol.md`, **with the actual saved original profiles**. Do not delete `state.json` while a restoration is pending.

If a camera's original scheme is lost, do **not** blindly assume `InfraredMode` is safe for every camera. Obtain the actual configured scheme or use its vendor controls after validating the result.

## What the tests do and do not establish

Run `python -m unittest discover -s tests -v`. This verifies the controller state machine, wire payload shape, snapshot durability, retry behavior, simulated restart and broker loss. The tests stub the DVRIP driver and MQTT client. They **do not** verify the physical camera's firmware behavior after power loss, actual Docker signal delivery, network partitions, NTP/time shifts, or end-to-end availability.
