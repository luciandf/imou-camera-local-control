# Night-mode policy (design; not yet implemented)

**No hardcoded daily hours are proposed or implemented.** The current bridge does not have an autonomous day/night condition. A Home Assistant example uses sun events to enable/disable its automatic spotlight switch, but if Home Assistant becomes unavailable, that switch can remain in its previous state.

For autonomous gating, calculate **solar elevation** at explicitly configured camera latitude/longitude from the current UTC time, for example with Astral. A configurable solar-angle threshold (0 degrees at the horizon, or a negative angle for twilight) is **not a hardcoded clock time**. Calculated sunrise/sunset changes through the seasons and does not require network access, provided the host clock is synchronized.

A sensible policy would gate only *automatic* Frigate-triggered lighting, while leaving manual Home Assistant activation available. If coordinates or the clock are unavailable, automatic activation should fail closed rather than defaulting to night. An ambient light sensor or firmware day/night indicator could be another option, but reliability has **not** been validated for IPC-F42FE.

**No coordinates have been configured and no night gating has been implemented in this release.** This is a design document, not a feature claim.

References:
- https://www.home-assistant.io/integrations/sun
- https://astral.readthedocs.io/en/latest/package.html
