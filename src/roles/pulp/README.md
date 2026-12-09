Pulp Role
=========

Deploys and manages [Pulp](https://pulpproject.org/) as Podman quadlets.

Variables
---------
- `pulp_container_image`: Container image to use for Pulp (default: `quay.io/foreman/pulp`)
- `pulp_container_tag`: Container image tag (default: `"3.73"`)
- `pulp_registry_auth_file`: Path to the registry authentication file (default: `/etc/foreman/registry-auth.json`)
- `pulp_worker_count`: Number of Pulp workers (default: min of 8 or CPU count)
- `pulp_quadlet_dir`: Directory for Pulp Quadlets (default: `/etc/containers/systemd`)
- `pulp_default_content_checksums`: Checksum baseline for a fresh installation or explicit reset (default: `[sha1, sha224, sha256, sha384, sha512]`)
- `pulp_content_checksums_reset`: Start from the default checksum list instead of the existing Quadlet for this run (default: `false`)
- `pulp_content_checksums_to_add`: Checksum algorithms to enable for this run (default: `[]`)
- `pulp_content_checksums_to_remove`: Checksum algorithms to disable for this run (default: `[]`)
- `pulp_allowed_content_checksums`: Resolved allowlist, populated by the role from the API Quadlet and this run's changes. Supported values: `md5`, `sha1`, `sha224`, `sha256`, `sha384`, `sha512`; `sha256` is required.
- `pulp_content_origin`: URL for the Pulp content service (default: `http://{{ fqdn }}:24816`)
- `pulp_pulp_url`: URL for the Pulp API service (default: `http://{{ fqdn }}:24817`)
- `pulp_volumes`: Volume mounts for Pulp containers (default: `/var/lib/pulp:/var/lib/pulp`)
- `pulp_enable_analytics`: Enable Pulp analytics (default: `false`)
- `pulp_import_paths`: Paths Pulp can use for content imports (default: `[/var/lib/pulp/sync_imports, /var/lib/pulp/imports]`)
- `pulp_export_paths`: Paths Pulp can use for content exports (default: `[/var/lib/pulp/exports]`)
- `pulp_plugins`: Additional Pulp plugins to enable (default: `[pulp_container, pulp_rpm]`)
- `pulp_database_name`: Name of the Pulp database (default: `pulp`)
- `pulp_database_user`: Database user (default: `pulp`)
- `pulp_database_host`: Database host (default: `postgresql` on `foreman-core-network`; overridden by `database_host` in deploy playbooks)
- `pulp_database_port`: Database port (default: `5432`)
- `pulp_database_password`: Database password (required, no default)
- `pulp_database_ssl_mode`: Database SSL mode (default: `disabled`)
- `pulp_database_ssl_ca`: Path to the database SSL CA certificate on the control node (default: empty)

Usage Inside foremanctl
-----------------------
When used as part of `foremanctl`, the variables are setup as the following
- `pulp_worker_count`: `--pulp-worker-count`
- `pulp_content_checksums_reset`: `--reset-pulp-allowed-content-checksums` (not persisted)
- `pulp_content_checksums_to_add`: `--add-pulp-allowed-content-checksum` (may be specified multiple times; not persisted)
- `pulp_content_checksums_to_remove`: `--remove-pulp-allowed-content-checksum` (may be specified multiple times; not persisted)
- `pulp_log_level`: `--pulp-log-level`
- `pulp_import_paths`: `--content-import-path` (may be specified multiple times)
- `pulp_export_paths`: `--content-export-path` (may be specified multiple times)

For example, enable MD5 and disable SHA1 without changing other algorithms:

```console
foremanctl deploy --add-pulp-allowed-content-checksum md5 --remove-pulp-allowed-content-checksum sha1
```

Both options are also available on `deploy-proxy`. They are operations for the
current run, not lists to replay on subsequent deployments. An algorithm can be
re-enabled with the add option after an earlier removal, and vice versa.

Before changing any Pulp containers, the role reads `PULP_ALLOWED_CONTENT_CHECKSUMS`
from the existing API Quadlet under `pulp_quadlet_dir`. This definition is the
baseline even when the API container is stopped or deleted. With no checksum
options, the configured list is preserved. Without an explicit reset, the role
uses `pulp_default_content_checksums` only when no API, content, or worker
template Quadlets exist.

Use `--reset-pulp-allowed-content-checksums` to intentionally start from the
default list without reading the previous configuration. This restores SHA1
and excludes MD5 from the baseline. Add/remove requests are applied afterward:

```console
foremanctl deploy --reset-pulp-allowed-content-checksums --remove-pulp-allowed-content-checksum sha1
```

Reset is available on both `deploy` and `deploy-proxy` and is not persisted or
replayed on later deployments.

The resulting list is supplied through `pulp_settings_env` to the API, content,
and worker Quadlets, using their existing restart handlers. Keep these Quadlet
files when recreating containers; the checksum configuration is stored there,
not in Obsah's `parameters.yaml`. Persisted `pulp_allowed_content_checksums`
values from the earlier CSV interface are no longer exposed through metadata
and are not passed to Ansible.

An unreadable or malformed API Quadlet, or a missing API Quadlet when other Pulp
Quadlets exist, causes deployment to fail unless reset is explicitly requested.
Reset can therefore recover an indeterminate checksum configuration, but it
does not bypass validation: removing `sha256` or adding and removing the same
algorithm in one run is still rejected.
