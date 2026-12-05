# Deploy and manage with Portainer

The controller is an **external service**, not a Frigate add-on, and does not require opening an inbound port. It can run on the same Docker engine as Frigate, or on another engine with access to MQTT and camera DVRIP TCP/37777.

## Initial host preparation

On the Docker host selected in Portainer:

```bash
mkdir -p /opt/imou-frigate-spotlight/data
cd /opt/imou-frigate-spotlight
# Copy repository files into this directory (e.g. git clone, rsync or unzip)
cp config.example.json config.json
cp /path/to/your/verified/imou_dvrip.py ./imou_dvrip.py
chown 10001:10001 data
chmod 700 data
# Edit config.json with your real broker and camera addresses
# Verify there are no secrets in tracked files before any git push
docker build -t imou-spotlight:0.1 .
docker image ls --filter reference='imou-spotlight*'
```

`imou_dvrip.py` is deliberately not included in this repository. It must be supplied by the user. If it has additional Python dependencies, add those dependencies to `requirements.txt` and rebuild.

## Portainer Stack

1. Open **Portainer → Stacks → Add stack → Web editor**.
2. Name the stack `imou-frigate-spotlight`.
3. Paste `portainer-stack.example.yml` and adapt the absolute bind-mount paths for your Docker host.
4. Add the stack environment variables `MQTT_USERNAME`, `MQTT_PASSWORD` and `CAMERA_PASSWORD` (Portainer Stack environment section). Do not paste credentials into public repository files.
5. Click **Deploy the stack**. The image must already exist on the **same Docker engine** used by the Portainer environment. `pull_policy: never` prevents a pointless Docker Hub pull.
6. Open **Containers → imou-spotlight → Logs**. Confirm MQTT connection and discovery. Check the three camera mapping IDs against your Frigate configuration.

Start with `auto_enabled: false` in `config.json` for each camera. Use the HA timed switch to test one spotlight before enabling person events.

### Persist recovery state

Mount `/data` to a persistent, writable host directory owned by container UID `10001`. Losing that directory can prevent recovery after a crash. Never recreate, wipe or replace it casually during upgrades when a light might be ON.

### Updates

The Portainer stack uses a locally built image tag. Changing the GitHub repository does **not** update your running container automatically.

1. Copy updated code to the same host directory (leave `config.json`, `.env` and `data/` intact).
2. Rebuild the image, preferably with a **new immutable tag** such as `imou-spotlight:0.2`.
3. Change the stack's `image:` to the new tag and **Update the stack** in Portainer.
4. Confirm the new container starts, restores any saved state if necessary, and connects to MQTT.

Avoid modifying the spotlight container with `docker compose up` after moving stack management to Portainer; build the image with `docker build` but deploy through Portainer.

### Shutdown / recovery

Use `stop_grace_period: 60s` (included in the example) so Docker does not cut short multiple camera restoration attempts. This improves clean shutdown but does **not** guarantee restoration after `SIGKILL`, loss of power or network. Follow `docs/recovery-testing.md` for live and simulated tests.