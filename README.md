# Imou camera local control — Frigate + Home Assistant spotlight bridge

An **external, cloud-free MQTT/DVRIP service** that controls white spotlights on Imou cameras using Frigate tracked-person events and optional Home Assistant switches. Docker/Portainer-friendly; no modifications to Frigate and no camera port forwarding.

> **Tested hardware — important:** As of 5 December 2026, this controller has been physically tested **only with the Imou IPC-F42FE** (reported firmware **`2.800.0000000.16.R`**, build **2023-11-17**). It is **not verified** on any other Imou model, related variants (such as IPC-F42FEP/F42FEN), or other firmware versions. The presence of DVRIP, RTSP, or a successful RPC reply does **not** establish working spotlight control on another device. See [protocol discovery and reproducibility](docs/discovery-and-reproduction.md) for the test scope.

> **Project status (December 2026):** The white-light DVRIP command was physically verified on an **Imou IPC-F42FE**, and a locally deployed controller has successfully handled **manual Home Assistant activation and synthetic Frigate MQTT person events**. Live tests on the updated GHCR image have verified restoration following a graceful Docker restart (`SIGTERM`) and restart recovery after forced termination (`SIGKILL`), with MQTT reconnection in both cases. On 14 December 2026 the operator reported successful actual Frigate-triggered illumination on two IPC-F42FE units; a third required a temporary manual-intensity override, verified directly. The new integrated two-table path, real camera/broker outages, and power-failure recovery remain to be tested end to end. Protocol compatibility with other camera models and firmware is unverified. This is a community integration, **not an official Frigate, Imou, or Home Assistant project**.

## Optional manual spotlight intensity

For cameras that switch to WhiteMode without illuminating their white LEDs,
set `"illumination": {"mode": "manual", "brightness": 50}` in that camera's
private configuration. A Home Assistant MQTT brightness slider then appears
for that camera. The default mode retains existing single-table behavior.
Both lighting tables are saved before any override and restored afterward.
See [illumination options and validation](docs/illumination.md). The direct
manual temporary override has been physically verified on IPC-F42FE; the new
integrated path needs live activation and recovery testing.

## Architecture

```text
Frigate -- MQTT frigate/events (person IDs, zones) --+
                                                    |
Home Assistant <-- MQTT discovery / switches --> spotlight bridge
                       (optional)                  |
                                                    +-- DVRIP TCP/37777 --> Imou camera(s)
```

The bridge works without HA if MQTT is available. It offers per-camera timed manual light switches, persistent auto-mode switches, Frigate person tracking with optional zone matching, an off-delay, a hard maximum activation duration (while running), and restart recovery using saved original camera configurations.

The working command uses `configManager.setTemporaryConfig` / `LightingScheme` with the **two-dimensional** `table` payload. See [protocol notes](docs/dvrip-protocol.md) for what was physically verified.

**How this was discovered:** [protocol discovery and reproducibility record](docs/discovery-and-reproduction.md) traces LAN probing, DVRIP authentication, read-only discovery, failed but successful-response experiments, the correct lighting payload, and the bridge/recovery design. **Future research:** [offline onboarding and external setup web UI](docs/research-offline-onboarding.md) is a separate, unverified side quest.

**Home Assistant examples:** [sunset/sunrise automatic-mode schedule](ha-night-mode.example.yaml) and [optional dashboard card](ha-dashboard.example.yaml). MQTT entities are created automatically by the bridge.

**Dynamic zones:** `"zones": ["*"]` requires a person to be inside **any current Frigate zone**. The bridge reads live zone memberships from MQTT; edited polygons and added/renamed/removed zones require no bridge restart in this mode. `"zones": []` (default) accepts anywhere in frame, while explicit names select individual zones. See [zone filtering](docs/zones.md).

## Quick start

1. Prepare a Docker host that reaches Frigate's MQTT broker and the camera's local TCP **37777**.
2. Copy `config.example.json` to **`config.json`** and update broker host, the actual Frigate camera IDs, camera IPs and zones. The sample addresses and names are **illustrations, not your actual system**. Keep `auto_enabled: false` initially.
3. The tested DVRIP client `imou_dvrip.py` is **included in the repository and image**; no separate helper mount is required. It exports `DvripClient(ip, user, password, timeout=5)` with `.login()`, `.rpc()` and `.close()`. See [the verified protocol](docs/dvrip-protocol.md) and [acknowledgments](NOTICE.md).
4. Configure camera and MQTT passwords in `.env` (for Docker Compose) or in **Portainer stack environment variables**. Never commit secrets, real `config.json`, or `data/state.json`.
5. Ensure `data/` is writable by container UID **10001** and is **persistently mounted** at `/data`.
6. Choose one deployment method:

   **Docker Compose:**
   ```bash
   cp config.example.json config.json
   cp .env.example .env
   mkdir -p data
   sudo chown 10001:10001 data
   chmod 700 data && chmod 600 .env
   # Edit config.json and .env first.
   docker compose up -d --build
   docker compose logs -f --tail=100 imou-spotlight
   ```

   **Portainer:** follow [Portainer deployment instructions](docs/portainer.md) and `portainer-git-stack.yml`. GitHub Actions publishes a multi-architecture container image to GHCR so a **remote Portainer Agent does not need to build it**. First-time GHCR package visibility must be checked before deploying.

## Home Assistant controls

With MQTT discovery enabled, each camera has **two switches** and **one diagnostic binary sensor**:

| Entity | Purpose |
|---|---|
| `Spotlight (timed)` | Manually activates white illumination for `manual_seconds` (default **60 s**). Switch OFF restores the previous camera lighting scheme. |
| `Automatic spotlight` | Enables/disables Frigate tracked-person activation for this camera. State persists in `/data/state.json`. |
| `Restoration pending` (diagnostic) | ON after an interrupted or failed DVRIP operation leaves a recovery snapshot unresolved; OFF during normal spotlight use. This is not a physical light sensor. |

Home Assistant is optional. Commands may also be sent through MQTT. For example, with your own broker credentials:

```bash
mosquitto_pub -h BROKER_ADDRESS -t imou_spotlight/gate/light/set -m ON
mosquitto_pub -h BROKER_ADDRESS -t imou_spotlight/gate/light/set -m OFF
mosquitto_pub -h BROKER_ADDRESS -t imou_spotlight/gate/auto/set -m ON
```

Use non-retained commands. The controller ignores retained activation messages to avoid stale replays. The example uses a camera with configured bridge ID `gate`.

## Frigate automatic behavior

The controller subscribes to [`frigate/events`](https://docs.frigate.video/integrations/mqtt/), checks `after.camera`, `after.label == "person"`, tracked-object IDs and optional `after.current_zones`. When the last eligible person leaves, the controller waits `off_delay_seconds` (default **60 s**) before restoring the original scheme. A new qualifying object can keep the light on; `max_on_seconds` (default **300 s**) limits any single continuous activation while the controller runs. Stale tracked IDs are retired after `stale_event_seconds` (default **300 s**).

The bridge does **not** implement its own sunrise/sunset logic. A future autonomous mode could use astronomical solar elevation calculated from configured camera coordinates, without hardcoded clock times; see [night-mode design](docs/night-mode-design.md). A sample HA automation for enabling auto switches at night is in [`ha-night-mode.example.yaml`](ha-night-mode.example.yaml). **Important:** an HA outage at sunrise could leave an auto-mode switch enabled until HA reconnects; night-only operation via HA is advisory, not a local safety guarantee. Set zone restrictions if you need to avoid illuminating public areas.

### Test without a person

With automatic mode ON for a camera whose `frigate_camera` is `front_gate` and whose `zones` list is empty, publish a **non-retained** synthetic event to the MQTT topic `frigate/events`:

```json
{"type":"new","after":{"id":"local-spotlight-test-001","camera":"front_gate","label":"person","false_positive":false,"current_zones":[],"end_time":null}}
```

Then publish an end event for the **same** track ID:

```json
{"type":"end","after":{"id":"local-spotlight-test-001","camera":"front_gate","label":"person","end_time":1}}
```

Only perform this on a trusted broker: other consumers of `frigate/events` may respond to the synthetic event. It tests the controller's MQTT path, **not Frigate object detection**.

## Reliability and restoration

**Important: the controller is recoverable, not guaranteed fail-safe.** Before requesting `WhiteMode`, it atomically saves the original lighting scheme (and Lighting_V2 when using manual/auto illumination overrides) under persistent `/data/state.json`. Normal `SIGTERM` tries to restore; after a crash or network interruption a restarted controller reads that state and retries restoration. `stop_grace_period: 60s` is included in the Docker deployment templates. Timed restoration continues locally during a broker outage while the controller is running.

No software process can restore a camera while the service is powered off or the camera cannot be reached. A lost or corrupted state volume also removes recovery information. The Home Assistant problem diagnostic `Restoration pending` becomes ON for **failed/interrupted operations needing recovery**, not during ordinary timed illumination. It does not prove the LED's physical state.

**Follow the detailed, non-destructive-first [recovery testing checklist](docs/recovery-testing.md)** for normal restart, forced kill, offline camera simulation, and MQTT disruption testing. Keep auto-mode OFF while performing these tests.

## Tests

```bash
python -m unittest discover -s tests -v
```

The **33 offline unit tests** cover payload structure, manual and automatic timing, zones, maximum activation, snapshot persistence, restart recovery, restoration retries when a camera is unavailable, MQTT-disconnect timeout behavior, and diagnostic discovery. They mock DVRIP and MQTT; they **do not** validate actual container signals, physical LED state after a power failure, or reconnect behavior on real cameras.

## GitHub Actions and Portainer Git deployment

Every `main` update triggers an Actions workflow that runs the unit tests and
builds `linux/amd64` and `linux/arm64` images for
`ghcr.io/luciandf/imou-camera-local-control:latest` and a commit-specific
`sha-...` tag. The workflow must complete successfully before any image can be
pulled. A new GHCR package may initially be **private**, even for a public
source repository; set package visibility to Public or configure registry
credentials in Portainer.

Portainer offers Git-backed stacks, but this repository uses Git SHA-256 object IDs;
compatibility with the Portainer version's Git importer is **not yet verified**.
For the existing Portainer Web-editor stack, use the prebuilt GHCR image and
keep the current stack. **Remote Portainer Agent deployments cannot build
`build:` directives**. Existing Web-editor stacks can be upgraded without
removing the stack by updating the image reference and removing the obsolete
DVRIP-helper bind mount. [Exact steps](docs/portainer.md).

## Security, licensing and scope

- Keep DVRIP on a trusted LAN; do not publish TCP/37777 or share camera administrator credentials.
- Keep `.env`, `config.json`, and `data/` out of git; see `.gitignore` and `.dockerignore`. The helper `imou_dvrip.py` is included (it contains no credentials).
- Audio (microphone recording and speaker talkback), siren control, and vendor-cloud functionality are **out of scope** pending physical testing and protocol validation.
- Licensed under the [MIT License](LICENSE). See [acknowledgments](NOTICE.md) for protocol research credits and source provenance.
- See [Frigate MQTT](https://docs.frigate.video/integrations/mqtt/), [Frigate–Home Assistant integration](https://docs.frigate.video/integrations/home-assistant/), [HA MQTT discovery](https://www.home-assistant.io/integrations/mqtt/), and [Docker Compose stop grace](https://docs.docker.com/reference/compose-file/services/).
