# IOP

IOP deploys the on-premise Insights services that provide advisor, vulnerability, and remediation capabilities integrated with Foreman.

## Enabling IOP

Add `iop` to `enabled_features` in your flavor configuration. IOP requires internal database mode (`database_mode: internal`).

The `iop` feature depends on `rh-cloud`, which installs the `foreman_rh_cloud` plugin into Foreman and `katello` as a transitive dependency.

## Architecture

IOP runs as a set of containerized services managed via podman quadlets on the shared `foreman-core-network` IPv4 bridge (`10.130.0.0/24` by default), alongside Foreman, Postgres, and other co-located services. Use `--container-network-ipv4-subnet` on `deploy` or `deploy-proxy` to select a different IPv4 subnet when needed; the bridge gateway is derived from it. On IPv6-capable hosts, IOP containers also join the optional `foreman-core-network-ipv6` bridge. See [Network Architecture](network.md) for the host/bridge split, IPv6 detection, unix sockets, and published ports.

The default subnet matches the former `iop-core-network`. The gateway's nginx resolver is configured to use the derived bridge gateway so it can resolve upstream service names after the subnet changes. The gateway is registered as a Foreman smart proxy at `https://iop-core-gateway:8443` (host publish remains `127.0.0.1:24443` for host-side tools and tests).

```mermaid
graph TB
    subgraph Host["Host System"]
        Apache["Apache httpd"]
        subgraph Frontends["Frontend Assets (/var/www/iop)"]
            InventoryFE[Inventory Frontend]
            AdvisorFE[Advisor Frontend]
            VulnFE[Vulnerability Frontend]
            ComplianceFE[Compliance Frontend]
        end

        VulnMeta["Vulnerability Metadata Downloader<br/>(systemd timer + path watcher)"]

        subgraph Network["foreman-core-network (10.130.0.0/24, optional IPv6 bridge)"]
            Foreman["Foreman<br/>(foreman_rh_cloud)"]
            PG[(PostgreSQL)]
            Kafka[Kafka]

            subgraph Core["Core Services"]
                Ingress[Ingress]
                Puptoo[Puptoo]
                Yuptoo[Yuptoo]
                Engine[Engine]
            end

            subgraph Gateway["Gateway (nginx)"]
                GatewayAPI["API gateway<br/>:8443"]
                GatewayRelay["Smart Proxy relay<br/>:9090"]
            end

            subgraph Services["Application Services"]
                Inventory["Inventory API<br/>:8081"]
                Advisor["Advisor API<br/>:8000"]
                Remediation["Remediation API<br/>:3000"]
                VMAAS["VMAAS<br/>(reposcan + webapp)"]
                Vuln["Vulnerability<br/>(8 containers)"]
            end
        end
    end

    Foreman -- "mTLS" --> GatewayAPI
    GatewayAPI --> Ingress & Inventory & Advisor & Remediation & Vuln & VMAAS
    VMAAS -- "Reposcan" --> GatewayRelay
    GatewayRelay -- "mTLS" --> Apache
    Apache --> Foreman
    Apache -- "Alias" --> Frontends

    Ingress --> Kafka
    Puptoo --> Kafka
    Yuptoo --> Kafka
    Engine --> Kafka

    Inventory --> Kafka
    Inventory --> PG
    Advisor --> Kafka
    Advisor --> Inventory
    Advisor -. "FDW" .-> PG
    Remediation --> Advisor
    Remediation --> Inventory
    VMAAS --> PG
    Vuln --> Kafka
    Vuln --> Inventory
    Vuln --> VMAAS
    Vuln -. "FDW" .-> PG
    VulnMeta -- "mTLS<br/>127.0.0.1:24443" --> GatewayAPI
```

### API Request Forwarding

The RH Cloud plugin resolves the caller's organization from the session or the `organization_id` query parameter, checks permissions, and forwards requests to the IoP gateway over mTLS. The selected organization's label becomes the Insights `org_id`. See [Selecting an Organization in the IoP handbook](https://vkrizan.github.io/foreman-iop-handbook/architecture/gateway.html#selecting-an-organization) for the request flow and organization identity details.

### Data Flow

The core pipeline processes host data through an event-driven architecture using Kafka as the message broker:

1. Foreman uploads host archives to the **Ingress** endpoint via the smart proxy relay (gateway)
2. Ingress validates the upload and publishes to `platform.upload.announce`
3. Report processor consumes the upload:
   a. **Puptoo** extracts system facts and publishes to `platform.inventory.host-ingress`
   b. **Yuptoo** processes yum/package data
4. **Inventory** consumes report processor events, creates or updates host records in the inventory database, and publishes to `platform.inventory.events`
5. **Engine** consumes inventory events, runs Insights rule evaluation against the host data, and publishes results to `platform.engine.results`
6. **Advisor** consumes engine results to generate recommendations
7. **Vulnerability** consumes inventory events and engine results, evaluates hosts against VMAAS advisory data

Key Kafka topics:

| Topic | Producer | Consumer |
|-------|----------|----------|
| `platform.upload.announce` | Ingress | Puptoo, Yuptoo |
| `platform.inventory.host-ingress` | Puptoo | Inventory |
| `platform.inventory.events` | Inventory | Engine, Vulnerability listener |
| `platform.engine.results` | Engine | Advisor, Vulnerability listener |
| `vulnerability.evaluator.recalc` | Vulnerability | Vulnerability evaluator-recalc |
| `vulnerability.evaluator.upload` | Vulnerability | Vulnerability evaluator-upload |
| `vulnerability.grouper.inventory.upload` | Vulnerability | Vulnerability grouper |
| `vulnerability.grouper.advisor.upload` | Vulnerability | Vulnerability grouper |

### Ingress Archive Storage

Ingress stores uploaded archives in the `iop-core-ingress-archives`
Podman named volume, mounted inside the container at
`/var/tmp/insights-archives`.

The named volume persists across Ingress container recreation and avoids
using a host bind mount for the archive path. A `tmpfiles.d` rule makes
archive contents eligible for cleanup after 24 hours.

### Services

| Service | Container(s) | Port | Description |
|---------|-------------|------|-------------|
| kafka | `iop-core-kafka` | 9092 (internal) | Message broker (KRaft mode, single-node) |
| ingress | `iop-core-ingress` | 8080 (internal) | Upload ingestion endpoint |
| puptoo | `iop-core-puptoo` | - | System facts processor |
| yuptoo | `iop-core-yuptoo` | - | Yum/package data processor |
| engine | `iop-core-engine` | - | Insights rules engine |
| gateway | `iop-core-gateway` | 127.0.0.1:24443 | nginx proxy, smart proxy relay to Foreman |
| inventory | `iop-core-host-inventory-migrate` (oneshot), `iop-core-host-inventory`, `iop-core-host-inventory-api`, `iop-core-host-inventory-cleanup` (timer) | 8081 (internal) | Host inventory with DB migration, MQ consumer, REST API, and periodic cleanup |
| advisor | `iop-service-advisor-backend-api`, `iop-service-advisor-backend-service` | 8000 (internal) | Advisor recommendations |
| remediation | `iop-service-remediations-api` | 3000 (internal) | Remediation playbook generation |
| vmaas | `iop-service-vmaas-reposcan`, `iop-service-vmaas-webapp-go` | - | Vulnerability metadata and advisory sync |
| vulnerability | 8 containers (see below) | 8443 (internal) | Vulnerability assessment pipeline |
| compliance | 6 containers (see below) | 8000 API, 8080 SSG | Compliance API, SSG content, inventory consumer, GoodJob worker, migrations, and periodic SSG import |

#### Vulnerability containers

| Container | Type | Description |
|-----------|------|-------------|
| `iop-service-vuln-dbupgrade` | oneshot | Database schema migration |
| `iop-service-vuln-manager` | service | Main API endpoint |
| `iop-service-vuln-taskomatic` | service | Periodic job scheduler for data synchronization and maintenance tasks |
| `iop-service-vuln-grouper` | service | Groups uploads from inventory and advisor Kafka topics |
| `iop-service-vuln-listener` | service | Listens on `platform.inventory.events` and `platform.engine.results` |
| `iop-service-vuln-evaluator-recalc` | service | Recalculates vulnerability scores |
| `iop-service-vuln-evaluator-upload` | service | Evaluates new uploads against VMAAS data |
| `iop-service-vuln-vmaas-sync` | timer (4h) | Periodic sync from VMAAS webapp |

#### Compliance containers

| Container | Type | Description |
|-----------|------|-------------|
| `iop-service-compliance-dbmigrate` | oneshot | Applies pending database migrations during deployment |
| `iop-service-compliance-backend` | service | Main Compliance API endpoint |
| `iop-service-compliance-ssg` | service | SSG content server |
| `iop-service-compliance-inventory-consumer` | service | Consumes inventory events |
| `iop-service-compliance-goodjob` | service | GoodJob background worker |
| `iop-service-compliance-import-ssg` | oneshot | Imports SSG datastreams and remediation playbooks during deployment after the SSG image is refreshed |

### Network

All IOP containers join `foreman-core-network` and reach Postgres at `postgresql:5432`. The gateway is published on host loopback as `127.0.0.1:24443` (container port `8443`) so it is not externally accessible; the Foreman container talks to it as `https://iop-core-gateway:8443`. The gateway relays to Foreman via `https://host.containers.internal` (Apache on the host). See [Network Architecture](network.md).

### Smart Proxy Registration

After the gateway is deployed, the `iop_core` Ansible role registers it as a Foreman smart proxy named `iop-gateway` using the `theforeman.foreman.smart_proxy` Ansible module. The Ansible role uses Foreman's OAuth consumer key and secret for this registration step.

The gateway's nginx relay configuration proxies requests to `https://host.containers.internal` (the host Foreman instance), setting the `Host` header to the instance's FQDN.

### Systemd Integration

Long-running IOP services are attached to `foreman.target`; one-shot jobs run during startup or deployment as appropriate.

Patterns used:

- **Init containers**: `Type=oneshot` with `RemainAfterExit=true`; dependent services declare ordering and dependencies as needed.
- **Long-running services**: `Restart=on-failure` with `WantedBy=default.target foreman.target`
- **Periodic tasks**: systemd timers with `Persistent=true` and `RandomizedDelaySec`

Timers:

| Timer | Interval | Purpose |
|-------|----------|---------|
| `iop-core-host-inventory-cleanup.timer` | 24h | Host access tags cleanup |
| `iop-service-vuln-vmaas-sync.timer` | 4h | Vulnerability data sync from VMAAS |
| `iop-vuln-metadata-download.timer` | 24h | Vulnerability metadata download (CPE, repo-to-CPE, CVE map) |

## Databases

IOP creates six PostgreSQL databases, all accessible to containers via the
`postgresql` container on `foreman-core-network` (`postgresql:5432`):

| Database | User |
|----------|------|
| `inventory_db` | `inventory_admin` |
| `advisor_db` | `advisor_user` |
| `remediations_db` | `remediations_user` |
| `vmaas_db` | `vmaas_admin` |
| `vulnerability_db` | `vulnerability_admin` |
| `compliance_db` | `compliance_admin` |

Passwords are auto-generated using Ansible's `password` lookup and stored as podman secrets.

### Foreign Data Wrappers

Advisor and vulnerability services use PostgreSQL foreign data wrappers (FDW) to query the inventory database directly, avoiding REST API overhead for bulk data access.

IOP app containers still connect as `postgresql:5432` on the bridge. FDW is different: Ansible sets up the foreign server from the host (`login_host: 127.0.0.1`, the published IPv4 port), and `CREATE SERVER` stores `host=127.0.0.1`, which Postgres interprets inside its own container so advisor/vuln stay on-box instead of hairpinning through the bridge. See [PostgreSQL from three vantage points](network.md#postgresql-from-three-vantage-points).

The reusable `iop_fdw` role sets up each FDW connection:

1. Enables the `postgres_fdw` extension on the consuming database
2. Creates a foreign server (`hbi_server`) pointing to the inventory database
3. Creates user mappings for both the service user and postgres
4. Imports the `inventory.hosts` view as a foreign table under an `inventory_source` schema
5. Creates a local `inventory.hosts` view pointing to the foreign table
6. Grants select permissions

The `inventory.hosts` view is created in the inventory database by the `iop_inventory` role. It maps HBI schema fields for use by consuming services.

```mermaid
graph LR
    subgraph inventory_db
        hbi_hosts["hbi.hosts"]
        inv_view["inventory.hosts (view)"]
        hbi_hosts --> inv_view
    end

    subgraph "advisor_db / vulnerability_db"
        foreign_table["inventory_source.hosts (foreign table)"]
        local_view["inventory.hosts (local view)"]
        foreign_table --> local_view
    end

    inv_view -- "FDW (hbi_server)" --> foreign_table
```

## Vulnerability Metadata Downloader

A non-containerized service that provides vulnerability metadata to the VMAAS reposcan. A single downloader (the `iop_vuln_metadata_downloader` role) fetches `cpe-dictionary.xml`, `repository-to-cpe.json`, and `cvemap.xml`. Managed by three systemd units:

- `iop-vuln-metadata-download.service` - oneshot download job
- `iop-vuln-metadata-download.timer` - runs every 24 hours
- `iop-vuln-metadata-download.path` - watches the manual files under `/var/lib/foreman/` (the default manual directory) for changes (air-gapped mode)

### Online mode

Downloads each file from `https://security.access.redhat.com/` and writes it under `/var/www/html/pub/iop/data/`. Each file is fetched conditionally (based on its current modification time), so unchanged files are not re-downloaded.

### Offline mode

`/var/lib/foreman` is the default manual directory; If a manual file exists on disk there (matching the target file's basename), the downloader uses it instead of fetching from the internet. The path watcher detects file changes and triggers the service automatically. This supports air-gapped deployments where the metadata is provided manually. `iop_vuln_metadata_downloader_manual_dir` controls both where the downloader looks for the file and what directory the systemd path unit watches — override it consistently, not just the file location.

### Reposync trigger

The reposync trigger is merged into the download script: after processing all files, it triggers a VMAAS reposync via `PUT https://localhost:24443/api/vmaas-reposcan/v1/sync` using client certificates **only if at least one file actually changed**. The trigger retries up to 5 times with exponential backoff.

## VEX Downloader

A non-containerized service that provides CSAF VEX (Vulnerability Exploitability eXchange) data to the vulnerability service, following the same pattern as the CVE Map Downloader. Managed by three systemd units:

- `iop-vex-download.service` - oneshot download job
- `iop-vex-download.timer` - runs every 24 hours
- `iop-vex-download.path` - watches `/var/lib/foreman/vex-latest.tar.zst` (the default manual directory) for changes (air-gapped mode)

### Online mode

Downloads the latest `vex-latest.tar.zst` archive (and its `.asc` signature) from `https://security.access.redhat.com/data/csaf/v2/vex/` and writes it to `/var/www/html/pub/iop/data/csaf/v2/vex/`.

### Offline mode

`/var/lib/foreman` is the default manual directory; if `vex-latest.tar.zst` exists there on disk, the downloader uses it instead of fetching from the internet. The path watcher detects file changes and triggers the service automatically. `iop_vex_downloader_manual_dir` controls both where the downloader looks for the file and what directory the systemd path unit watches — override it consistently, not just the file location.

## VMAAS-Katello Integration

VMAAS reposcan syncs its repository list from Katello (`SYNC_REPO_LIST_SOURCE=katello`) via the gateway at port 9090. VMAAS does not maintain its own repository list; it pulls from the content already managed by Katello.

The CVE map URL is served locally at `http://iop-core-gateway:9090/pub/iop/data/meta/v1/cvemap.xml`, provided by the vulnerability metadata downloader.

## Frontend Assets

Inventory, advisor, vulnerability, and compliance frontend assets are extracted from container images and served by Apache:

- Assets are deployed to `/var/www/iop/assets/apps/{inventory,advisor,vulnerability,compliance}`
- Apache serves them via `Alias` directives in `/etc/httpd/conf.d/05-foreman-ssl.d/`
- `ProxyPass ... !` prevents these paths from being proxied to Foreman
- Assets include gzip precompression support and 1-year cache headers

The extraction process for each frontend:

1. Pull image via quadlet image unit
2. Generate and recreate an image-backed source volume referencing the frontend `.image` unit
3. Mount the source volume and copy `/srv/dist/.` to the host asset path from Ansible
4. Unmount the source volume
5. Restore SELinux context and preserve ownership handling
6. Stop and remove the disposable source volume; keep the `.volume` definition installed
7. Configure Apache alias and caching

Frontend images are never started as application containers, and source volumes are always unmounted and removed after extraction. The `.image` unit remains the image source of truth, so `.image.d` overrides are honored on the next volume recreation.

### Content for Vulnerability Evaluation

IOP Vulnerability (VMaaS) requires content (metadata) from Red Hat Security to evaluate hosts.
This content needs to be refreshed periodically.
Two downloader roles fetch this metadata and publish it under `/var/www/html/pub`, where it is served over HTTP for the VMaaS reposcan container to consume.

| Role | Files | Published under `/var/www/html/pub/` | Reposync trigger | Default interval |
|------|-------|--------------------------------------|:----------------:|:----------------:|
| `iop_vuln_metadata_downloader` | `cpe-dictionary.xml`, `repository-to-cpe.json`, `cvemap.xml` | `iop/data/` | yes | `24h` |
| `iop_vex_downloader` | `vex-latest.tar.zst` (+ `.asc` signature) | `iop/data/csaf/v2/vex/` | no | `24h` |

Each role installs a download script under `/usr/local/bin/` and three systemd units sharing the same pattern.

The `iop_vuln_metadata_downloader` script triggers the reposync itself (via a merged `trigger_reposync` function) after the downloads, and only when at least one file changed — there is no separate `ExecStartPost` step.

#### Offline / disconnected installs

For disconnected installs, the metadata can be supplied manually by dropping the file into `/var/lib/foreman/` (or to location specified by `iop_vuln_metadata_downloader_manual_dir`).
The corresponding `*.path` systemd unit watcher triggers the downloader, which copies the file into the expected location.
As long as a manual file is present the downloader stays in offline mode and never attempts a network download.

| Manual file (default) | Consumed by |
|-----------------------|-------------|
| `/var/lib/foreman/cpe-dictionary.xml` | `iop_vuln_metadata_downloader` |
| `/var/lib/foreman/repository-to-cpe.json` | `iop_vuln_metadata_downloader` |
| `/var/lib/foreman/cvemap.xml` | `iop_vuln_metadata_downloader` |
| `/var/lib/foreman/vex-latest.tar.zst` | `iop_vex_downloader` |

## Configuration

### Foreman Connection

| Variable | Default | Description |
|----------|---------|-------------|
| `iop_core_foreman_url` | `https://{{ ansible_facts['fqdn'] }}` | Foreman server URL |
| `iop_core_foreman_admin_username` | `admin` | Foreman admin username |
| `iop_core_foreman_admin_password` | `changeme` | Foreman admin password |
| `iop_core_foreman_oauth_consumer_key` | from Foreman config | OAuth key for smart proxy registration |
| `iop_core_foreman_oauth_consumer_secret` | from Foreman config | OAuth secret for smart proxy registration |

### Certificates

Gateway and service certificates use the default foremanctl CA infrastructure at `/var/lib/foremanctl/certs/`:

| Certificate | Path |
|-------------|------|
| Gateway server cert | `certs/iop-core-gateway.crt` |
| Gateway server key | `private/iop-core-gateway.key` |
| Gateway client cert | `certs/iop-core-gateway-client.crt` |
| Gateway client key | `private/iop-core-gateway-client.key` |
| CA | `certs/ca.crt` |
| Vulnerability metadata downloader client cert | `certs/<fqdn>-client.crt` |
| Vulnerability metadata downloader client key | `private/<fqdn>-client.key` |
| VMAAS client CA | `certs/ca.crt` |

The gateway stores its certificates as 6 podman secrets mounted into the nginx container.

### Container Images

All IOP images default to `quay.io/iop/<service>:foreman-3.18`. Each role exposes `iop_<role>_container_image` and `iop_<role>_container_tag` variables to override.

Kafka uses `quay.io/strimzi/kafka:latest-kafka-4.2.0`.

The `pull-images` playbook pre-pulls all IOP images when the feature is enabled, before deployment begins.

### Engine Rule Packages

The engine loads Python rule packages listed in `iop_engine_packages`. A separate `iop_engine_extra_packages` list (default: `[]`) is available for downstream deployments to add packages that are not present in the community images:

```yaml
iop_engine_extra_packages:
  - "prodsec.rules"
  - "telemetry.rules.plugins"
```

The engine maps `console.redhat.com` to `127.0.0.1` via container `/etc/hosts` to prevent cloud lookups.

## Backup and Restore

When IOP is enabled, `foremanctl backup` includes dumps of all five IOP databases:

- `iop_advisor.dump`
- `iop_inventory.dump`
- `iop_remediation.dump`
- `iop_vmaas.dump`
- `iop_vulnerability.dump`
