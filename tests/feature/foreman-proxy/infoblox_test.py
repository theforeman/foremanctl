import subprocess

import pytest
import yaml

INFOBLOX_SERVER = 'infoblox.example.com'
INFOBLOX_USERNAME = 'admin'
INFOBLOX_PASSWORD = 'infoblox'

PROXY_FLAVORS = {'foreman-proxy-content', 'capsule'}

INFOBLOX_ARGS = [
    '--add-feature', 'dhcp',
    '--dhcp-provider', 'infoblox',
    '--dhcp-server', INFOBLOX_SERVER,
    '--foreman-proxy-dhcp-infoblox-username', INFOBLOX_USERNAME,
    '--foreman-proxy-dhcp-infoblox-password', INFOBLOX_PASSWORD,
    '--add-feature', 'dns',
    '--dns-provider', 'infoblox',
    '--foreman-proxy-dns-infoblox-username', INFOBLOX_USERNAME,
    '--foreman-proxy-dns-infoblox-password', INFOBLOX_PASSWORD,
    '--foreman-proxy-dns-infoblox-dns-server', INFOBLOX_SERVER,
]


def _foremanctl(*args):
    result = subprocess.run(['./foremanctl', *args], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def _read_secret(server, name):
    cmd = server.run(
        "podman secret inspect "
        "--format '{{.SecretData}}' "
        f"--showsecret {name}"
    )
    assert cmd.succeeded
    return yaml.safe_load(cmd.stdout)


@pytest.fixture(scope="module", autouse=True)
def deploy_infoblox(flavor, obsah_parameters_file):
    command = 'deploy-proxy' if flavor in PROXY_FLAVORS else 'deploy'
    with open(obsah_parameters_file) as f:
        original_parameters = f.read()

    try:
        _foremanctl(command, *INFOBLOX_ARGS)
        yield
    finally:
        # Put back the persisted parameters from before this module and redeploy, so the
        # Infoblox providers, credentials and features do not leak into later tests.
        with open(obsah_parameters_file, 'w') as f:
            f.write(original_parameters)
        _foremanctl(command)


def test_dhcp_settings_use_infoblox_provider(server):
    settings = _read_secret(server, 'foreman-proxy-dhcp-yml')

    assert settings.get(':enabled') is True
    assert settings.get(':use_provider') == 'dhcp_infoblox'


def test_dhcp_kea_provider_disabled(server):
    settings = _read_secret(server, 'foreman-proxy-dhcp_kea-yml')

    assert settings.get(':enabled') is False


def test_dns_settings_use_infoblox_provider(server):
    settings = _read_secret(server, 'foreman-proxy-dns-yml')

    assert settings.get(':enabled') is True
    assert settings.get(':use_provider') == 'dns_infoblox'


def test_dns_nsupdate_provider_disabled(server):
    settings = _read_secret(server, 'foreman-proxy-dns_nsupdate-yml')

    assert settings.get(':enabled') is False


@pytest.mark.parametrize('feature,provider', [
    ('dhcp', 'dhcp_infoblox'),
    ('dns', 'dns_infoblox'),
])
def test_smart_proxy_runs_infoblox_provider(proxy_v2_features, feature, provider):
    assert feature in proxy_v2_features
    assert proxy_v2_features[feature].get('state') == 'running'
    assert proxy_v2_features[feature].get('settings', {}).get('use_provider') == provider
