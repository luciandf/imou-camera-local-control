# Side quest: fully local onboarding and an external setup web UI

**Status: research only (5 December 2026).** This topic is deliberately separate
from the functioning Frigate/MQTT/DVRIP spotlight controller. No factory-reset
IPC-F42FE has been initialized without Imou's cloud, and no standalone onboarding
web interface has been implemented or tested.

## What we know — and what we do not

- The tested **IPC-F42FE** can be controlled over local DVRIP **after it has
  already been provisioned**. Local lighting and RTSP without internet do not
  establish whether first-time setup is possible without a cloud account.
- Third-party documentation for related **IPC-F42FEP** variants reports no
  conventional browser configuration interface. TCP/80 open on a camera is
  not proof that it offers a login page or onboarding wizard.
- Vendor and NVR workflows suggest local Wi-Fi provisioning / initialization
  mechanisms exist in portions of the Imou/Dahua ecosystem; availability on
  a factory-reset IPC-F42FE and complete independence from account binding
  remain unverified.

## Idea: supply *our own* onboarding web interface

A setup website **does not have to run on the camera**. A small application
hosted on a laptop, Raspberry Pi, LAN server, or temporary Wi-Fi setup box could
expose a browser-accessible local wizard, while a **backend** handles operations
which normal browsers cannot perform directly (DVRIP raw TCP, interface/Wi-Fi
switching, packet discovery, and securely communicating with a camera SoftAP).

Possible workflow for *an owned spare, factory-reset camera*:

1. Isolate the camera and a provisioning host from WAN access.
2. Discover Ethernet, DHCP, local provisioning AP, or other factory-default
   endpoints without modifying firmware.
3. Probe only documented/observed read-only identity and initialization
   responses; detect whether local credential bootstrap is supported.
4. If supported, initialize a new local admin password and provide Wi-Fi
   credentials over the camera's **verified** local provisioning mechanism.
5. Confirm the camera has joined the intended Wi-Fi and that independent local
   RTSP and DVRIP access work after power cycling while WAN access remains blocked.
6. Have the user approve each irreversible step; maintain explicit error and
   recovery paths without storing secrets in logs.

The web frontend and backend orchestration are conventional software work.
**The difficult, currently unsolved part is the protocol and authorization
model on a brand-new camera.** If the firmware refuses local initialization
without vendor-cloud authorization, adding a new web frontend cannot bypass
that limitation. A web UI would be *our external tool*, not a recovered
hidden web interface in the camera.

## Research gates

- **G1: read-only discovery:** identify factory-reset networking and
  candidate provisioning services.
- **G2: authenticated local initialization:** establish that local credentials
  can be set without vendor account/cloud access.
- **G3: Wi-Fi configuration:** prove an independent, local configuration path.
- **G4: rebooted offline operation:** RTSP + DVRIP operational with WAN blocked.
- **G5: reusable setup wizard:** only after G1–G4 work, implement a safe browser
  UI, secret handling, and model-specific compatibility detection.

Use a separate spare camera. **Do not reset or disconnect the three operational
cameras to pursue this experiment remotely.** Avoid modifying camera firmware
or exposing a LAN provisioning service to the internet.

Useful starting points:
- Local spotlight discovery: [protocol record](discovery-and-reproduction.md)
- [Imou IPC-F42FEP family reference](https://device.report/m/9d70c783bfd889922de8db10971035cef7129cbb91ed10dd150ff346ea952819)
- [Dahua DVRIP protocol research](https://github.com/mcw0/DahuaConsole)
