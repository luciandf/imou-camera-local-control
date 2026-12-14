# Discovery and reproduction of local Imou spotlight control

**Reproducibility record — 5 December 2026.**

## Scope and evidence

This document records the experimental path that led to `imou_dvrip.py` and the `controller.py` MQTT-to-DVRIP spotlight bridge. It distinguishes direct camera observations from architectural choices and untested portability claims.

**Controller hardware compatibility status:** Tested **only with Imou IPC-F42FE**. The installed cameras are described as IPC-F42FE and at least one returned **`IPC-F42FE`** from `magicBox.getDeviceType`. The reported tested firmware is **`2.800.0000000.16.R`** (build **2023-11-17**). The first successful physical lighting override was observed on one camera; the subsequently deployed controller and its graceful/crash recovery were tested on Gate. **Other Imou models, IPC-F42FEP/F42FEN variants, Dahua-branded cameras, and other firmware builds have not been validated with this controller.** Similar protocols elsewhere are only a hypothesis for future compatibility tests.

Observed on the tested LAN: TCP **80, 554, 8086, 37777** open; TCP **5000** closed. RTSP was already used by Frigate/go2rtc; DVRIP on TCP **37777** provided the camera's configuration channel. A reachable port is not a promise of API compatibility or a working feature.

## Reconstruction of the investigation

1. **Local-network discovery.** Established each camera's LAN IP and surveyed ports using `nmap`. Recognized Dahua/Imou DVRIP on TCP/37777 as a candidate for local configuration. RTSP on 554 is useful for video but does not by itself provide the light override needed.
2. **Independent authentication.** Used a small Python binary DVRIP client derived from publicly documented Dahua protocol research (`mcw0/DahuaConsole`, `haicenhacks/DahuaHashCreator`). The client sends a challenge request, parses the returned realm/random, responds with the Dahua password-hash scheme, and sends session-authenticated JSON-RPC calls. An early authentication attempt failed (`0100 auth failed`); correction of the device credentials yielded a successful login.
3. **Identify the device and inspect capabilities.** `magicBox.getDeviceType` returned `IPC-F42FE`. `magicBox.getSoftwareVersion`, `magicBox.getProductDefinition`, and other read-only RPC methods established the exact firmware and available feature surfaces. This is *device-local authentication*, not Imou cloud login.
4. **Read lighting configuration.** `configManager.getConfig` with `name=LightingScheme` returned multiple profiles under `response['params']['table']['table']`. The original profile entries used `LightingMode: InfraredMode` on the tested unit.
5. **Account for misleading successful replies.** Early `configManager.setTemporaryConfig` attempts using a one-dimensional profile array or a nested `{'table': {'table': [...]}}` value returned `result: true` but did **not** illuminate the white LEDs. Adjusting `Lighting_V2` similarly returned success but produced no observed illumination. *RPC success is not a substitute for checking physical behavior.*
6. **Discover the working wire shape.** The effective `setTemporaryConfig` request supplied a **two-dimensional array** with the outer dimension representing channel(s) and the inner dimension the camera's lighting profiles: `{'name': 'LightingScheme', 'table': [[profile_0, profile_1, ...]]}`. With each copied profile's `LightingMode` set to `WhiteMode`, the white LEDs physically illuminated. Applying the unmodified saved profiles restored the previous infrared behavior. The exact complete profile dictionaries must be preserved; the abbreviated examples below are not valid replacements for a full real camera response.
7. **Build a separate automation service.** Instead of modifying Frigate, implemented `controller.py` to consume tracked `person` events from Frigate MQTT, accept manual/auto commands, and expose Home Assistant entities via MQTT discovery. A queue prevents blocking camera I/O in MQTT callbacks; tracking IDs, zone membership, off-delay, maximum-on duration, and manual override implement the desired semantics.
8. **Protect restoration.** Before requesting `WhiteMode`, the controller atomically saves the original lighting scheme in persistent `/data/state.json`. It restores on timeout/SIGTERM; after unexpected termination it restores pending state on startup. A failed operation retains the original snapshot and retries DVRIP access. The state directory must survive container replacement.
9. **Deploy and verify.** Packaged Python and the tested `imou_dvrip.py` inside a Docker image published to GHCR. Config, passwords, and persistent state remain outside the image. Home Assistant manual control and synthetic `frigate/events` person events worked. Gate recovery was log-confirmed after both graceful Docker restart (SIGTERM) and forced termination (SIGKILL); the latter produced `Recovering pending spotlight state: gate` then `gate spotlight restored`, followed by MQTT reconnection. Unit tests cover recovery and live-zone filtering offline. Actual camera network outages and genuine Frigate person detections have not been tested end-to-end.

## Repeat the discovery on another compatible camera

**Prerequisites:** a camera that the operator is authorized to administer, already accessible on an isolated/trusted LAN, its **local device password** (which is distinct from an Imou account password), a machine with Python 3 and nmap, and physical visibility of the LEDs. No factory reset is required or recommended for this procedure. Never forward port 37777 to the internet.

The repository is https://github.com/luciandf/imou-camera-local-control .

### 1. Read-only port and identity checks

```sh
export CAMERA_IP=192.0.2.10    # documentation-only placeholder; set your camera IP
nmap -Pn -sT -p 80,554,8086,37777,5000 "$CAMERA_IP"

# Enter device password without adding it to shell command history.
read -r -s -p 'Camera device password: ' IMOU_RTSP_PASSWORD; echo
export IMOU_RTSP_PASSWORD
python3 imou_dvrip.py "$CAMERA_IP" --user admin --rpc magicBox.getDeviceType
python3 imou_dvrip.py "$CAMERA_IP" --user admin --rpc magicBox.getSoftwareVersion
```

A successful `magicBox.getDeviceType` verifies DVRIP login and JSON-RPC access; it does **not** verify illumination support. The client's diagnostic output may expose a camera serial/realm; redact it before sharing.

### 2. Read the actual lighting scheme; do not write yet

```sh
python3 - <<'PY'
import json, os
from imou_dvrip import DvripClient
c = DvripClient(os.environ['CAMERA_IP'], 'admin', os.environ['IMOU_RTSP_PASSWORD'], timeout=5)
try:
    c.login()
    r = c.rpc('configManager.getConfig', {'name': 'LightingScheme'})
    if r.get('result') is not True:
        raise RuntimeError(f'LightingScheme unavailable: {r!r}')
    profiles = r['params']['table']['table']
    print('Profile count:', len(profiles))
    print('Lighting modes:', [p.get('LightingMode') for p in profiles])
finally:
    c.close()
PY
```

If the table does not exist, has an unexpected layout, or the camera lacks white LEDs, **stop**. Do not assume a generic Imou model can use the tested payload.

### 3. Optional, short, physically observed write-and-restore test

Run this only while you can observe the device. It saves the complete original response to a local recovery file **before** changing the camera. The script tries restoration even if an exception occurs. An abrupt process/host failure is not protected by `finally`; keep the recovery file until restoration is confirmed.

```sh
python3 - <<'PY'
import copy, json, os, pathlib, time
from imou_dvrip import DvripClient
ip = os.environ['CAMERA_IP']
snapshot = pathlib.Path('lighting-original.json')
c = DvripClient(ip, 'admin', os.environ['IMOU_RTSP_PASSWORD'], timeout=5)
original = None
try:
    c.login()
    r = c.rpc('configManager.getConfig', {'name': 'LightingScheme'})
    if r.get('result') is not True:
        raise RuntimeError(f'getConfig failed: {r!r}')
    profiles = r['params']['table']['table']
    if not isinstance(profiles, list) or not profiles or not all(
        isinstance(p, dict) and 'LightingMode' in p for p in profiles
    ):
        raise ValueError('Unexpected profiles; stop')
    original = [copy.deepcopy(profiles)]
    snapshot.write_text(json.dumps(original, indent=2))
    snapshot.chmod(0o600)
    white = copy.deepcopy(original)
    for p in white[0]:
        p['LightingMode'] = 'WhiteMode'
    reply = c.rpc('configManager.setTemporaryConfig',
                  {'name': 'LightingScheme', 'table': white})
    if reply.get('result') is not True:
        raise RuntimeError(f'WhiteMode request failed: {reply!r}')
    print('Observe white LEDs now; restoring original in 5 seconds')
    time.sleep(5)
finally:
    try:
        if original is not None:
            reply = c.rpc('configManager.setTemporaryConfig',
                          {'name': 'LightingScheme', 'table': original})
            if reply.get('result') is not True:
                raise RuntimeError(f'RESTORATION FAILED: {reply!r}')
            print('Restoration command accepted. Verify physical LEDs.')
    finally:
        c.close()
PY
```

On cameras where the hardware effect requires a persistent session, keep the same session open across ON/hold/OFF as shown. A success reply may be a false positive, so check the LEDs and Frigate image physically. Do not delete the recovery file until the original lighting behavior has returned.

### 4. Bridge integration and validation

Only after the direct protocol works: install/verify an MQTT broker, configure Frigate to publish `frigate/events`, map each exact Frigate camera ID in private `config.json`, and deploy the repository's Docker/Portainer stack. Mount persistent `/data` and private `config.json`. Home Assistant is optional. Test manual control first with `auto_enabled=false`; then test a **non-retained** synthetic MQTT event with `after.camera`, `after.id`, `after.label='person'`, and `after.current_zones`. Observe the off-delay and actual hardware restoration. Leave genuine person-detection testing for a time when the camera can be observed.

For dynamic zones: `zones: []` means anywhere in the frame, `zones: ["*"]` means *any currently active Frigate zone*, and explicit zone names select only those names. This logic follows Frigate MQTT updates; it does not fetch or duplicate the polygons.

### 5. Report model compatibility responsibly

Record: exact model returned by `magicBox.getDeviceType`, product code from the device label (without serial), firmware build, open ports, success/failure of authentication, the result and shape of `LightingScheme`, observed physical response to WhiteMode, physical restoration, and whether turning the session off/rebooting changes that behavior. Label `RPC accepted` separately from `physical change verified`. Do not post passwords, RTSP URLs containing passwords, Wi-Fi credentials, device serials, or original config dumps publicly.

## Follow-up discovery (14 December 2026)

Two cameras responded to real Frigate-triggered illumination, while another
switched imaging mode without lighting its white LEDs. All reported the same
IPC-F42FE model and firmware. Max-brightness changes alone did not fix the
problem; manual WhiteLight mode with NearLight intensity 50, applied before
WhiteMode, did. The operator confirmed the temporary-only sequence illuminated
the LEDs and restored the previous state. See [illumination](illumination.md)
and [protocol notes](dvrip-protocol.md) for the new configuration and remaining
bridge-level verification.

## Failure modes and limitations

- It is possible for `setTemporaryConfig` to return `result: true` with **no observed physical effect**; wrong payload layout and ineffective lighting tables were experienced directly.
- Persistent restore snapshots defend against process failure **after a successful snapshot write**, but not against missing state volume, an unreachable camera, lost power, or corrupted files. Recovery retries after connectivity returns.
- The current `imou_dvrip.py` implements the tested Dahua legacy login protocol and authenticated JSON-RPC; other devices may require different logins or protocols.
- The camera's normal local operation after successful prior commissioning is proven. Complete factory-reset/cloud-free onboarding is **not** established by this document.
- Licensing provenance: the repository is MIT-licensed; see `NOTICE.md` and verify any third-party source reuse before redistributing code copied verbatim from another project.

## Technical references

- Repository: https://github.com/luciandf/imou-camera-local-control
- Prior Dahua DVRIP research: https://github.com/mcw0/DahuaConsole
- Dahua legacy hash research: https://github.com/haicenhacks/DahuaHashCreator
- Frigate MQTT: https://docs.frigate.video/integrations/mqtt/
- Related `LightingScheme` behavior on another Dahua camera: https://github.com/rroller/dahua/issues/647