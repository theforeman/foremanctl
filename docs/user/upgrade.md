# Upgrading foremanctl

Foremanctl releases are locked to specific Foreman images with version-compatible dependencies and plugins. Your system's installed `foreman-release` repository configuration RPM locks your system to the correct foremanctl version, which in turn will pull the correct Foreman images. For nearly all install situations, upgrading your Foreman server should be approached through upgrading `foremanctl`.

Foreman MUST be upgraded one release at a time (e.g. 3.19 -> 3.20).

Scroll to the correct procedure below which matches your installation environment type ([RPM](#upgrading-foremanctl-from-rpm-install) and [disconnected RPM](#upgrading-foremanctl-from-disconnected-rpm-install)).

# Upgrading foremanctl y-stream (ex. x.1 to x.2)

## Upgrading foremanctl from RPM install

All steps must be run as root user.

1. Optional: Run `foremanctl health` to ensure your existing Foreman server is healthy. Correct any issues before continuing.
2. Consider backing up your Foreman environment before upgrade. See [Backup and Restore](backup-restore.md).
3. Manually update your Foreman Release repository to the next Foreman Y release:
    - `dnf upgrade https://yum.theforeman.org/releases/<next-version>/el9/x86_64/foreman-release.rpm`
    - Example: Foreman 3.19 -> 5.0 upgrades would use `dnf upgrade https://yum.theforeman.org/releases/5.0/el9/x86_64/foreman-release.rpm`.
5. If using `hammer` feature: install the Katello repository:
    - `dnf install https://yum.theforeman.org/katello/<current-version>/katello/el9/x86_64/katello-repos-latest.rpm`
    - This installs the `katello`, `candlepin`, and `pulpcore` repositories.
6. Update all packages to their latest versions:
    - `dnf upgrade`
7. Upgrade your Foreman environment:
    - `foremanctl upgrade`
    - This command disables sync plans for the duration of the upgrade and verifies no Foreman or Pulp tasks are running (failing immediately unless `--wait-for-tasks` is passed, which waits for them to complete instead). It then pulls the updated container images while services are still running (reducing the downtime window), stops the existing Foreman services (`foreman.target`), re-deploys your Foreman environment with the new images (running all upgrade jobs required by Foreman, its dependencies, and your configured plugins), waits for the Foreman API to be available, and executes registered upgrade tasks via `foreman-rake upgrade:run`. Finally it indexes container manifest metadata (`foreman-rake katello:import_container_manifest_labels`) and re-enables the sync plans it disabled. Expect this to take longer than typical deploys.
    - Parameters persisted from previous `foremanctl deploy` runs are reused automatically. Executed upgrade tasks are tracked in the database and skipped on subsequent runs, so re-running `foremanctl upgrade` is safe. If an upgrade is interrupted, sync plans disabled by it are re-enabled by the next successful `foremanctl upgrade` run.

## Upgrading foremanctl from disconnected RPM install

All steps must be run as root user.

1. Optional: On your disconnected environment, run `foremanctl health` to ensure your existing Foreman server is healthy. Correct any issues before continuing.
2. Consider backing up your Foreman environment before upgrade. See [Backup and Restore](backup-restore.md).
3. On an internet connected environment, install the same Foreman Release repository as your disconnected environment:
    - `dnf install https://yum.theforeman.org/releases/<current-version>/el9/x86_64/foreman-release.rpm`
    - This installs and enables `foreman` and `foreman-plugins` repositories.
4. If using `hammer` feature: On a connected environment, install the Katello repository:
    - `dnf install https://yum.theforeman.org/katello/<current-version>/katello/el9/x86_64/katello-repos-latest.rpm`
5. On an internet connected environment, create a local mirror of the Foreman repository:
    - `reposync -n -p /path/to/mirror --download-metadata --repoid=foreman`
    - If using the `hammer` feature, add `--repoid=foreman-plugins --repoid=katello` to the previous command.
6. On an internet connected environment, install foremanctl and configure it identically to your disconnected environment:
    - `dnf install foremanctl`
    - Note the version of foremanctl which installed.
    - Configure your internet connected foremanctl to use the same features as your disconnected environment.
7. On an internet connected environment, pull updated container images:
    - `foremanctl pull-images`
    - Container image tags are updated over time for a given Foreman X.Y release to include the bug fixes and security patches.
    - Confirm the correct images were downloaded by running `podman images`. All images from your previous-version disconnected environment should be present on the internet connected environment. If images are missing, ensure foremanctl features parameters are identical between environments.
    - Run `podman save $(podman images --format "{{.Repository}}:{{.Tag}}" | tr '\n' ' ') -o <filename>.tar` to export all downloaded images as a tarball.
8. Using an available transport mechanism, move the following to your disconnected environment:
    - The `foreman` repo mirror and contents (contains the upgraded foremanctl package).
    - The foremanctl container image tarball.
9. On the disconnected environment, set up the repository mirrors:
    - Copy the mirrored directory to a stable location (e.g., `/var/repos/foreman`).
    - Redirect the existing repository configuration to use your local mirror:
      - `dnf config-manager --setopt=foreman.baseurl=file:///var/repos/foreman --save`
    - Verify the mirror is serving the correct package version with `dnf info foremanctl`. This version should match step 6.
    - If applicable, repeat for `foreman-plugins` and `katello`.
10. On the disconnected environment, stage the updated container images:
    - `podman load -i <filename>.tar`
11. On the disconnected environment, update all packages to their latest versions:
    - `dnf upgrade`
12. Upgrade your Foreman environment:
    - `foremanctl upgrade`
    - This command disables sync plans for the duration of the upgrade, verifies no Foreman or Pulp tasks are running (failing immediately unless `--wait-for-tasks` is passed, which waits for them to complete instead), stops the existing Foreman services (`foreman.target`), re-deploys your Foreman environment with the staged images, waits for the Foreman API to be available, and then executes registered upgrade tasks via `foreman-rake upgrade:run`, indexes container manifest metadata, and re-enables the sync plans it disabled. In air-gapped mode the image pull step is skipped; the images staged in step 10 are used.
