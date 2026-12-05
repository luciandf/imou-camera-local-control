# Portainer deployment and updates

This standalone bridge runs independently of Frigate and Home Assistant. It
requires outbound MQTT connectivity and local TCP/37777 access to the cameras.
No inbound ports need to be published.

## What Portainer can build

**Portainer supports Git-backed Compose stacks**, but deploying a `build:`
section against a **remote Docker Agent** is unsupported in current Portainer.
See [Portainer's known issue](https://docs.portainer.io/faqs/known-issues/docker-compose-files-including-build-steps-fail).

The recommended workflow is **GitHub Actions builds and publishes the image to
GitHub Container Registry (GHCR); Portainer deploys the prebuilt image**.
This works whether Portainer is attached directly to the Docker socket or
manages the Docker host remotely.

For a **local Docker socket endpoint**, you can instead deploy a Git-backed
stack with `docker-compose.yml` (contains `build: .`). This is not supported on
remote Agent environments. The prebuilt-image path is preferred and tested by CI.

## Initial host preparation (the Frigate Docker host)

**Keep your existing deployment data.** These steps target
`/opt/imou-frigate-spotlight` for compatibility with the first Portainer stack.
Run on the actual Docker host, not the separate Portainer server:

```bash
mkdir -p /opt/imou-frigate-spotlight/data
cd /opt/imou-frigate-spotlight
# If config.json already exists, DO NOT replace it.
# If this is a first installation only, copy config.example.json to config.json
# and edit broker IP, camera addresses and actual Frigate names.
chown 10001:10001 data
chmod 700 data
# Preserve config.json, .env, and data/state.json across upgrades.
```

The runtime mounts `config.json` read-only and `data/` read-write. The DVRIP
client is **inside the Docker image** and no longer requires a bind mount.
Store `MQTT_USERNAME`, `MQTT_PASSWORD` and `CAMERA_PASSWORD` as Portainer stack
environment variables. Do not commit credentials or runtime camera addresses.

## SHA-256 Git repository compatibility

**Important for this repository:** GitHub reports SHA-256 object IDs (64 hexadecimal
characters). Portainer's Git integration has historically used go-git v5, and
SHA-256 repository support depends on the Git implementation/version installed.
We have **not verified** Portainer's Git importer against this new SHA-256
repository. A repository clone failure is not a camera or Docker issue.

**Recommended for the existing working deployment:** keep the Portainer
Web-editor stack and update only its image to the successful GHCR build, as
described below. This does not require Portainer to clone any Git repository.
If you want Portainer's Git-backed source management later, test its clone
compatibility first while leaving the working stack intact.

## Optional first-time deployment from Git (version-dependent)

1. Check [GitHub Actions](https://github.com/luciandf/imou-camera-local-control/actions)
   and ensure the `Test and publish container image` workflow succeeded.
2. Check the [GHCR package](https://github.com/users/luciandf/packages/container/package/imou-camera-local-control).
   New personal-account GHCR packages may default to **private**. Set it
   **Public** in Package settings or configure authenticated `ghcr.io` registry
   access in Portainer. A public package can be pulled anonymously.
3. In **Portainer → Stacks → Add stack → Git Repository**, enter:

   - Repository: `https://github.com/luciandf/imou-camera-local-control.git`
   - Reference: `refs/heads/main`
   - Compose path: `portainer-git-stack.yml`

4. Add stack variables: `MQTT_USERNAME`, `MQTT_PASSWORD`, `CAMERA_PASSWORD`.
   Optionally set `IMAGE_TAG=sha-...` to pin a specific published commit.
5. Deploy. Verify that only one container named `imou-spotlight` exists.
6. In Home Assistant, start with automatic spotlight switches **OFF** and test
   one timed manual light command and the subsequent restoration.

Git polling can fetch new Compose changes; **it does not itself compile Python**.
The GitHub Actions workflow builds the image. A `latest` tag can be pulled on
stack redeployment; wait until the image workflow has finished before pulling.
For change control, pin `IMAGE_TAG=sha-...` and update it explicitly.

## Updating an existing Portainer Web editor stack (no migration needed)

This is the **least disruptive option** if the old Portainer stack is already
running and working:

1. Confirm all lights are OFF, disable auto mode temporarily, and make a backup
   of `config.json` and `data/state.json` on the Frigate host.
2. Wait until the GitHub Actions image publishing workflow has succeeded and
   GHCR permissions allow Portainer to pull the image.
3. In **Portainer → Stacks → imou-frigate-spotlight → Editor**, change
   `image: imou-spotlight:0.1` to
   `image: ghcr.io/luciandf/imou-camera-local-control:latest`.
4. Remove any `pull_policy: never` entry and use `pull_policy: always`.
5. Remove the old `/opt/imou-frigate-spotlight/imou_dvrip.py:/app/imou_dvrip.py:ro`
   bind mount. Keep **the existing config and data mounts unchanged**.
6. Keep `stop_grace_period: 60s`, the existing environment variables, and
   all other security restrictions. Select **Update stack** and pull the image.
7. Check the container logs, MQTT entities, manual light activation, and
   restoration.

Do **not** create a second stack while the original `imou-spotlight` container
is running; both stacks would conflict over the container name and potentially
compete for camera state. You can later convert to a Git-backed stack by
removing the Portainer-managed stack **without deleting the bind-mounted host
files**, then redeploying from Git with the same mounts and secrets.

## Recovery constraints

Do not change or delete `/opt/imou-frigate-spotlight/data` or `state.json` while
recovery is pending. A restart can restore light state only if the saved state
survives and the camera is reachable. See [recovery tests](recovery-testing.md).
