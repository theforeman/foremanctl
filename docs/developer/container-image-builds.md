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

Use forge to prepare images containing unreleased Foreman, Smart Proxy or plugin RPMs. Run it from a configured development checkout with an inventory target and access to compatible successful EL10 x86_64 Packit builds.

```bash
./forge deploy-packit --pr-url https://github.com/theforeman/foreman/pull/100
./forge deploy-packit --component foreman-proxy --pr-url https://github.com/theforeman/smart-proxy/pull/300
```

Replace the example URLs with the builds to test. `--component` defaults to `foreman`. Numeric `--pr` accepts `--repo-org` (default `theforeman`) and `--repo-name` (default `foreman` or `smart-proxy`). Use a plugin repository name to test its build; the plugin must already be installed in the base image.

The configured component image variables supply the base and output name. `--base-image` overrides the build source while retaining the configured output name. Images are built in root's local Podman store on the selected inventory host. Preparation does not stop services or run migrations; activate the resulting image through the deployment's normal service or deployment workflow.

### Combine dependent PRs

Repeat `--pr-url` to upgrade core and plugin packages together for the selected component:

```bash
./forge deploy-packit --component foreman-proxy \
  --pr-url https://github.com/theforeman/smart-proxy/pull/300 \
  --pr-url https://github.com/theforeman/smart_proxy_ansible/pull/400
```

Every selected repository is enabled before one RPM upgrade transaction. Empty repositories and repository failures stop the build. Each selected PR must have compatible packages. Builds of the same package cannot merge their source changes; use a branch containing the combined changes for that package.
