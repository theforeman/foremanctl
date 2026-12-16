from pathlib import Path

import pytest
import yaml
from foremanctl import FEATURE_MAP
from foremanctl import conflicting_features
from foremanctl import foreman_plugins
from foremanctl import foreman_proxy_plugins
from foremanctl import hammer_plugins
from foremanctl import list_all_features
from foremanctl import loopback_addresses
from foremanctl import network_gateway


def test_loopback_addresses_detects_unique_ipv4_and_ipv6_loopback_addresses():
    addresses = ['127.0.0.1', '127.0.1.1', '127.255.255.255', '::1', '127.0.0.1', '::1']
    assert loopback_addresses(addresses) == {'127.0.0.1', '127.0.1.1', '127.255.255.255', '::1'}


def test_loopback_addresses_ignores_non_loopback_and_invalid_addresses():
    addresses = ['126.255.255.255', '128.0.0.0', '192.0.2.10', '::2', '2001:db8::1', 'not-an-address']
    assert loopback_addresses(addresses) == set()


def _asymmetric_conflicts():
    errors = []
    for feature, meta in FEATURE_MAP.items():
        for conflict in meta.get('conflicts', []):
            if conflict not in FEATURE_MAP:
                errors.append(f"{feature} declares conflict with unknown feature {conflict}")
            elif feature not in FEATURE_MAP.get(conflict, {}).get('conflicts', []):
                errors.append(f"{feature} declares conflict with {conflict}, but {conflict} does not declare conflict with {feature}")
    return errors


def test_no_conflicts():
    assert conflicting_features(['foreman', 'hammer']) == []


def test_network_gateway():
    assert network_gateway('10.130.0.0/24') == '10.130.0.1'
    assert network_gateway('192.168.24.0/24') == '192.168.24.1'


def test_network_gateway_ipv6():
    assert network_gateway('fd00:10:130::/64', 6) == 'fd00:10:130::1'


def test_network_gateway_rejects_wrong_ip_version():
    with pytest.raises(ValueError):
        network_gateway('fd00:10:130::/64')


def test_network_gateway_rejects_subnet_without_usable_gateway():
    with pytest.raises(ValueError):
        network_gateway('192.0.2.1/32')


def test_detects_conflict(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'conflicts': ['test-b']})
    monkeypatch.setitem(FEATURE_MAP, 'test-b', {'conflicts': ['test-a']})
    result = conflicting_features(['test-a', 'test-b'])
    assert len(result) == 1
    assert 'test-a conflicts with test-b' in result


def test_deduplicates_conflict_pairs(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'conflicts': ['test-b']})
    monkeypatch.setitem(FEATURE_MAP, 'test-b', {'conflicts': ['test-a']})
    result = conflicting_features(['test-b', 'test-a'])
    assert len(result) == 1


def test_no_conflict_when_only_one_present(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'conflicts': ['test-b']})
    monkeypatch.setitem(FEATURE_MAP, 'test-b', {'conflicts': ['test-a']})
    assert conflicting_features(['test-a', 'foreman']) == []


def test_no_asymmetric_conflicts_in_features_yaml():
    errors = _asymmetric_conflicts()
    assert errors == [], f"Asymmetric conflicts found: {errors}"


def test_asymmetric_conflict_detected(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'conflicts': ['test-b']})
    monkeypatch.setitem(FEATURE_MAP, 'test-b', {})
    errors = _asymmetric_conflicts()
    assert any('test-a declares conflict with test-b' in e for e in errors)


def test_conflict_with_unknown_feature_detected(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'conflicts': ['nonexistent']})
    errors = _asymmetric_conflicts()
    assert any('unknown feature nonexistent' in e for e in errors)


def test_list_all_features_marks_dependency_as_enabled(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-parent', {'dependencies': ['test-child']})
    monkeypatch.setitem(FEATURE_MAP, 'test-child', {})
    output = list_all_features(['test-parent'])
    child_line = next(line for line in output.splitlines() if line.startswith('test-child'))
    assert 'enabled' in child_line


def test_list_all_features_keeps_full_catalog_before_deployment(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-overlay', {})
    output = list_all_features([])
    assert 'test-overlay' in output
    assert 'virt-who' in output
    assert 'container-gateway' in output


def test_list_all_features_keeps_enabled_features_and_dependencies(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-source', {'dependencies': ['test-dependency']})
    monkeypatch.setitem(FEATURE_MAP, 'test-dependency', {})
    monkeypatch.setitem(FEATURE_MAP, 'test-optional', {})
    monkeypatch.setitem(FEATURE_MAP, 'test-unlisted', {})

    output = list_all_features(['test-source'], available_features=['test-optional'])
    rows = {line.split()[0]: line.split()[1] for line in output.splitlines()[1:]}

    assert {key: value for key, value in rows.items() if key.startswith('test-')} == {
        'test-source': 'enabled', 'test-dependency': 'enabled', 'test-optional': 'available',
    }
    assert 'test-optional' not in list_all_features(['test-source'], only_enabled=True,
                                                    available_features=['test-optional'])
    assert 'test-unlisted' not in list_all_features([], available_features=[])


@pytest.mark.parametrize('flavor,is_server', [
    ('capsule', False), ('foreman-proxy-content', False), ('katello', True), ('satellite', True),
])
def test_installed_catalog_follows_flavor_configuration(flavor, is_server, monkeypatch):
    monkeypatch.setenv('FOREMANCTL_FEATURES_LIST_INTERNAL', 'true')
    path = Path(__file__).resolve().parents[2] / 'src/vars/flavors' / f'{flavor}.yml'
    config = yaml.safe_load(path.read_text())
    defaults = config['flavor_features']
    optional = config['flavor_available_features']
    output = list_all_features(defaults, available_features=optional)
    rows = {line.split()[0]: line.split()[1] for line in output.splitlines()[1:]}

    assert set(defaults + optional) <= FEATURE_MAP.keys()
    assert {feature for feature, state in rows.items() if state == 'available'} <= set(optional)
    assert all(rows[feature] == 'enabled' for feature in defaults)
    assert {'foreman', 'katello', 'virt-who', 'webhooks'}.issubset(rows) == is_server
    assert ('container-gateway' in rows) != is_server
    assert ('content/deb' in rows) == (flavor in ('katello', 'foreman-proxy-content'))
    assert ('content/python' in rows) == (flavor in ('katello', 'foreman-proxy-content'))


def test_foreman_plugins_deduplicates(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-parent', {
        'dependencies': ['test-child'],
        'foreman': {'plugin_name': 'parent_plugin'}
    })
    monkeypatch.setitem(FEATURE_MAP, 'test-child', {
        'foreman': {'plugin_name': 'child_plugin'}
    })
    result = foreman_plugins(['test-parent', 'test-child'])
    assert result.count('child_plugin') == 1
    assert result.count('parent_plugin') == 1


def test_foreman_plugins_sorted(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-z', {'foreman': {'plugin_name': 'z_plugin'}})
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'foreman': {'plugin_name': 'a_plugin'}})
    monkeypatch.setitem(FEATURE_MAP, 'test-m', {'foreman': {'plugin_name': 'm_plugin'}})
    result = foreman_plugins(['test-z', 'test-a', 'test-m'])
    assert result == ['a_plugin', 'm_plugin', 'z_plugin']


def test_foreman_plugins_filters_none(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-with-plugin', {'foreman': {'plugin_name': 'has_plugin'}})
    monkeypatch.setitem(FEATURE_MAP, 'test-no-plugin', {})
    result = foreman_plugins(['test-with-plugin', 'test-no-plugin'])
    assert result == ['has_plugin']


def test_hammer_plugins_deduplicates(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-parent', {
        'dependencies': ['test-child'],
        'hammer': 'parent_hammer'
    })
    monkeypatch.setitem(FEATURE_MAP, 'test-child', {
        'hammer': 'child_hammer'
    })
    result = hammer_plugins(['test-parent', 'test-child'])
    assert result.count('child_hammer') == 1
    assert result.count('parent_hammer') == 1


def test_hammer_plugins_sorted(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-z', {'hammer': 'z_hammer'})
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'hammer': 'a_hammer'})
    monkeypatch.setitem(FEATURE_MAP, 'test-m', {'hammer': 'm_hammer'})
    result = hammer_plugins(['test-z', 'test-a', 'test-m'])
    assert result == ['a_hammer', 'm_hammer', 'z_hammer']


def test_foreman_proxy_plugins_deduplicates(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-parent', {
        'dependencies': ['test-child'],
        'foreman_proxy': {'plugin_name': 'parent_proxy'}
    })
    monkeypatch.setitem(FEATURE_MAP, 'test-child', {
        'foreman_proxy': {'plugin_name': 'child_proxy'}
    })
    result = foreman_proxy_plugins(['test-parent', 'test-child'])
    assert result.count('child_proxy') == 1
    assert result.count('parent_proxy') == 1


def test_foreman_proxy_plugins_sorted(monkeypatch):
    monkeypatch.setitem(FEATURE_MAP, 'test-z', {'foreman_proxy': {'plugin_name': 'z_proxy'}})
    monkeypatch.setitem(FEATURE_MAP, 'test-a', {'foreman_proxy': {'plugin_name': 'a_proxy'}})
    monkeypatch.setitem(FEATURE_MAP, 'test-m', {'foreman_proxy': {'plugin_name': 'm_proxy'}})
    result = foreman_proxy_plugins(['test-z', 'test-a', 'test-m'])
    assert result == ['a_proxy', 'm_proxy', 'z_proxy']
