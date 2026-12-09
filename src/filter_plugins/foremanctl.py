from __future__ import absolute_import
from __future__ import division
from __future__ import print_function

__metaclass__ = type

import ipaddress
import os
import pathlib
import shlex

import yaml

BASE_FEATURES = ['hammer', 'foreman-proxy', 'foreman']

_SRC_ROOT = pathlib.Path(__file__).parent.parent
features_yaml = _SRC_ROOT / 'features.yaml'
with features_yaml.open() as features_file:
    FEATURE_MAP = yaml.safe_load(features_file)

# load additional feature files under features.d
_features_d = _SRC_ROOT / 'features.d'
if _features_d.is_dir():
    for _overlay in sorted(_features_d.glob('*.yaml')):
        with _overlay.open() as _overlay_file:
            _extra = yaml.safe_load(_overlay_file) or {}
        FEATURE_MAP.update(_extra)


def compact_list(items):
    return [item for item in items if item is not None]


def network_gateway(subnet, ip_version=4):
    """Return the first usable host address of an IPv4/IPv6 network."""
    network = ipaddress.ip_network(subnet, strict=False)
    if network.version != ip_version:
        raise ValueError(f'{subnet} is not an IPv{ip_version} network')
    if network.num_addresses < 2:
        raise ValueError(f'{subnet} has no usable gateway address')
    return str(network[1])


def quadlet_environment(content, name):
    """Read a literal [Container] Environment value from a managed Quadlet."""
    section = None
    value = None
    continued_line = ''
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(('#', ';')):
            continue
        if line.endswith('\\'):
            continued_line += line[:-1] + ' '
            continue
        line = continued_line + line
        continued_line = ''
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1]
            continue
        if section != 'Container':
            continue
        key, separator, assignments = line.partition('=')
        if key.strip() != 'Environment' or not separator:
            continue
        if not assignments.strip():
            value = None
        # containers.podman's Quadlet writer uses shlex.quote for assignments.
        try:
            environment = shlex.split(assignments)
        except ValueError as exc:
            raise ValueError('Cannot parse Environment assignments in the existing Pulp Quadlet') from exc
        for assignment in environment:
            variable, separator, variable_value = assignment.partition('=')
            if not separator:
                raise ValueError('Invalid Environment assignment in the existing Pulp Quadlet')
            if variable == name:
                value = variable_value
    if continued_line:
        raise ValueError('Unfinished continuation in the existing Pulp Quadlet')
    if value is None:
        raise ValueError(f'{name} is missing from the existing Pulp Quadlet; refusing to reset its configuration')
    return value


def update_pulp_content_checksums(current, additions, removals):
    """Apply this-run changes to a valid configured allowlist, preserving order."""
    supported = {'md5', 'sha1', 'sha224', 'sha256', 'sha384', 'sha512'}
    for label, checksums in [('Configured checksums', current), ('Checksum additions', additions), ('Checksum removals', removals)]:
        if not isinstance(checksums, list) or not all(isinstance(checksum, str) for checksum in checksums):
            raise ValueError(f'{label} must be a list of checksum names')
        unknown = set(checksums) - supported
        if unknown:
            raise ValueError(f'{label} contain unsupported algorithms: {", ".join(sorted(unknown))}')
    conflicts = set(additions) & set(removals)
    if conflicts:
        raise ValueError(f'Cannot add and remove the same Pulp checksum in one deployment: {", ".join(sorted(conflicts))}')
    if 'sha256' not in current:
        raise ValueError("The configured Pulp content checksums must include sha256; refusing to reset an invalid configuration")
    if 'sha256' in removals:
        raise ValueError("Cannot remove sha256: Pulp's content-addressable storage requires it")
    return list(dict.fromkeys(checksum for checksum in current + additions if checksum not in removals))


def loopback_addresses(addresses):
    """Return IPv4 and IPv6 loopback addresses from an iterable."""
    result = set()
    for address in addresses:
        try:
            if ipaddress.ip_address(address).is_loopback:
                result.add(address)
        except ValueError:
            continue
    return result


def filter_content(items):
    return filter(lambda x: not x.startswith('content/'), items)


def filter_base_features(items):
    return filter(lambda x: x not in BASE_FEATURES, items)


def filter_features(items):
    items = filter_content(items)
    items = filter_base_features(items)
    return items


def get_dependencies_for_feature(feature):
    dependencies = set()
    for dependency in FEATURE_MAP.get(feature, {}).get('dependencies', []):
        if dependency not in dependencies:
            dependencies.update(get_dependencies_for_feature(dependency))
        dependencies.add(dependency)
    return dependencies


def get_dependencies(features):
    dependencies = set()
    for feature in features:
        dependencies.update(get_dependencies_for_feature(feature))
    return dependencies


def foreman_plugins(value):
    dependencies = list(get_dependencies(filter_features(value)))
    features = set(filter_features(value + dependencies))
    plugins = [FEATURE_MAP.get(feature, {}).get('foreman', {}).get('plugin_name') for feature in features]
    return sorted(compact_list(plugins))


def available_foreman_plugins(_value):
    plugins = [FEATURE_MAP.get(feature).get('foreman', {}).get('plugin_name') for feature in FEATURE_MAP.keys()]
    return compact_list(plugins)


def list_all_features(enabled_features, only_enabled=False):
    enabled_list = []
    available_list = []
    list_internal = os.environ.get('FOREMANCTL_FEATURES_LIST_INTERNAL', '') == 'true'
    for name, meta in FEATURE_MAP.items():
        internal = meta.get('internal', False)
        if internal and not list_internal:
            continue
        description = meta.get('description', '')
        if has_feature(enabled_features, name):
            enabled_list.append((name, 'enabled', internal, description))
        elif not only_enabled:
            available_list.append((name, 'available', internal, description))

    if not list_internal:
        output = [f"{'FEATURE':<25} {'STATE':<12} DESCRIPTION"]
        for name, state, _internal, description in enabled_list + available_list:
            output.append(f"{name:<25} {state:<12} {description}")
    else:
        output = [f"{'FEATURE':<25} {'STATE':<12} {'INTERNAL':<8} DESCRIPTION"]
        for name, state, internal, description in enabled_list + available_list:
            output.append(f"{name:<25} {state:<12} {internal:<8} {description}")

    return "\n".join(output)


def invalid_features(features):
    """Return a list of unknown features not defined in features.yaml."""
    return [feature for feature in features if feature not in FEATURE_MAP]


def conflicting_features(features):
    """Return a list of conflict violation strings for enabled features."""
    conflicts = set()
    for feature in features:
        for conflict in FEATURE_MAP.get(feature, {}).get('conflicts', []):
            if conflict in features:
                conflicts.add(tuple(sorted([feature, conflict])))
    return [f"{pair[0]} conflicts with {pair[1]}" for pair in conflicts]


def hammer_plugins(value):
    dependencies = list(get_dependencies(filter_features(value)))
    features = set(filter_features(value + dependencies))
    plugins = [FEATURE_MAP.get(feature, {}).get('hammer') for feature in features]
    return sorted(compact_list(plugins))


def foreman_proxy_plugins(value):
    dependencies = list(get_dependencies(filter_features(value)))
    features = set(filter_features(value + dependencies))
    plugins = [FEATURE_MAP.get(feature, {}).get('foreman_proxy', {}).get('plugin_name') for feature in features]
    return sorted(compact_list(plugins))


def available_foreman_proxy_plugins(_value):
    plugins = [FEATURE_MAP.get(feature).get('foreman_proxy', {}).get('plugin_name') for feature in FEATURE_MAP.keys()]
    return compact_list(plugins)


def has_feature(features, feature):
    """Check if a feature is enabled - exact match, prefix (feature/), or as a transitive dependency."""
    return (feature in features
            or any(f.startswith(feature + '/') for f in features)
            or feature in get_dependencies(list(features)))


def databases_for_features(databases, enabled_features):
    """Return databases whose feature gate matches enabled_features."""
    return [db for db in databases if has_feature(enabled_features, db['feature'])]


def to_postgresql_databases(databases):
    return [{'name': db['database'], 'owner': db['user']} for db in databases]


def to_postgresql_users(databases):
    return [{'name': db['user'], 'password': db['password']} for db in databases]


class FilterModule(object):
    '''foremanctl filters'''

    def filters(self):
        return {
            'features_to_foreman_plugins': foreman_plugins,
            'available_foreman_plugins': available_foreman_plugins,
            'features_to_hammer_plugins': hammer_plugins,
            'features_to_foreman_proxy_plugins': foreman_proxy_plugins,
            'available_foreman_proxy_plugins': available_foreman_proxy_plugins,
            'list_all_features': list_all_features,
            'invalid_features': invalid_features,
            'conflicting_features': conflicting_features,
            'has_feature': has_feature,
            'loopback_addresses': loopback_addresses,
            'databases_for_features': databases_for_features,
            'to_postgresql_databases': to_postgresql_databases,
            'to_postgresql_users': to_postgresql_users,
            'network_gateway': network_gateway,
            'quadlet_environment': quadlet_environment,
            'update_pulp_content_checksums': update_pulp_content_checksums,
        }
