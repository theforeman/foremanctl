# Upgrading foremanctl

Foremanctl releases are locked to specific Foreman images with version-compatible dependencies and plugins. Your system's installed `foreman-release` repository configuration RPM locks your system to the correct foremanctl version, which in turn will pull the correct Foreman images. For nearly all install situations, upgrading your Foreman server should be approached through upgrading `foremanctl`.

Foreman MUST be upgraded one release at a time (e.g. 3.19 -> 3.20).

## PostgreSQL 16.16 index maintenance

When deploying an internally managed PostgreSQL 16.16 or later 16.x image,
Foremanctl rebuilds B-tree indexes using `bpchar_ops` or `bpchar_pattern_ops`
before running index integrity checks or starting application services. This
covers PostgreSQL 13-to-16 upgrades, minor image updates that retain the existing
database directory, and existing PostgreSQL 16.16 clusters that still need repair.
PostgreSQL changed deduplication support for these indexes in 16.16; installing
the updated image does not repair existing indexes.

Candidate discovery happens before shutdown for this repair; major PostgreSQL
upgrades retain their existing shutdown requirements. If no indexes match, the
repair records completion without stopping applications. Matching indexes are
rebuilt once per database cluster. Foremanctl stops application services as
deployment policy; PostgreSQL's ordinary `REINDEX` uses locks and does not
require stopping services. Allow additional downtime and free space for
rebuilding the affected indexes. If rebuilding fails, services remain stopped:
correct the reported error and rerun the deployment command before starting
Foreman services. Completion is recorded only after every database succeeds.
Images older than 16.16 do not record completion or perform this maintenance.

Completion is stored in `.foreman-bpchar-reindex` inside the PostgreSQL cluster
data directory, using the same format as foreman-installer. An in-place migration
that preserves the cluster and its identifier also preserves completed maintenance,
including when the container moves the cluster into its `userdata` directory.

The selection includes constrained `CHAR(n)` indexes: although their values are
safe from the PostgreSQL wrong-results bug, old deduplication metadata can still
make `amcheck` reject them. Matching indexes are conservatively rebuilt once even
if already compatible; checking the stored metapage flag would require additional
inspection facilities. Indexes with `INCLUDE` columns are excluded because they
cannot use deduplication.

For externally managed databases, the database administrator must perform the
required index maintenance after updating PostgreSQL. See the
[PostgreSQL 16.16 release notes](https://www.postgresql.org/docs/16/release-16-16.html).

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
7. Optional Pre-pull container images to reduce downtime during deploy:
    - `foremanctl pull-images`
    - Container image tags are updated over time for a given Foreman X.Y release to include the bug fixes and security patches.
    - This step is optional but recommended. Services can continue running while images are pulled, reducing the downtime window during the deploy.
8. Stop the existing Foreman services:
    - `systemctl stop foreman.target`
9. Run upgrade tasks by re-deploying your Foreman environment: 
    - `foremanctl deploy` 
    - Please see [Parameters](parameters.md) for additional deployment options.
    - This deploy command will pull new images (if not already pulled in the previous step) and run all upgrade jobs required by Foreman, its dependencies, and your configured plugins. Expect this deploy to take longer than typical deploys.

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
12. Stop the existing Foreman services:
    - `systemctl stop foreman.target`
13. Run upgrade tasks by re-deploying your Foreman environment: 
    - `foremanctl deploy`
