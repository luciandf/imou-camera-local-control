# Optional per-camera illumination override

**Hardware scope:** Imou IPC-F42FE, firmware `2.800.0000000.16.R` (2023-11-17).
On 14 December 2026 the operator reported two cameras lighting correctly with
the original WhiteMode-only path and one camera switching imaging mode without
white illumination. A direct, physically observed manual-intensity test then
succeeded on the latter, including the temporary-only version and restoration.
The new bridge integration still needs a live activation and restart test.

## Configuration

In the camera's entry in private `config.json`, optionally add:

```json
"illumination": {
  "mode": "manual",
  "brightness": 50
}
```

- `default` (also when the whole block is absent): original single-table behavior.
- `manual`: temporarily set each WhiteLight profile to Manual and set
  `NearLight[0].Light` to an integer 1–100. The original maximum-brightness cap,
  angle, infrared/AI-mix fields and all other settings are preserved.
- `auto`: explicitly set WhiteLight Mode to Auto during activation; preserve
  intensity fields. This is an optional unverified physical behavior, not a
  guarantee of illumination in bright conditions.

Only cameras configured in manual mode expose a Home Assistant MQTT Number
named **Spotlight brightness**. Its 1–100 slider updates the requested intensity,
including during an active spotlight. Moving it while off does not turn the
light on. A live update does not extend the activation or maximum-on timer.
Zero is not a brightness setting; use the existing light switch to turn off.
The slider is a requested setting, not photometric feedback. The most recent
manual brightness is stored in /data/state.json and takes precedence over the
configuration default on restart. The exact HA entity ID depends on the registry.

## Protocol and recovery

The manual/auto path reads both `LightingScheme` and `Lighting_V2`.
The latter uses [channel][profile][light] nesting. The bridge validates the
shape before any write, preserves both original tables on disk, then issues
`configManager.setTemporaryConfig` for Lighting_V2 followed by LightingScheme
in one authenticated session. It restores LightingScheme first and Lighting_V2
second. Both restoration writes are attempted and BOTH snapshots retained if
either fails. Pending restoration takes precedence over a new activation.
The integration uses only temporary writes, never persistent setConfig.

Legacy single-table state files are accepted. New dual-table pending snapshots
have a distinct structure:
```json
{
  "pending_restore": {
    "LightingScheme": {"table": [{"LightingMode": "InfraredMode"}]},
    "Lighting_V2": [[[{"LightType": "WhiteLight", "Mode": "Auto"}]]]
  }
}
```
This abbreviated illustration is not a real restoration payload. Never downgrade
to an older controller while a dual-table restoration is pending; first verify
the white LEDs are off, the restoration diagnostic is OFF, and every
pending_restore is null. Do not delete the data directory.

The direct test held its session open; the integrated driver sends both writes
in one session and then closes it, like the existing single-table path. Verify
physical illumination persists for the full timed activation on Gate. RPC
success and a stored getConfig readback do not prove physical LED state.

## Validation sequence

Disable the HA night automation and Gate automatic switch before the upgrade;
let any existing activation restore. Back up config and state, keep the same
data mount, set only Gate to manual brightness 50, deploy the tested image,
and test the timed switch. Adjust brightness while lit and while off; verify
timeout and restoration. Repeat graceful restart and forced kill recovery with
the two-table snapshot. Confirm the other cameras still operate as before,
then re-enable the night automation and verify real Frigate events.

Readback of getConfig can continue to show the stored values while a temporary
override is active. The diagnostic reports controller recovery status, not
physical LED telemetry.
