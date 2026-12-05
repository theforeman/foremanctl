#!/usr/bin/python3

import os

import yaml
from ansible.module_utils.basic import AnsibleModule


def cast_database_mode(value):
    """Convert db_manage boolean to database_mode string."""
    if isinstance(value, bool):
        return 'internal' if value else 'external'
    return value


def map_tftp_feature(value):
    """Represent installer TFTP enablement in foremanctl's additive feature list."""
    if value is None:
        return None

    if isinstance(value, bool):
        return ['tftp'] if value else []

    raise ValueError(f"Invalid foreman_proxy::tftp value: {value!r}; expected a boolean")


def merge_features(result, features):
    """Add features to result['features'] without duplicating entries."""
    if not features:
        return

    existing_features = result.setdefault('features', [])
    for feature in features:
        if feature not in existing_features:
            existing_features.append(feature)


def map_provider_feature(flat_config, service, enabled_key, provider_key, feature_name, unmappable):
    """
    Derive a foremanctl feature from an installer provider setting, only when the
    matching service is not explicitly disabled. Providers without a foremanctl
    equivalent are recorded as unmappable so they still surface for manual review.
    """
    provider = flat_config.get((service, provider_key))
    if provider is None:
        return []

    if provider != 'infoblox':
        unmappable.append(f'{service}::{provider_key}')
        return []

    if flat_config.get((service, enabled_key)) is False:
        return []

    return [feature_name]


PARAMETER_MAP = {
    # Database configuration
    ('foreman', 'db_host'): 'database_host',
    ('foreman', 'db_port'): 'database_port',
    ('foreman', 'db_database'): 'foreman_database_name',
    ('foreman', 'db_username'): 'foreman_database_user',
    ('foreman', 'db_password'): 'foreman_database_password',
    ('foreman', 'db_manage'): ('database_mode', cast_database_mode),
    ('foreman', 'db_sslmode'): 'database_ssl_mode',
    ('foreman', 'db_root_cert'): 'database_ssl_ca',
    ('foreman', 'db_manage_rake'): 'IGNORE',  # Not needed in new format
    ('foreman_proxy_content', 'pulpcore_postgresql_user'): 'pulp_database_user',
    ('foreman_proxy_content', 'pulpcore_postgresql_password'): 'pulp_database_password',
    ('foreman_proxy_content', 'pulpcore_postgresql_db_name'): 'pulp_database_name',
    ('katello', 'candlepin_db_name'): 'candlepin_database_name',
    ('katello', 'candlepin_db_user'): 'candlepin_database_user',
    ('katello', 'candlepin_db_password'): 'candlepin_database_password',

    # Ignore pulpcore and candlepin specific DB connection data, this is now inherited from Foreman
    ('foreman_proxy_content', 'pulpcore_manage_postgresql'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_host'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_port'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_ssl'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_ssl_require'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_ssl_cert'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_ssl_key'): 'IGNORE',
    ('foreman_proxy_content', 'pulpcore_postgresql_ssl_root_ca'): 'IGNORE',
    ('katello', 'candlepin_db_host'): 'IGNORE',
    ('katello', 'candlepin_db_port'): 'IGNORE',
    ('katello', 'candlepin_db_ssl'): 'IGNORE',
    ('katello', 'candlepin_db_ssl_ca'): 'IGNORE',
    ('katello', 'candlepin_db_ssl_verify'): 'IGNORE',
    ('katello', 'candlepin_manage_db'): 'IGNORE',

    # Foreman configuration
    ('foreman', 'initial_admin_username'): 'foreman_initial_admin_username',
    ('foreman', 'initial_admin_password'): 'foreman_initial_admin_password',
    ('foreman', 'initial_organization'): 'foreman_initial_organization',
    ('foreman', 'initial_location'): 'foreman_initial_location',

    # Certificate paths are handled by the migrate_foreman_installer role
    ('foreman', 'server_ssl_cert'): 'IGNORE',
    ('foreman', 'server_ssl_key'): 'IGNORE',
    ('foreman', 'server_ssl_ca'): 'IGNORE',

    # TFTP
    ('foreman_proxy', 'tftp'): ('features', map_tftp_feature),
    ('foreman_proxy', 'tftp_root'): 'foreman_proxy_tftp_root',
    ('foreman_proxy', 'tftp_servername'): 'foreman_proxy_tftp_servername',
    ('foreman_proxy', 'tftp_managed'): 'IGNORE',

    # DHCP / DNS Infoblox providers
    ('foreman_proxy', 'dhcp_server'): 'foreman_proxy_dhcp_server',
    ('foreman_proxy', 'dhcp'): 'IGNORE',  # only used to gate the Infoblox DHCP feature, see apply_mappings
    ('foreman_proxy', 'dhcp_provider'): 'IGNORE',  # mapped to a feature in apply_mappings
    ('foreman_proxy', 'dns'): 'IGNORE',  # only used to gate the Infoblox DNS feature, see apply_mappings
    ('foreman_proxy', 'dns_provider'): 'IGNORE',  # mapped to a feature in apply_mappings
    ('foreman_proxy::plugin::dhcp::infoblox', 'username'): 'foreman_proxy_dhcp_infoblox_username',
    ('foreman_proxy::plugin::dhcp::infoblox', 'password'): 'foreman_proxy_dhcp_infoblox_password',
    ('foreman_proxy::plugin::dhcp::infoblox', 'dns_view'): 'foreman_proxy_dhcp_infoblox_dns_view',
    ('foreman_proxy::plugin::dhcp::infoblox', 'network_view'): 'foreman_proxy_dhcp_infoblox_network_view',
    ('foreman_proxy::plugin::dhcp::infoblox', 'record_type'): 'foreman_proxy_dhcp_infoblox_record_type',
    ('foreman_proxy::plugin::dhcp::infoblox', 'used_ips_search_type'): 'foreman_proxy_dhcp_infoblox_used_ips_search_type',
    ('foreman_proxy::plugin::dns::infoblox', 'dns_server'): 'foreman_proxy_dns_infoblox_dns_server',
    ('foreman_proxy::plugin::dns::infoblox', 'username'): 'foreman_proxy_dns_infoblox_username',
    ('foreman_proxy::plugin::dns::infoblox', 'password'): 'foreman_proxy_dns_infoblox_password',
    ('foreman_proxy::plugin::dns::infoblox', 'dns_view'): 'foreman_proxy_dns_infoblox_dns_view',

    # TODO: Add more mappings as discovered
}

IGNORE_PARAMS = {'IGNORE'}

LAST_SCENARIO_YAML = '/etc/foreman-installer/scenarios.d/last_scenario.yaml'


def load_scenario_data(scenario_file=LAST_SCENARIO_YAML):
    """Read scenario file and return the data"""
    with open(scenario_file, 'r') as f:
        try:
            scenario_data = yaml.safe_load(f)
            if scenario_data is None:
                raise ValueError(f"Scenario file {scenario_file} is empty")

            return scenario_data
        except yaml.YAMLError as e:
            raise ValueError(f"Invalid YAML in scenario file: {e}")


def resolve_answer_file_from_scenario(scenario_file=LAST_SCENARIO_YAML):
    """Extract answer file path from :answer_file: key in scenario_data."""
    scenario_data = load_scenario_data(scenario_file)

    answer_file = scenario_data.get(':answer_file')
    if not answer_file:
        raise ValueError("Scenario file does not contain :answer_file: key")

    return answer_file


def resolve_tuning_from_scenario(scenario_file=LAST_SCENARIO_YAML):
    """Find tuning fact in scenario data or return default"""
    scenario_data = load_scenario_data(scenario_file)

    return scenario_data.get(':facts', {}).get('tuning', 'default')


def resolve_flavor_from_scenario(scenario_file=LAST_SCENARIO_YAML):
    """Find the flavor based on the target of the last scenario link"""

    flavor = os.path.basename(os.readlink(scenario_file)).removesuffix('.yaml')

    return flavor


def load_answer_file(file_path):
    """Load and parse YAML answer file."""
    with open(file_path, 'r') as f:
        try:
            data = yaml.safe_load(f)
            if data is None:
                raise ValueError(f"Answer file {file_path} is empty")
            return data
        except yaml.YAMLError as e:
            raise ValueError(f"Invalid YAML in answer file: {e}")


def validate_answer_file(data, file_path):
    """
    Validate that the loaded YAML has the expected structure of a foreman-installer answer file.

    Expected structure: Top-level keys should be module names (strings) with nested dictionaries.
    Example: {'foreman': {'db_host': 'localhost'}, 'katello': {...}}
    """
    if not isinstance(data, dict):
        raise ValueError(
            f"Answer file {file_path} has invalid structure. "
            f"Expected a dictionary but got {type(data).__name__}"
        )

    if len(data) == 0:
        raise ValueError(f"Answer file {file_path} is empty (contains no configuration)")

    dict_values = sum(1 for v in data.values() if isinstance(v, dict))

    if dict_values == 0:
        raise ValueError(
            f"Answer file {file_path} does not appear to be a valid foreman-installer answer file. "
            f"Expected nested module configurations (e.g., 'foreman:', 'katello:') but found flat structure"
        )


def flatten_nested_dict(nested_dict, parent_key=''):
    """
    Flatten nested dictionary structure from foreman-installer format.

    Example:
        {'foreman': {'db_host': 'localhost'}}
    becomes:
        {('foreman', 'db_host'): 'localhost'}
    """
    items = []
    for key, value in nested_dict.items():
        if isinstance(value, dict):
            items.extend(flatten_nested_dict(value, key).items())
        else:
            if parent_key:
                items.append(((parent_key, key), value))
            else:
                items.append((key, value))
    return dict(items)


def apply_mappings(old_config, old_tuning='default', old_scenario='katello'):
    """
    Transform old config to new format using mapping table.

    Returns:
        dict: {
            'mapped': {new_param: value},
            'unmappable': [old_param_name, ...]
        }
    """
    flat_config = flatten_nested_dict(old_config)

    result = {}
    unmappable = []
    warnings = []

    for old_key, old_value in flat_config.items():
        if old_key in PARAMETER_MAP:
            mapping = PARAMETER_MAP[old_key]

            if mapping == 'IGNORE':
                continue

            if isinstance(mapping, tuple):
                new_key, transform_func = mapping
                new_value = transform_func(old_value)
            else:
                new_key = mapping
                new_value = old_value

            if new_value is not None:
                if new_key == 'features':
                    merge_features(result, new_value)
                else:
                    result[new_key] = new_value
        else:
            if old_value is not None:
                if isinstance(old_key, tuple):
                    param_name = '::'.join(old_key)
                else:
                    param_name = str(old_key)
                unmappable.append(param_name)

    merge_features(result, map_provider_feature(
        flat_config, 'foreman_proxy', 'dhcp', 'dhcp_provider', 'dhcp-infoblox', unmappable
    ))
    merge_features(result, map_provider_feature(
        flat_config, 'foreman_proxy', 'dns', 'dns_provider', 'dns-infoblox', unmappable
    ))

    if result.get('database_mode', 'internal') == 'internal':
        db_host = flat_config.get(('foreman', 'db_host'))
        if db_host in ('localhost', '127.0.0.1'):
            result.pop('database_host', None)

    if old_tuning != 'default':
        result['tuning'] = old_tuning

    result['flavor'] = old_scenario

    if flat_config.get(('foreman_proxy', 'tftp_managed')) is True:
        warnings.append(
            'foreman_proxy::tftp_managed has no foremanctl-managed service equivalent. '
            'Keep the existing TFTP service; foremanctl creates and configures its shared directory when enabled.'
        )

    if result.get('features') and 'tftp' in result['features']:
        if flat_config.get(('foreman_proxy', 'tftp_root')) is None:
            warnings.append(
                'No TFTP root was migrated. foremanctl defaults to /var/lib/tftpboot, '
                'which foremanctl creates and configures for the Smart Proxy when TFTP is enabled.'
            )
        if flat_config.get(('foreman_proxy', 'tftp_servername')) is None:
            warnings.append(
                'An empty TFTP server name was not migrated. Foreman uses the Smart Proxy hostname by default.'
            )

    return {
        'mapped': result,
        'unmappable': unmappable,
        'warnings': warnings,
    }


def run_module():
    module_args = dict(
        answer_file=dict(type='str', required=False, default=None),
    )

    result = dict(
        changed=False,
        mapped_count=0,
        unmappable_count=0,
        unmappable=[],
        warnings=[],
        mapped={},
    )

    module = AnsibleModule(
        argument_spec=module_args,
        supports_check_mode=True
    )

    try:
        answer_file = module.params.get('answer_file')
        if not answer_file:
            answer_file = resolve_answer_file_from_scenario()

        old_config = load_answer_file(answer_file)
        validate_answer_file(old_config, answer_file)

        old_tuning = resolve_tuning_from_scenario()

        old_scenario = resolve_flavor_from_scenario()

        migration_result = apply_mappings(old_config, old_tuning, old_scenario)

        result['mapped_count'] = len(migration_result['mapped'])
        result['unmappable_count'] = len(migration_result['unmappable'])
        result['unmappable'] = migration_result['unmappable']
        result['warnings'] = migration_result['warnings']
        result['mapped'] = migration_result['mapped']

        if migration_result['unmappable']:
            for param in migration_result['unmappable']:
                module.warn(f"Parameter '{param}' could not be mapped and will need manual review")

        module.exit_json(**result)

    except (FileNotFoundError, PermissionError, ValueError) as e:
        module.fail_json(msg=str(e), **result)
    except Exception as e:
        module.fail_json(msg=f"Unexpected error: {e}", **result)


def main():
    run_module()


if __name__ == '__main__':
    main()
