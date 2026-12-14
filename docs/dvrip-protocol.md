# Imou IPC-F42FE: verified local DVRIP spotlight command

**Only verified camera model: Imou IPC-F42FE**, firmware **`2.800.0000000.16.R`** (build date **2023-11-17**). The live manual test physically activated white illumination and returned to the original infrared scheme; the controller was also tested on this model. **No other Imou model, variant, or firmware version has been tested with this controller.** A compatible DVRIP endpoint or successful RPC response alone is not evidence that spotlight control will work.

The camera exposes a local DVRIP RPC endpoint on TCP port **37777**. The tested implementation used a local Python module `imou_dvrip.py` with the interface `DvripClient(ip, username, password, timeout=5)`, `login()`, `rpc(method, params)` and `close()`. The repository now includes this user-supplied, locally tested `imou_dvrip.py` module and packages it in the Docker image, so no additional module or bind mount is needed. See [acknowledgments](../NOTICE.md) for protocol research credits.

## Read before writing

```python
result = client.rpc('configManager.getConfig', {'name': 'LightingScheme'})
original = result['params']['table']
# Typical response envelope:
# {'table': [{'LightingMode': 'InfraredMode'}, ...]}
```

The **write payload** differs from the read response envelope. The successful test sent a **two-dimensional array** — outer dimension channel, inner dimension profile:

```json
{
  "name": "LightingScheme",
  "table": [
    [
      {"LightingMode": "WhiteMode"},
      {"LightingMode": "WhiteMode"},
      {"LightingMode": "WhiteMode"}
    ]
  ]
}
```

Call `configManager.setTemporaryConfig` with the above parameters. Read the actual profile list and preserve any additional profile fields; do not assume three profiles on other devices. For restoration use the **saved original profiles**, converted to `[[original_profile_0, ...]]`, not a hardcoded mode.

Earlier tests using a nested dictionary (`{"table":{"table":[...]}}`) or a one-dimensional array received `result: true` but **did not activate the white LEDs**. Changing `Lighting_V2` alone also produced `result: true` without physical illumination. Therefore a successful RPC reply cannot replace physical verification.

## Additional discovery: forced white-light intensity

On 14 December 2026 the operator reported that WhiteMode alone worked on two
IPC-F42FE cameras but not on another of the same model/firmware. A comparison
showed differing PercentOfMaxBrightness values in Lighting and Lighting_V2,
but changing maximum-brightness limits alone did not resolve the problem.
A temporary write setting WhiteLight Mode to Manual and NearLight[0].Light to
50 in each Lighting_V2 profile, followed by the two-dimensional WhiteMode
LightingScheme write, physically illuminated the problematic camera. The
operator also confirmed restoration. Persistent setConfig was used in an
earlier successful experiment but is unnecessary for the verified temporary
sequence. The exact underlying auto-control trigger is not established.
getConfig may return stored values during an active temporary override.

See [illumination configuration](illumination.md) for per-camera modes,
brightness control, the two-table snapshot, and the remaining integration tests.

## Operational safety

- Use local trusted network access; do not expose the DVRIP port to the internet.
- Preserve the original config before modifying the light mode. To recover from a crash, the controller persists the snapshot in `/data/state.json`.
- The firmware's behavior after the temporary-command session closes, a camera restart, or a full power outage is not established by the manual test.
- Both RTSP capture/audio and speaker talkback are **out of scope** of the spotlight controller; hardware testing of audio is deferred.
- Never publish real camera/MQTT credentials, authentication tokens, or unredacted RTSP source URLs in public issues.
