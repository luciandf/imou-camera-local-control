# Dynamic zone filtering from Frigate MQTT

The bridge does **not** maintain its own zone polygons or poll Frigate for zone geometry. Frigate is authoritative for zone membership. On `frigate/events` messages the `after.current_zones` array contains zone names occupied by that tracked person; Frigate publishes updates on zone changes.

## Camera `zones` modes

| Setting | Automatic spotlight triggers when... |
|---|---|
| `"zones": []` | Any eligible person appears in the frame (existing default) |
| `"zones": ["*"]` | The person currently occupies **at least one** Frigate zone |
| `"zones": ["entrance", "driveway"]` | The person currently occupies one of those specific zones |

Example camera entry in **your private `config.json`**:

```json
{
  "id": "gate",
  "ip": "192.168.1.101",
  "frigate_camera": "front_gate",
  "zones": ["*"],
  "auto_enabled": false
}
```

All names and addresses in this snippet are **examples**, not values for your installation. Enable automatic mode only when ready to test.

For wildcard mode (`["*"]`), newly added zones become eligible automatically; removed zones stop matching; renamed zones are eligible under their new names. Changes to zone shapes and positions are reflected in subsequent Frigate MQTT zone updates. No bridge restart or HTTP API calls are required for changes on the Frigate side.

For **explicit named zones**, geometry edits are reflected dynamically, but renaming a selected zone requires editing its name in private `config.json` and restarting the bridge. Renames cannot reliably be distinguished from deletion and creation of a different region.

A person outside all zones does not activate wildcard mode. Invalid zone payloads are ignored. `["*", "entrance"]` is rejected as ambiguous.

When the last tracked person leaves an eligible zone, the usual `off_delay_seconds` applies. New eligible person updates cancel the off-delay. Manual control remains independent of zones.

## Synthetic MQTT test

With the camera's automatic switch enabled and `zones: ["*"]`, publish a **non-retained** Frigate-compatible `new` event (see README for the full envelope) with `after.current_zones: []`; no light should activate. Publish an `update` for the *same* tracked ID with `after.current_zones: ["any_current_zone"]`; the light should activate. Update again with `current_zones: []` to begin the off-delay, then send an `end` event. Other MQTT subscribers may react to these synthetic events; only test on your trusted broker.

Reference: https://docs.frigate.video/integrations/mqtt/
