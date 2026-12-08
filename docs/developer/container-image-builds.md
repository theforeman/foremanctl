# Container Builds

All container images Foreman builds will live at `quay.io/foreman/$service:$tag`.
Dependent services that we do not build ourselves will have a copy of containers stored in Foreman’s quay.io to allow tagging with the Foreman version.

There will be three flavors of Foreman containers:

  * Vanilla Foreman
  * Foreman + Katello
  * Foreman + all plugins

Stage versions of containers will have stage in the namespace and be published in the Foreman's quay repository:

  * `quay.io/foreman/stage/$service:$tag`

The base image will be `quay.io/centos/centos:stream10`.

## Containerfile Artifacts

Container files will be stored in repositories for each service that mimic packaging.

  * [foreman-oci-images](https://github.com/theforeman/foreman-oci-images)
  * [pulp-oci-images](https://github.com/theforeman/pulp-oci-images)
  * [candlepin-oci-images](https://github.com/theforeman/candlepin-oci-images)

## Container Image Tagging

The tagging rules for release containers images:

  * Project version: X.Y.Z
  * Project version: X.Y
  * Foreman version: foreman-X.Y
  * Foreman version: foreman-X.Y.Z

The tagging rules for nightly container images:

  * nightly
  * Project version: X.Y.Z

## Testing Packit builds and OCI images

Use forge to test unreleased Foreman, Smart Proxy and plugin changes on disposable deployments. It prepares one image per selected component and can activate the images in the same command.

Run forge from a controller with the checkout, its [development dependencies](../../DEVELOPMENT.md) and SSH access. Targets need configured package repositories; forge does not provision machines or need to be installed on them. Container operations run as root.

| Command | Default inventory target |
| --- | --- |
| `forge deploy-packit` | `quadlet`, for a server and its local proxy |
| `forge deploy-proxy-packit` | `proxy`, for a standalone proxy |

| Action | Result |
| --- | --- |
| No action flag | Prepare images without stopping services, changing their image bindings or running migrations. |
| `--apply` | Update an existing deployment, retain its configuration and credentials, run required migrations and check readiness. |
| `--deploy` | Run the full deployment playbook with normal deployment options. Use for fresh environments or intentional reconfiguration. |

For preparation or `--apply`, `--target-host` accepts an inventory host, hostname, IP address or SSH alias. Existing inventory settings are retained; unlisted hosts are added only for that invocation. Configure SSH users, keys and jump hosts in `~/.ssh/config` as for `ssh HOST`. Full `--deploy` requires inventory host `quadlet` or `proxy`.

### Update an existing server

Replace these example URLs with compatible PRs that have successful EL10 x86_64 Packit builds:

```bash
./forge deploy-packit --target-host test-server --apply \
  --foreman-pr-url https://github.com/theforeman/foreman/pull/100 \
  --foreman-pr-url https://github.com/theforeman/foreman_ansible/pull/200 \
  --proxy-pr-url https://github.com/theforeman/smart-proxy/pull/300 \
  --proxy-pr-url https://github.com/theforeman/smart_proxy_ansible/pull/400
```

Supply one URL for one PR, or repeat the component's option to combine core and plugin builds in one RPM upgrade transaction. Every repository must contain compatible packages that can replace the installed versions. Two PR builds of the same package cannot merge their source changes; build a branch containing both changes instead.

`--apply` needs no original installation options. Plugins must already be installed and configured. After it finishes, use the existing application URL and login.

### Deploy a fresh server

Use `--deploy` with normal deployment options and matching feature flags:

```bash
./forge deploy-packit --deploy \
  --foreman-pr-url https://github.com/theforeman/foreman/pull/100 \
  --proxy-pr-url https://github.com/theforeman/smart-proxy/pull/300 \
  --add-feature foreman-proxy \
  --initial-admin-password changeme --tuning development
```

Full deployment reapplies configuration; a fresh checkout does not inherit a remote server's installation settings. To test foremanctl changes, run that revision on the controller. PR URLs select RPM builds, not the controller's implementation.

### Deploy or update a standalone proxy

Generate an [auth bundle](../user/certificates.md#auth-bundle-for-secondary-systems) on the server before a fresh proxy deployment:

```bash
./forge deploy-proxy-packit --deploy \
  --proxy-pr-url https://github.com/theforeman/smart-proxy/pull/300 \
  --auth-bundle /absolute/path/proxy.example.com.tar.gz \
  --foreman-fqdn foreman.example.com
```

An existing proxy uses its current configuration and needs no new bundle:

```bash
./forge deploy-proxy-packit --target-host test-proxy --apply \
  --proxy-pr-url https://github.com/theforeman/smart-proxy/pull/300
```

Repeat `--proxy-pr-url` for proxy plugins. Standalone proxies accept only proxy selections and skip Foreman migrations.

### Select OCI images

Pass a published tag or digest to select a base image, optionally adding Packit builds:

```bash
./forge deploy-packit --target-host test-server --apply \
  --foreman-image quay.io/foreman/stage/foreman:pull-request-160 \
  --foreman-pr-url https://github.com/theforeman/foreman/pull/100
```

Use `--foreman-proxy-image` for the proxy. Omit PR URLs for image-only testing. Adding a feature requires its packages in the image and matching foremanctl configuration; image selection does not enable features.

### Prepare images separately

Omit the action flag to keep service management separate. Numeric and component-specific selectors are also available:

```bash
./forge deploy-packit --pr-url https://github.com/theforeman/foreman/pull/100
./forge deploy-packit --component foreman-proxy --pr 300
```

`--component` defaults to `foreman` for `deploy-packit` and `foreman-proxy` for `deploy-proxy-packit`. Numeric `--pr` accepts `--repo-org` (default `theforeman`) and `--repo-name` (default `foreman` or `smart-proxy`). Repeated `--pr-url` options combine repositories for that component. `--base-image` selects its base; do not combine it with `--foreman-image` or `--foreman-proxy-image`.

Prepared mutable tags can be activated through the deployment's normal service workflow if its pull policy reuses local images. Digest-pinned deployments require `--apply` or `--deploy`.

### Image selection and activation

Forge reads effective image references and registry settings from generated Quadlet units, including for stopped containers. It reuses existing cached images by ID, preserving custom bases and installed packages. Explicit selectors choose another base; fresh full deployments refresh their selected bases.

Fresh targets use configured image defaults or explicit selectors. Drop-in directories alone do not supply an effective base without generated units. Conflicting overrides must be resolved before activation.

Registry credentials come from the image unit's `AuthFile`, its effective `REGISTRY_AUTH_FILE`, or the configured `images_registry_auth_file`, in that order. Credentials are used for pulls and builds without being copied into images. Public pulls allow an absent fallback file. See [registry authentication](deployment.md#authenticated-registry-handling).

`--apply` requires rootful Quadlet application units and, for Foreman updates, migration units. Inconsistent images or credentials, service command replacements and `EnvironmentFile` authentication are rejected. Native Quadlet validation and image preparation finish before services stop.

Activation stops application services and their activators, writes forge-owned `zz-foremanctl-packit.conf` bindings, and preserves other configuration. Foreman updates run migrations and seed when needed. Services restart and recurring jobs remain scheduled by their timers. The command checks running image IDs and readiness: the server API with CA/hostname verification, or the proxy listener.

Run the application test suite separately with `forge test`; see the [testing guide](testing.md).

### Repeated runs and failures

Images, local tags, migrations and forge-owned bindings persist. Without an explicit base, reruns build on the current image; omitting a PR does not remove it. Use a clean deployment for unrelated changes.

Build or preflight failures leave services untouched. Migration or activation failures leave the application stopped for diagnosis and retry. There is no automatic rollback: restore a snapshot or discard the deployment. Pulling an original image alone does not undo migrations or remove test bindings.

For production custom-image configuration, see [Quadlet overrides](deployment.md#image-overrides-via-drop-ins).
