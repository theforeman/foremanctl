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

## Testing Packit builds

Use forge to prepare Foreman and Smart Proxy images from compatible successful EL10 x86_64 Packit builds. Run it from a configured development checkout with SSH access to existing inventory targets. VMs and package repositories must already be configured.

`deploy-packit` targets inventory host `quadlet`; `deploy-proxy-packit` targets `proxy`. Without an action flag, the commands only prepare images. Add `--deploy` to build all selected images and then run the normal full deployment playbook.

### Deploy a server and its local proxy

Replace the example URLs with the builds to test:

```bash
./forge deploy-packit --deploy \
  --foreman-pr-url https://github.com/theforeman/foreman/pull/100 \
  --foreman-pr-url https://github.com/theforeman/foreman_ansible/pull/200 \
  --proxy-pr-url https://github.com/theforeman/smart-proxy/pull/300 \
  --proxy-pr-url https://github.com/theforeman/smart_proxy_ansible/pull/400 \
  --add-feature foreman-proxy --add-feature ansible \
  --initial-admin-password changeme --tuning development
```

Omit URLs to test fewer PRs. Each component is built once, with every selected repository enabled before one RPM upgrade transaction. Every repository must contain packages. Two builds of the same package cannot merge their source changes; use a branch containing the combined changes for that package.

### Deploy a standalone proxy

Generate an auth bundle on its server before deployment:

```bash
./forge deploy-proxy-packit --deploy \
  --proxy-pr-url https://github.com/theforeman/smart-proxy/pull/300 \
  --auth-bundle /absolute/path/proxy.example.com.tar.gz \
  --foreman-fqdn foreman.example.com
```

Repeat `--proxy-pr-url` for proxy plugins. Plugin packages must already be installed in their base image, and their feature options must be enabled as usual. Full deployment reapplies configuration and requires the appropriate installation options; a fresh checkout does not inherit another controller's saved settings.

### Prepare images separately

Omit `--deploy` to prepare images without operating services. The original `--pr`, `--pr-url`, `--component` and repository selectors remain available. `--component` defaults to `foreman` for `deploy-packit` and `foreman-proxy` for `deploy-proxy-packit`. Numeric `--pr` accepts `--repo-org` and `--repo-name`. Repeated `--pr-url` options combine builds for that component, while `--foreman-pr-url` and `--proxy-pr-url` group both components explicitly.

`--base-image` chooses the legacy component's build source. Image variables supply the configured base/output defaults. Preparation can use another existing inventory host through `--target-host`; full deployment uses `quadlet` or `proxy`.

All builds finish before an existing target is stopped for full deployment. A failed build prevents deployment. These commands require access to image registries and RPM repositories. Run `forge test` separately for application integration tests.
