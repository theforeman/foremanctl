# Deployment Design

## Deployment architecture

The primary way of deployment is to install `foremanctl` on a system and then let `foremanctl` deploy the various components on the same system.
As `foremanctl` is Ansible-based, this means that the ["control node"](https://docs.ansible.com/projects/ansible/latest/network/getting_started/basic_concepts.html#control-node) and the ["managed node"](https://docs.ansible.com/projects/ansible/latest/network/getting_started/basic_concepts.html#managed-nodes) are the same system (`localhost`).

To simplify the "install `foremanctl`" step, our test infrastructure uses different systems for the "control node" (the system the source code is cloned to) and the "target node" (the VM created by our development tooling).
The same architecture can be used for testing changes against `foremanctl`.

There is a desire to allow deployments where a single `foremanctl` control node manages multiple managed nodes, but no code exists yet for this.

The rest of this documentation assumes you have `foremanctl` installed inside a VM and "control node" and "managed node" are the same system (`localhost`).
If they are not, adjust any calls to use `./foremanctl` from the Git checkout.

## Firewall prerequisites

Configure host and network firewalls before running `foremanctl deploy`, `foremanctl deploy-proxy`, or `foremanctl restore`.
Foremanctl deploys the services, but it does not open their host firewall ports.
If you do not use `firewall-cmd`, apply equivalent rules with your firewall management tool.

On each host, identify the firewalld zone that handles the expected deployment traffic:

```console
# firewall-cmd --get-active-zones
# ZONE=your-deployment-zone
```

Replace `your-deployment-zone` with the appropriate zone for that host, taking account of interface and source bindings.
If the relevant traffic uses more than one zone, configure the rules for each relevant zone as appropriate.
The commands below add only the required rules to both runtime and permanent configuration without copying unrelated runtime changes over existing permanent rules.

### Server host

Allow HTTP and HTTPS access to the Foreman server:

```console
# firewall-cmd --zone="$ZONE" \
  --add-service=http \
  --add-service=https
# firewall-cmd --permanent --zone="$ZONE" \
  --add-service=http \
  --add-service=https
```

### Proxy host

Allow HTTP and HTTPS access to the proxy's content service, access to the provisioning templates service on TCP port 8000, and communication with the Foreman Proxy API on TCP port 8443:

```console
# firewall-cmd --zone="$ZONE" \
  --add-port=8000/tcp \
  --add-port=8443/tcp \
  --add-service=http \
  --add-service=https
# firewall-cmd --permanent --zone="$ZONE" \
  --add-port=8000/tcp \
  --add-port=8443/tcp \
  --add-service=http \
  --add-service=https
```

Ensure that network firewalls permit the Foreman server to reach the proxy on TCP port 8443 and permit the proxy to reach the Foreman server on TCP port 443.
For a content-enabled proxy, also permit the Foreman server to reach the proxy on TCP port 443 for Pulp smart proxy registration and feature discovery.
Restrict access to the expected server, proxy, and client networks where possible.

Verify both the active and permanent rules in the selected zone on each host:

```console
# firewall-cmd --zone="$ZONE" --list-all
# firewall-cmd --permanent --zone="$ZONE" --list-all
```

These examples use Foremanctl's defaults. If you changed the listener ports, use the configured ports instead.

Optional features such as DNS, DHCP, TFTP, Puppet, and remote execution require additional ports.
Review the current [Foreman server](https://docs.theforeman.org/nightly/Planning_for_Project/index-katello.html#foreman-port-and-firewall-requirements) and [Smart Proxy](https://docs.theforeman.org/nightly/Planning_for_Project/index-katello.html#smart-proxy-port-and-firewall-requirements) port requirements before enabling those features.
Internal container services do not need public firewall rules; see [Network Architecture](../architecture/network.md) for the exposed entry points.

## Deployment Types

foremanctl supports two deployment types: **server** and **proxy**. Each has its own sub-command, flavor, and set of services.

### Server

Deploys a Foreman server. This is the primary deployment type and the default entry point.


```console
# foremanctl deploy
```

### Proxy

Deploys a Foreman Proxy node that connects to a Foreman server.

Before running the proxy deployment, an auth bundle must be generated on the Foreman server and copied to the control node:

1. On the **Foreman server**, generate an auth bundle for the proxy hostname:

   ```console
   # foremanctl auth-bundle proxy.example.com
   ```

   This produces a tar archive at a path like `/var/lib/foremanctl/certs/bundles/<hostname>.tar.gz`.

> [!NOTE]
> The bundle includes the proxy's certificates and OAuth credentials needed for the proxy to communicate with the Foreman server.

2. Copy the bundle to the **control node**:

   ```bash
   vagrant ssh quadlet -- sudo cat /var/lib/foremanctl/certs/bundles/proxy.example.com.tar.gz > proxy.example.com.tar.gz
   ```

3. On the **control node** (where foremanctl is installed), run the deployment remotely via SSH:

   ```console
   # foremanctl deploy-proxy \
     --flavor foreman-proxy-content \
     --auth-bundle $(pwd)/proxy.example.com.tar.gz \
     --foreman-fqdn quadlet.example.com
   ```

## Deployment Paths

### Happy Path

The deployment utility should aim to support a minimal happy path for default deployment.

  1. Configure packaging repository
  2. Install `foremanctl` package
  3. Run deployment utility

### Advanced Path

The deployment utility should support advanced deployment paths that allow users to optimize and manage the procedure in more detail.
For example, pre-pulling images to reduce the core deployment utility runtime.

  1. Configure package repository
  2. Install `foremanctl` package
  3. Pull images
  4. Generate certificates
  5. Execute pre-requisite checks
  6. Run deployment utility
  7. Post deploy checks

### Features and Flavors

To allow deployments with different sets of functionality enabled, the deployment utility supports features and flavors.

- A feature is an abstract representation of "the deployed system can now do X", usually implemented by enabling a Foreman/Pulp/Hammer plugin (or a collection of these).
- A flavor is a set of features that are enabled by default and can not be disabled. This is to allow common deployment types like "vanilla foreman", "katello", "satellite" and similar.

Additionally to the functionality offered by plugins, we define the following "base" features:
- `foreman` to deploy the main Rails app and make the deployment a "Server"
- `foreman-proxy` to deploy the Foreman Proxy code
- `hammer` to deploy the base CLI

These base features control which plugins are enabled when a feature is requested.
- `foreman` + `remote_execution` = `foreman_remote_execution`
- `foreman-proxy` + `remote_execution` = `smart_proxy_remote_execution_ssh`
- `hammer` + `remote_execution` = `hammer_cli_foreman_remote_execution`

A deployment can have multiple base features enabled.

### Enabling IOP

IOP (Insights Operating Platform) deploys on-premise Insights services for advisor, vulnerability, and remediation. It requires internal database mode and depends on the `rh-cloud` and `katello` features.

```bash
./foremanctl deploy --add-feature iop
```

See [IOP Architecture](../architecture/iop.md) for details on the services deployed and configuration options, and [Network Architecture](../architecture/network.md) for how IOP sits on the shared container network.

### Image Management

foremanctl uses Podman quadlet [`.image` units](https://docs.podman.io/en/latest/markdown/podman-image.unit.5.html) to separate image sourcing from container definitions. Each unique container image (foreman, candlepin, pulp, etc.) gets a corresponding `.image` file deployed to `/etc/containers/systemd/`. Container roles reference these by name rather than by full image URL:

See the [podman-systemd.unit(5)](https://docs.podman.io/en/latest/markdown/podman-systemd.unit.5.html) reference for the full quadlet unit format.

```ini
# /etc/containers/systemd/foreman.image
[Image]
Image=quay.io/foreman/foreman:nightly
```

```ini
# /etc/containers/systemd/foreman.container (excerpt)
[Container]
Image=foreman.image
```

All containers that share a base image (e.g., foreman, dynflow-sidekiq, foreman-recurring) reference the same `.image` unit. systemd ensures the image is pulled before any dependent container starts.

#### Image Overrides via Drop-ins

foremanctl uses quadlet's native drop-in mechanism for image overrides. Each `.image` file has a corresponding `.image.d/` directory. Drop-in `.conf` files placed there are merged on top of the base in lexicographic order — last wins.

The quadlet generator reads from two directory tiers, with `/etc/` taking precedence over `/usr/share/`:

```
/usr/share/containers/systemd/
  foreman.image.d/
    10-product.conf                    # vendor/RPM layer
    20-archive.conf                    # local media layer

/etc/containers/systemd/
  foreman.image                        # base, always generated by foremanctl
  foreman.image.d/
    90-user.conf                       # user override layer
```

Precedence (last wins):

1. `foreman.image` — foremanctl default from `images.yml`
2. `10-product.conf` — vendor/RPM provided
3. `20-archive.conf` — local media provided
4. `90-user.conf` — user provided (highest priority)

#### registries.conf vs .image.d drop-ins

Both `registries.conf` and `.image.d` drop-ins can redirect where an image is pulled from, but they behave differently and suit different use cases.

`registries.conf` applies a transparent redirect at pull time — the image is fetched from the `location` registry but stored in local storage under the original `prefix` name. This means `podman images` shows the upstream name (e.g., `quay.io/foreman/foreman:nightly`), and the `.image` quadlet continues to reference that same name. This works well when the private registry mirrors upstream image names and tags exactly.

`.image.d` drop-ins directly replace the `Image=` value in the quadlet unit. The image is pulled from and stored under the new reference. This is required when the image name or tag changes completely (e.g., `quay.io/foreman/foreman:nightly` → `registry.example.com/org/foreman-rhel9:stream`), since `registries.conf` cannot remap image names — only registry/namespace locations.

#### Use Cases

##### Upstream default (no user action)

foremanctl generates `.image` files from its built-in `images.yml`:

```ini
# /etc/containers/systemd/foreman.image (generated by foremanctl)
[Image]
Image=quay.io/foreman/foreman:nightly
```

##### RPM-provided images

When a product uses different image names or tags from the upstream references (e.g., `foreman-rhel9:stream` instead of `foreman:nightly`), the RPM ships `.image.d` drop-ins to override each image unit directly:

```ini
# /usr/share/containers/systemd/foreman.image.d/10-product.conf (from RPM)
[Image]
Image=registry.example.com/org/foreman-rhel9:stream
```

```ini
# /usr/share/containers/systemd/candlepin.image.d/10-product.conf (from RPM)
[Image]
Image=registry.example.com/org/candlepin-rhel9:stream
```

No user action required beyond installing the RPM and logging into the product registry:

```bash
podman login --authfile=/etc/foreman/registry-auth.json registry.example.com
```

##### Air-gapped install from local media

In fully air-gapped environments, all container images required by the selected flavor and enabled features must be loaded into local Podman storage before running `foremanctl deploy`.

Vendor-provided offline media, such as Satellite ISOs that bundle images in OCI archive format, can automatically preload container image archives into your environment. For manual development or testing, you can import an image directly using:

```bash
skopeo copy \
  oci-archive:/path/to/media/{image}/{tag}/oci-archive.tar \
  containers-storage:{pullspec}
```

The destination `{pullspec}` must exactly match the effective image reference used by the generated Quadlet unit, including any `Image=` override provided by a drop-in.

After all required images are available locally, enable air-gapped mode:

```bash
./foremanctl deploy --air-gapped
```

When `--air-gapped` is enabled:
1. Generated image units use `Policy=never`.
2. Existing `00-pull-always.conf` overrides are removed.
3. Missing images cause deployment to fail instead of triggering a registry pull.
4. `foremanctl pull-images` is rejected without contacting a registry.
5. Katello’s `subscription_connection_enabled` setting is configured as read-only `false`

The `air_gapped` value is persisted in `/var/lib/foremanctl/parameters.yaml` and reused by subsequent foremanctl commands. Offline-media tooling may also persist this value before the first deployment.

##### User's own registry

When the private registry mirrors upstream image names and tags exactly, `registries.conf.d` handles namespace-level remapping. foremanctl images span two upstream namespaces, so two entries are needed at minimum. See [containers-registries.conf(5)](https://github.com/containers/image/blob/main/docs/containers-registries.conf.5.md) for the full format.

```toml
# /etc/containers/registries.conf.d/50-foremanctl-mirror.conf
[[registry]]
prefix = "quay.io/foreman"
location = "katello.example.com/default_organization/my_product"

[[registry]]
prefix = "quay.io/sclorg"
location = "katello.example.com/default_organization/my_product"
```

When the private registry uses different image names or tags, use `.image.d` drop-ins instead:

```ini
# /etc/containers/systemd/foreman.image.d/90-user.conf
[Image]
Image=katello.example.com/default_organization/my_product/foreman-rhel9:stream
```

Adjust the container image naming above to match your lifecycle environment's registry name pattern.

##### Developer testing a container build

An `.image.d` drop-in overrides a single image without affecting others:

```ini
# /etc/containers/systemd/foreman.image.d/90-user.conf
# To test https://github.com/theforeman/foreman-oci-images/pull/12345
[Image]
Image=quay.io/foreman/stage/foreman:pr-12345
```

#### Authenticated Registry Handling

foremanctl uses `/etc/foreman/registry-auth.json` as the default credential store. When pulling images from an authenticated registry, log in using that file:

```bash
podman login --authfile=/etc/foreman/registry-auth.json <registry>
```

Credentials must be for the registry the image is **physically pulled from**. When using `registries.conf` redirects, that is the `location` registry. When using `.image.d` drop-ins, that is the registry in the `Image=` value.

foremanctl sets `REGISTRY_AUTH_FILE` in the `[Service]` section of each generated `.image` file. Quadlet propagates this setting to the generated `*-image.service`, so podman uses the auth file whenever the image service runs — including during `pull-images`:

```ini
# /etc/containers/systemd/foreman.image (generated by foremanctl, excerpt)
[Service]
Environment=REGISTRY_AUTH_FILE=/etc/foreman/registry-auth.json
```

If the auth file does not exist (unauthenticated registry), podman ignores it gracefully — no error is raised.

#### Image Pulling (pull-images)

The `foremanctl pull-images` command is an optional pre-deployment step that pulls all container images before running `foremanctl deploy`. This reduces deploy time and allows pre-staging images separately from deployment.

The command uses the persisted deployment flavor and optional features. Before the first deployment, select them explicitly, for example `foremanctl pull-images --flavor katello --add-feature iop`. Subsequent runs reuse the persisted values. If neither an explicit nor persisted flavor is available, the command defaults to `katello`.

`pull-images` deploys the `.image` unit files (making them available for quadlet to merge with any existing drop-ins from installed RPMs), then starts each `*-image.service` to perform the actual pull. To ensure mutable tags (such as `nightly`, `latest`, or `stream`) are always refreshed, `pull-images` temporarily creates a `Policy=always` drop-in before starting each service and removes it afterward, restoring `Policy=missing` for normal operation. See the [`Policy` field in `podman-image.unit(5)`](https://docs.podman.io/en/latest/markdown/podman-image.unit.5.html) for the full list of pull policies.

```
/etc/containers/systemd/
  foreman.image.d/
    00-pull-always.conf    # created by pull-images, removed after pull
    90-user.conf           # permanent user override (if present)
```

Because the pull goes through the image services, any `.image.d` drop-ins already in place (e.g., from a product RPM) are respected — the image is pulled from whatever source the merged configuration specifies.

`pull-images` requires access to the configured container registry. It is rejected whenever air-gapped mode is active. For air-gapped installations, preload all required images into local container storage before running `foremanctl deploy --air-gapped`.

## Deployer Stages

The deployment utility will have internal execution stages.
Some of the stages will be made available to the user to run independently.

  1. Accept input parameters
  2. Validate input parameters
  3. Execute pre-requisite checks
    a. system requirements
    b. tuning requirements
    c. certificate requirements
  4. Place `.image` and `.container` files
  5. Create podman secrets
  6. Reload systemd
  7. (re)start services
  8. Execute post deployment checks
  9. Post deployment message

## Configuration Handling

When defining how a service will handle configuration there are best practices in design that should be followed.
The best practices are listed in preferential order.

  1. Use native environment variables
  2. Rely on envsubst with default config files in the container
  3. Mount config file from secrets

## HTTP Proxy Configuration

All containers have set `HttpProxy=false` to prevent containers from inheriting the host's proxy settings, which could interfere with container-to-container communication.

## Existing deployment handling

When the user provides parameters to alter the deployment, the deployment utility stores these and re-uses them on the next run, even if the user did not pass in the parameter again.

## Container changes (Upgrades)

When the running containers change because the stream was changed in the configuration, the deployment utility regenerates `.image` units with the new image references and restarts services to pull and use the updated images.

User drop-in overrides in `.image.d/90-user.conf` take precedence over the base `.image` values — if a user-provided drop-in pins a specific tag, it will not be changed by an upgrade.

As there is currently no way for the deployment utility to verify which image version is used by a running service, the user is advised to stop all services before performing an upgrade.

The upgrade process is:

  1. Update `foremanctl`: `dnf upgrade foremanctl`
  :exclamation: Ensure `/usr/share/foremanctl/src/vars/images.yml` contains the right target version while `foremanctl` is not yet properly aligned with Foreman releases.
  2. Stop services: `systemctl stop foreman.target`
  3. Deploy updated containers: `foremanctl deploy`
  4. Optional: Prune old container images: `podman image prune --all`

## External Database Support

The deployment utility supports connecting to an external PostgreSQL database instead of deploying a local database container. This allows for shared database infrastructure, managed database services, or dedicated database servers.

### Prerequisites

Before configuring external database support, ensure the following requirements are met:

#### Database Server Requirements
- PostgreSQL server accessible from the application server
- Required databases: `foreman`, `candlepin`, and `pulp`
- Database users with appropriate permissions for database creation and table management
- Network connectivity on the configured database port (default: 5432)

### External Database Configuration Parameters

The external database configuration is managed entirely through `foremanctl` command line parameters:

#### Global Database Parameters
- `--database-mode`: Set to `external` for external database deployment
- `--database-host`: Database server hostname or IP address
- `--database-port`: Database server port (default: 5432)
- `--database-ssl-mode`: SSL connection mode
  - Options: `disable`, `allow`, `prefer`, `require`, `verify-ca`, `verify-full`
  - Default: `disable`
- `--database-ssl-ca`: Path to SSL CA certificate file (required for `verify-ca` and `verify-full` modes)

#### Per-Service Database Configuration
Each service (Foreman, Candlepin, Pulp) can be configured with separate database credentials:

**Foreman Database:**
- `--foreman-database-name`: Database name (default: `foreman`)
- `--foreman-database-user`: Database user (default: `foreman`)
- `--foreman-database-password`: Database password

**Candlepin Database:**
- `--candlepin-database-name`: Database name (default: `candlepin`)
- `--candlepin-database-user`: Database user (default: `candlepin`)
- `--candlepin-database-password`: Database password

**Pulp Database:**
- `--pulp-database-name`: Database name (default: `pulp`)
- `--pulp-database-user`: Database user (default: `pulp`)
- `--pulp-database-password`: Database password

### Configuration Workflow

#### 1. Database Server Preparation

```bash
CREATE USER "foreman" WITH PASSWORD 'Foreman_Password';
CREATE DATABASE foreman OWNER foreman;
CREATE USER "candlepin" WITH PASSWORD 'Candlepin_Password';
CREATE DATABASE candlepin OWNER candlepin;
CREATE USER "pulp" WITH PASSWORD 'Pulpcore_Password';
CREATE DATABASE pulpcore OWNER pulp;
```

#### 2. Basic External Database Deployment

For a basic external database setup with default settings:

```bash
./foremanctl deploy \
  --database-mode=external \
  --database-host=database.example.com \
  --foreman-database-password=secure_foreman_password \
  --candlepin-database-password=secure_candlepin_password \
  --pulp-database-password=secure_pulp_password
```

#### 3. Advanced External Database Deployment

For production deployments with custom credentials and SSL:

```bash
./foremanctl deploy \
  --database-mode=external \
  --database-host=database.example.com \
  --database-port=5432 \
  --database-ssl-mode=require \
  --database-ssl-ca=/etc/ssl/certs/ca-cert.pem \
  --foreman-database-user=foreman_prod \
  --foreman-database-password=secure_foreman_password \
  --candlepin-database-user=candlepin_prod \
  --candlepin-database-password=secure_candlepin_password \
  --pulp-database-user=pulp_prod \
  --pulp-database-password=secure_pulp_password
```

#### 4. SSL-Enabled External Database

For secure connections with certificate verification:

```bash
./foremanctl deploy \
  --database-mode=external \
  --database-host=database.example.com \
  --database-ssl-mode=verify-full \
  --database-ssl-ca=/path/to/ca-certificate.pem
  --foreman-database-password=secure_foreman_password \
  --candlepin-database-password=secure_candlepin_password \
  --pulp-database-password=secure_pulp_password
```

## External authentication support

The deployment utility supports setting up necessary services to allow leveraging kerberos for user authentication if the host machine is enrolled in a FreeIPA/IDM or Active Directory realm.

### Prerequisites

Before configuring external authentication support, ensure the following requirements are met:
- the host machine is enrolled in FreeIPA/IDM or Active Directory realm
- a keytab for the Kerberos service principal is available at the host machine

### External Database Configuration Parameters

The external authentication configuration is managed through `foremanctl` command line parameters:
- `--external-authentication`: Set to `ipa` to enable kerberos authentication in WebUI, set to `ipa_with_api` to enable kerberos authentication in WebUI, API and hammer CLI
- `--external-authentication-pam-server`: PAM service name to use when authenticating users, can be changed in case a specific FreeIPA/IDM HBAC service should be used (default: `foreman`)

If `hammer` feature is enabled and `--external-authentication` is set to `ipa_with_api`, `hammer` will be configured to use negotiate-based authentication.

## Deployment architecture

The primary way of deployment is to install `foremanctl` on a system and then let `foremanctl` deploy the various components on the same system.
As `foremanctl` is Ansible-based, this means that the ["control node"](https://docs.ansible.com/projects/ansible/latest/network/getting_started/basic_concepts.html#control-node) and the ["managed node"](https://docs.ansible.com/projects/ansible/latest/network/getting_started/basic_concepts.html#managed-nodes) are the same system (`localhost`).

To simplify the "install `foremanctl`" step, our test infrastructure uses different systems for the "control node" (the system the source code is cloned to) and the "target node" (the VM created by our development tooling).

There is a desire to allow deployments where a single `foremanctl` control node manages multiple managed nodes, but no code exists yet for this.

How those components talk to each other on the managed node — the shared `foreman-core-network` bridge, Apache unix sockets, and loopback publishes — is described in [Network Architecture](../architecture/network.md).
