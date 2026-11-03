# Installation Parameters

This document covers installation parameters as presented to users, and includes how the puppet-based `foreman-installer` parameters will map to new parameters.

## Design Principles

* Using a single parameter when there are multiple variables that should have the same value
* Aim for minimal configuration values for the user

## Mapping

Parameters are split into either mapped or unmapped groupings per category.

Mapped: Parameters the new installer will have and are mapped to a parameter from the `foreman-installer`.
Unmapped: Parameters from `foreman-installer` that appear in the official [foreman-documentation](https://github.com/theforeman/foreman-documentation) that are unmapped into the new installer.

### Foreman

These are parameters that are related to the install and operation of the Foreman server and plugins.

#### Database

There are multiple use cases from the users perspective that dictate what parameters need to be available for user input.

 * The user has deployed an external database and needs to specify connection details such as host and port.
 * The user wishes to manage passwords externally to the installer and needs to specify rather than use the default randomly generated password.
 * The user has deployed an external database configured with TLS and needs to specify the CA certificate.
 * The user has to customize the database name and user connecting to each of the databases.
 * The user is encountering database pool exhaustion errors and needs to tune the value.

##### Mapped

| Parameter | Description | foreman-installer Parameters |
| ----------| ----------- | ---------------------------- |
| `--database-mode` | Denotes if the database is internally or externally managed | `--foreman-db-manage`<br/> `--katello-candlepin-manage-db`<br/> `--foreman-proxy-content-pulpcore-manage-postgresql` |
| `--database-host` | Hostname application containers use to reach PostgreSQL (`postgresql` internal; remote host external) | `--foreman-db-host`<br/> `--katello-candlepin-db-host`<br/> `--foreman-proxy-content-pulpcore-postgresql-host` |
| `--database-port` | Port to connect to the database | `--foreman-db-port`<br/> `--katello-candlepin-db-port`<br/> `--foreman-proxy-content-pulpcore-postgresql-port` |
| `--database-ssl-mode` | SSL verification mode to use | `--foreman-db-sslmode` <br/> `--katello-candlepin-db-ssl-verify` <br/> `--katello-candlepin-db-ssl` <br/> `--foreman-proxy-content-pulpcore-postgresql-ssl`|
| `--database-ssl-ca` | Path to the database CA certificate | `--foreman-db-root-cert` <br/> `--katello-candlepin-db-ssl-ca` <br/> `--foreman-proxy-content-pulpcore-postgresql-ssl-root-ca` |
| `--foreman-database-name` | Name of the Foreman database | `--foreman-db-database` |
| `--foreman-database-user` | Owner of the Foreman database | `--foreman-db-username` |
| `--foreman-database-password` | Password for Foreman database | `--foreman-db-password` |
| `--foreman-database-pool` | Tunes the database pool for Foreman | `--foreman-db-pool` |
| `--candlepin-database-name` | Name of the Candlepin database | `--katello-candlepin-db-name` |
| `--candlepin-database-user` | Owner of the Candlepin database | `--katello-candlepin-db-user` |
| `--candlepin-database-password` | Password for Candlepin database | `--katello-candlepin-db-password` |
| `--pulp-database-name` | Name of the Pulp database | `--foreman-proxy-content-pulpcore-postgresql-db-name` |
| `--pulp-database-user` | Owner of the Pulp database | `--foreman-proxy-content-pulpcore-postgresql-user` |
| `--pulp-database-password` | Password for Pulp database | `--foreman-proxy-content-pulpcore-postgresql-password` |
| `--initial-admin-username` | Initial username for the admin user | `--foreman-initial-admin-username` |
| `--initial-admin-password` | Initial password for the admin user | `--foreman-initial-admin-password` |
| `--initial-organization` | Name of an initial organization | `--foreman-initial-organization` |
| `--initial-location` | Name of an initial location | `--foreman-initial-location` |
| `--foreman-puma-workers` | Number of workers for Puma | `--foreman-foreman-service-puma-workers` |
| `--pulp-worker-count` | Number of pulp workers | `--foreman-proxy-content-pulpcore-worker-count` |
| `--tuning` | Sets the tuning profile | `--tuning` |
| `--air-gapped` | Enables air-gapped deployment using preloaded container images. |
| `--content-import-path` | Extra file path that Pulp can use for content imports | `--foreman-proxy-content-pulpcore-additional-import-paths` |
| `--content-export-path` | Extra file path that Pulp can use for content exports | |
| `--external-authentication={ipa,ipa_with_api}` | Enable configuration for external authentication via IPA for web UI (or webUI and API for `ipa_with_api`), expects the target machine to [be enrolled into FreeIPA/IDM](https://docs.theforeman.org/3.16/Configuring_User_Authentication/index-katello.html#enrolling-foreman-server-in-freeipa-domain) | `--foreman-ipa-authentication`<br/> `--foreman-ipa-authentication-api` |
| `--external-authentication-pam-service` | PAM service used for host-based access control in IPA | `--foreman-pam-service` |
| `--foreman-trusted-proxy` | Add an IPv4/IPv6 address or CIDR that Foreman trusts for `X-Forwarded-For` (for example a Foreman Proxy or load balancer in front of Foreman). Invalid hostnames and malformed values are rejected at the CLI. May be specified multiple times; values are persisted in `parameters.yaml`. Localhost ranges (`127.0.0.0/8` and `::1`) are always included in Foreman settings and are not controlled by this flag. Example: `--foreman-trusted-proxy 10.10.10.20`. | `--foreman-trusted-proxies` |
| `--foreman-trusted-proxy-remove` | Remove an IPv4/IPv6 address or CIDR from the persisted trusted proxy list (same format as `--foreman-trusted-proxy`). May be specified multiple times. Does not remove the localhost ranges `127.0.0.0/8` and `::1`. | |
| `--reset-foreman-trusted-proxy` | Clear the entire persisted trusted proxy list for this deployment (Obsah reset flag; hidden from the main option list—see `foremanctl deploy --help` epilog). Use with repeated `--foreman-trusted-proxy` to replace the list, for example: `foremanctl deploy --reset-foreman-trusted-proxy --foreman-trusted-proxy 10.0.0.1 --foreman-trusted-proxy 10.0.0.2`. | |

#### Certs

##### New

| Parameter | Description |
| ----------| ----------- |
| `--certificate-source={default,custom_server}` | Defines from where certificates are coming from, whether foremanctl generates its own CA/server certificates (`default`) or a custom server certificate is supplied (`custom_server`). |
| `--certificate-ca-validity-days` | Lifetime of the generated CA certificate, in days. |
| `--certificate-validity-days` | Lifetime of the generated server and client certificates, in days. |
| `--certificate-renew` | Regenerate server and client certificates previously generated by foremanctl. Does not regenerate the CA. |
| `--certificate-ca-renew` | Regenerate the CA certificate. Does not apply to custom certificates. |
##### Mapped

| Parameter | Description | foreman-installer Parameter |
| ----------| ----------- | --------------------------- |
| `--server-alias` (on `deploy`) | Allows defining additional DNS names (SANs) for the main server's certificate and permitted_hosts in foreman-proxy | --certs-cname |
| `--proxy-alias` (on `auth-bundle`) | Allows defining additional DNS names (SANs) for a secondary system's certificate, e.g. a load-balanced proxy | --foreman-proxy-cname |
| `--certificate-server-certificate` | Path to a custom server certificate to use instead of the auto-generated one. Requires `--certificate-source=custom_server` on `deploy`. | `--certs-server-cert` |
| `--certificate-server-key` | Path to the private key for the custom server certificate. | `--certs-server-key` |
| `--certificate-server-ca-certificate` (on `deploy`) | Path to the CA certificate that signed the custom server certificate. | `--certs-server-ca-cert` |

##### New

| Parameter | Description |
| ----------| ----------- |
| `--add-certificate-algorithm` | Key algorithm of the generated certificates. Accepted values: `RSA`, `ECC` & `ML-DSA-87`. Defaults to `RSA`. Only one algorithm is supported at a time. |
| `--remove-certificate-algorithm` | Remove an algorithm from the persisted certificate algorithm list. Accepted values: `RSA`, `ECC` & `ML-DSA-87`. |
| `--certificate-algorithm-rsa-size` | Key size of the generated certificates. Only applies to RSA. Defaults to `4096`. |
| `--certificate-algorithm-ecc-curve` | Elliptic curve of the generated certificates. Only applies to ECC. Defaults to `secp384r1`. |

##### Unmapped

| foreman-installer Parameter | Description | Reason |
| --------------------------- | ----------- | ------ |

#### Logging

##### New

| Parameter | Description |
| ----------| ----------- |
| `--log-level` | Default log level for all services, unless overridden by the service-specific parameters. Accepted values: `debug`, `info`, `warn`, `error`, `fatal`. Defaults to `info`. |
| `--valkey-log-level` | Log level for Valkey. Uses Valkey's native levels. Overrides `--log-level`. Accepted values: `debug`, `verbose`, `notice`, `warning` & `nothing`. Defaults to `notice`. |
| `--pulp-log-level` | Log level for Pulp. Overrides `--log-level` for Pulp only. Accepted values: `debug`, `info`, `warning`, `error` & `critical` |

##### Mapped

| Parameter | Description | foreman-installer Parameters |
| ----------| ----------- | ---------------------------- |
| `--foreman-log-level` | Log level for Foreman. Overrides `--log-level` for Foreman only. | `--foreman-logging-level` |
| `--foreman-proxy-log-level` | Log level for Foreman Proxy. Overrides `--log-level` for Foreman Proxy only. | `--foreman-proxy-log-level` |

##### Unmapped

| foreman-installer Parameter | Description | Reason |
| --------------------------- | ----------- | ------ |
| `--foreman-loggers` | Enable or disable specific loggers, e.g. {"sql" => true} | No longer supported |
| `--foreman-logging-layout` | Logging layout of the Foreman application | No longer supported |
| `--foreman-logging-type` | Logging type of the Foreman application | No longer supported |
| `--foreman-proxy-log` | Foreman proxy log file | No longer supported |

#### Undetermined

| foreman-installer Parameter | Description | Module | Puppet Parameter | Keep |
| ------------------- | ----------- | ------ | ---------------- |-------------------|
| `--foreman-foreman-service-puma-threads-min` | | foreman | foreman_service_puma_threads_min | `--foreman-puma-threads-min` |
| `--foreman-foreman-service-puma-threads-max` | | foreman | foreman_service_puma_threads_max | `--foreman-puma-threads-max` |
| `--foreman-dynflow-worker-instances` | | foreman | dynflow_worker_instances |
| `--foreman-dynflow-worker-concurrency` | | foreman | dynflow_worker_concurrency |
| `--foreman-plugin-tasks-cron-line` | | foreman::plugin::tasks | cron_line |
| `--foreman-plugin-tasks-automatic-cleanup` | | foreman::plugin::tasks | automatic_cleanup |
| `--foreman-keycloak` | | |
| `--foreman-keycloak-app-name` | | |
| `--foreman-keycloak-realm` | | |
| `--foreman-oauth-map-users` | | |
| `--foreman-plugin-remote-execution-cockpit-ensure` | | |
| `--foreman-telemetry-prometheus-enabled` | | |


## Network

| Parameter | Description |
| ----------| ----------- |
| `--container-network-ipv4-subnet` | IPv4 CIDR for the internal `foreman-core-network` Podman bridge. Defaults to `10.130.0.0/24`. Change it if that subnet overlaps with an existing host network or route. The bridge gateway is derived as the first usable address, and the IOP gateway's nginx resolver follows it. Only effective on the initial deploy; changing it on an already-deployed system is not supported and fails cleanly. Available on `deploy` and `deploy-proxy`. |
| `--container-network-ipv6-subnet` | IPv6 CIDR for the internal `foreman-core-network-ipv6` Podman bridge, used only on IPv6-capable hosts. Defaults to `fd00:10:130::/64`. Change it if that subnet overlaps with an existing host network or route. The bridge gateway is derived as the first usable address. Only effective on the initial deploy; changing it on an already-deployed system is not supported and fails cleanly. Available on `deploy` and `deploy-proxy`. |

## Smart Proxy

### New

| Parameter | Description |
| ----------| ----------- |
| `--tftp-pxelinux` | Flag. When present, install PXELinux bootloader files into `--tftp-root`. Disabled by default. Existing files are never overwritten. |
| `--tftp-grub2` | Flag. Enable installing GRUB2 EFI bootloader and shim files into `--tftp-root`. Enabled by default. Existing files are never overwritten. |
| `--no-tftp-grub2` | Flag. Disable installing GRUB2 EFI bootloader and shim files. |
| `--tftp-force-refresh` | Flag. When present, overwrite existing PXELinux/GRUB2 bootloader files in `--tftp-root` with the versions from the Smart Proxy image. |
| `--add-feature dhcp` | Enable the DHCP feature on Smart Proxy |
| `--foreman-proxy-dhcp-kea-url` | Kea DHCP HTTP API URL (e.g., `http://kea.example.com`) |
| `--foreman-proxy-dhcp-kea-username` | HTTP Basic Auth username for the Kea API |
| `--foreman-proxy-dhcp-kea-password` | HTTP Basic Auth password for the Kea API |
| `--foreman-proxy-dhcp-kea-verify-ssl` | Verify SSL certificates when connecting to Kea. Defaults to `true`. |
| `--foreman-proxy-dhcp-kea-http-timeout` | HTTP connect/read timeout for Kea API requests, in seconds. Defaults to `5`. |
| `--foreman-proxy-dhcp-kea-ca-certificate` | Path to a CA certificate to trust when connecting to the Kea API over HTTPS, for Kea API endpoints signed by a private/internal CA. |
| `--foreman-proxy-dhcp-subnets` | Restrict DHCP management to specific subnets (CIDR format) |

### Mapped

| Parameter | Description | foreman-installer Parameters |
| --------- | ----------- | ---------------------------- |
| `--foreman-fqdn` | FQDN of the Foreman server this proxy connects to | `--foreman-proxy-foreman-base-url` |
| `--auth-bundle` | Path to the auth bundle tar file (generated by `foremanctl auth-bundle`) to be used by proxy | `--certs-tar-file` |
| `--container-gateway-database-max-connections` | Maximum number of database connections for the container gateway. Defaults to `30`. Applies when the `container-gateway` feature is enabled. | `--foreman-proxy-content-container-gateway-database-max-connections` |
| `--container-gateway-database-pool-timeout` | Time in seconds to wait for a database connection from the container gateway pool. Defaults to `30`. Applies when the `container-gateway` feature is enabled. | `--foreman-proxy-content-container-gateway-database-pool-timeout` |
| `--add-feature bmc` | Enable BMC feature | `--foreman-proxy-bmc` |
| `--add-feature content/ostree` | Enable OSTree content type | `--foreman-proxy-content-enable-ostree` |
| `--bmc-ipmi-implementation` | IPMI implementation to use for BMC | `--foreman-proxy-bmc-default-provider` |
| `--bmc-redfish-verify-ssl` | Verify SSL certificates for Redfish BMC connections | `--foreman-proxy-bmc-redfish-verify-ssl` |
| `--add-feature templates` | Enable Templates feature on Smart Proxy | `--foreman-proxy-templates` |
| `--templates-url` | URL that hosts will use to contact the proxy for provisioning templates | `--foreman-proxy-template-url` |
| `--add-feature registration` | Enable Registration feature | `--foreman-proxy-registration` |
| `--registration-url` | URL that hosts use to reach the registration endpoint | `--foreman-proxy-registration-url` |
| `--add-feature tftp` | Enable the Smart Proxy TFTP integration. Requires `foreman-proxy` and an independently managed TFTP server. Foremanctl creates the directory if needed and configures Smart Proxy access. See the [TFTP integration guide](tftp.md). | `--foreman-proxy-tftp` |
| `--tftp-root` | Absolute directory on the host running the Smart Proxy. Defaults to `/var/lib/tftpboot`. Foremanctl creates it if missing and configures ownership and permissions for Smart Proxy. | `--foreman-proxy-tftp-root` |
| `--tftp-servername` | TFTP server hostname or IP address that booting clients can reach. An IP address avoids depending on client DNS. Defaults to the Smart Proxy hostname if not specified. | `--foreman-proxy-tftp-servername` |
| `--add-feature dns` | Enable DNS feature | `--foreman-proxy-dns` |
| `--dns-provider` | Select DNS provider (`nsupdate`, `infoblox`) | `--foreman-proxy-dns-provider` |
| `--dns-server` | Configure the target DNS server | `--foreman-proxy-dns-server` |
| `--dns-nsupdate-keyfile` | Configure the key for the target DNS server | `--foreman-proxy-keyfile` |
| `--add-feature dhcp` | Enable DHCP feature | `--foreman-proxy-dhcp` |
| `--dhcp-provider` | Select DHCP provider (`kea`, `infoblox`) | `--foreman-proxy-dhcp-provider` |
| `--dhcp-server` | Hostname or IPv4 address (not a URL) of the DHCP server to manage. Required with `--dhcp-provider infoblox`, where it is the Infoblox grid master | `--foreman-proxy-dhcp-server` |
| `--foreman-proxy-dhcp-infoblox-username` | Infoblox username for DHCP management | `--foreman-proxy-plugin-dhcp-infoblox-username` |
| `--foreman-proxy-dhcp-infoblox-password` | Infoblox password for DHCP management. Persisted in plain text in the foremanctl parameters file, like other persisted passwords | `--foreman-proxy-plugin-dhcp-infoblox-password` |
| `--foreman-proxy-dhcp-infoblox-dns-view` | Infoblox DNS view to use for DHCP-managed records | `--foreman-proxy-plugin-dhcp-infoblox-dns-view` |
| `--foreman-proxy-dhcp-infoblox-network-view` | Infoblox network view to use for DHCP | `--foreman-proxy-plugin-dhcp-infoblox-network-view` |
| `--foreman-proxy-dhcp-infoblox-record-type` | Infoblox record type to create for DHCP leases (`fixedaddress`, `host`). `host` cannot be combined with `--dns-provider infoblox` | `--foreman-proxy-plugin-dhcp-infoblox-record-type` |
| `--foreman-proxy-dhcp-infoblox-used-ips-search-type` | Search type Infoblox uses to determine used IPs (`record_type`, `used`) | `--foreman-proxy-plugin-dhcp-infoblox-used-ips-search-type` |
| `--foreman-proxy-dns-infoblox-username` | Infoblox username for DNS management | `--foreman-proxy-plugin-dns-infoblox-username` |
| `--foreman-proxy-dns-infoblox-password` | Infoblox password for DNS management. Persisted in plain text in the foremanctl parameters file, like other persisted passwords | `--foreman-proxy-plugin-dns-infoblox-password` |
| `--foreman-proxy-dns-infoblox-dns-view` | Infoblox DNS view to use | `--foreman-proxy-plugin-dns-infoblox-dns-view` |
| `--foreman-proxy-dns-infoblox-dns-server` | Hostname or IPv4 address (not a URL) of the Infoblox grid DNS server | `--foreman-proxy-plugin-dns-infoblox-dns-server` |

### Unmapped

| foreman-installer Parameter | Description | Reason |
| --------------------------- | ----------- | ------ |
| `--foreman-proxy-oauth-consumer-key` | OAuth consumer key for Smart Proxy | Not required(Managed automatically via auth bundle) |
| `--foreman-proxy-oauth-consumer-secret` | OAuth consumer secret for Smart Proxy | Not required(Managed automatically via auth bundle) |
| `--foreman-proxy-templates-listen-on` | Templates proxy to listen on https, http, or both | No longer supported |
| `--foreman-proxy-tftp-managed` | Manage the TFTP daemon | TFTP daemon management is unsupported; keep the existing service independently managed |
| `--foreman-proxy-dns-managed` | Installer managed DNS | not supported |
| `--foreman-proxy-dhcp` | Enables DHCP feature in smart-proxy | Superseded by `--add-feature dhcp` |

### Undetermined

| Installer Parameter | Description | Module | Puppet Parameter |
| ------------------- | ----------- | ------ | ---------------- |
| `--foreman-proxy-fqdn` | FQDN of the foreman proxy | foreman_proxy | fqdn |
| `--foreman-proxy-register-in-foreman` | | foreman_proxy | register_in_foreman |
| `--foreman-proxy-trusted-hosts` | | foreman_proxy | trusted_hosts |
| `--foreman-proxy-dhcp-key-name` | | foreman_proxy | dhcp_key_name |
| `--foreman-proxy-dhcp-key-secret` | | foreman_proxy | dhcp_key_secret |
| `--foreman-proxy-dhcp-ipxefilename` | | foreman_proxy | dhcp_ipxefilename |
| `--foreman-proxy-dhcp-ipxe-bootstrap` | | foreman_proxy | dhcp_ipxe_bootstrap |
| `--foreman-proxy-libvirt-network` | | foreman_proxy | libvirt_network |
| `--foreman-proxy-libvirt-url` | | foreman_proxy | libvirt_url |
| `--foreman-proxy-plugin-dns-powerdns-rest-api-key` | | foreman_proxy::plugin::dns_powerdns | rest_api_key |
| `--foreman-proxy-plugin-dns-powerdns-rest-url` | | foreman_proxy::plugin::dns_powerdns | rest_url |
| `--foreman-proxy-plugin-dns-route53-aws-access-key` | | foreman_proxy::plugin::dns_route53 | aws_access_key |
| `--foreman-proxy-plugin-dns-route53-aws-secret-key` | | foreman_proxy::plugin::dns_route53 | aws_secret_key |
| `--foreman-proxy-httpboot` | | foreman_proxy | httpboot |
| `--foreman-proxy-plugin-dhcp-remote-isc-dhcp-config` | | foreman_proxy::plugin::dhcp_remote_isc | config |
| `--foreman-proxy-plugin-dhcp-remote-isc-dhcp-leases` | | foreman_proxy::plugin::dhcp_remote_isc | dhcp_config |
| `--foreman-proxy-plugin-dhcp-remote-isc-key-name` | | foreman_proxy::plugin::dhcp_remote_isc | key_name |
| `--foreman-proxy-plugin-dhcp-remote-isc-key-secret` | | foreman_proxy::plugin::dhcp_remote_isc | key_secret |
| `--foreman-proxy-plugin-dhcp-remote-isc-omapi-port` | | foreman_proxy::plugin::dhcp_remote_isc | omapi_port |
| `--foreman-proxy-plugin-remote-execution-script-mqtt-rate-limit` | | foreman_proxy::plugin::remote_execution_script | mqtt_rate_limit |
| `--foreman-proxy-plugin-remote-execution-script-mqtt-resend-interval` | | foreman_proxy::plugin::remote_execution_script | mqtt_resend_interval |
| `--foreman-proxy-plugin-remote-execution-script-mqtt-ttl` | | foreman_proxy::plugin::remote_execution_script | ttl |
| `--foreman-proxy-plugin-remote-execution-script-remote-working-dir` | | foreman_proxy::plugin::remote_execution_script | remote_working_dir |
| `--foreman-proxy-puppet` | | foreman_proxy | puppet |
| `--foreman-proxy-puppetca` | | foreman_proxy | puppetca |
| `--foreman-proxy-plugin-remote-execution-script-mode` | | foreman_proxy::plugin::remote_execution_script | mode |
| `--foreman-proxy-plugin-openscap-ansible-module` | | foreman_proxy::plugin::openscap | ansible_module |
| `--foreman-proxy-plugin-openscap-puppet-module` | | foreman_proxy::plugin::openscap | puppet_module |
| `--foreman-proxy-http` | | | |
| `--foreman-proxy-plugin-ansible-working-dir` | | | |
| `--foreman-proxy-plugin-discovery-install-images` | | | |
| `--foreman-proxy-plugin-discovery-source-url` | | | |
| `--foreman-proxy-plugin-remote-execution-script-cockpit-integration` | | | |
| `--foreman-proxy-plugin-remote-execution-script-ssh-kerberos-auth` | | | |
| `--foreman-proxy-realm` | | | |
| `--foreman-proxy-realm-keytab` | | | |
| `--foreman-proxy-realm-principal` | | | |
| `--foreman-proxy-realm-provider` | | | |
| `--puppet-server` | | puppet | server |
| `--puppet-server-ca` | | puppet | server_ca |
| `--puppet-dns-alt-names` | | puppet | dns_alt_names |
| `--puppet-ca-server` | | puppet | ca_server |
