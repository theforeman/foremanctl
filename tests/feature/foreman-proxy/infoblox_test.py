import subprocess

import pytest
import yaml

INFOBLOX_SERVER = 'infoblox.example.com'
INFOBLOX_USERNAME = 'admin'
INFOBLOX_PASSWORD = 'infoblox'

PROXY_FLAVORS = {'foreman-proxy-content', 'capsule'}


def _read_secret(server, name):
    cmd = server.run(
        "podman secret inspect "
        "--format '{{.SecretData}}' "
        f"--showsecret {name}"
    )
    assert cmd.succeeded
    return yaml.safe_load(cmd.stdout)


@pytest.fixture(scope="module", autouse=True)
def deploy_infoblox(flavor):
    command = 'deploy-proxy' if flavor in PROXY_FLAVORS else 'deploy'
    try:
        result = subprocess.run(
            [
                './foremanctl', command,
                '--add-feature', 'dhcp-infoblox',
                '--dhcp-server', INFOBLOX_SERVER,
                '--dhcp-infoblox-username', INFOBLOX_USERNAME,
                '--dhcp-infoblox-password', INFOBLOX_PASSWORD,
                '--add-feature', 'dns-infoblox',
                '--dns-infoblox-username', INFOBLOX_USERNAME,
                '--dns-infoblox-password', INFOBLOX_PASSWORD,
                '--dns-infoblox-dns-server', INFOBLOX_SERVER,
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr

        yield
    finally:
        result = subprocess.run(
            [
                './foremanctl', command,
                '--remove-feature', 'dhcp-infoblox',
                '--remove-feature', 'dns-infoblox',
                '--reset-dhcp-server',
            ],
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr


def test_dhcp_settings_use_infoblox_provider(server):
    settings = _read_secret(server, 'foreman-proxy-dhcp-yml')

    assert settings.get(':enabled') is True
    assert settings.get(':use_provider') == 'dhcp_infoblox'
    assert settings.get(':server') == INFOBLOX_SERVER


def test_dhcp_infoblox_settings_enabled(server):
    settings = _read_secret(server, 'foreman-proxy-dhcp_infoblox-yml')

    assert settings.get(':enabled') is True
    assert settings.get(':username') == INFOBLOX_USERNAME
    assert settings.get(':password') == INFOBLOX_PASSWORD
    assert settings.get(':record_type') == 'fixedaddress'
    assert settings.get(':dns_view') == 'default'
    assert settings.get(':network_view') == 'default'
    assert settings.get(':used_ips_search_type') == 'record_type'


def test_dns_settings_use_infoblox_provider(server):
    settings = _read_secret(server, 'foreman-proxy-dns-yml')

    assert settings.get(':enabled') is True
    assert settings.get(':use_provider') == 'dns_infoblox'


def test_dns_infoblox_settings_enabled(server):
    settings = _read_secret(server, 'foreman-proxy-dns_infoblox-yml')

    assert settings.get(':enabled') is True
    assert settings.get(':username') == INFOBLOX_USERNAME
    assert settings.get(':password') == INFOBLOX_PASSWORD
    assert settings.get(':dns_view') == 'default'
    assert settings.get(':dns_server') == INFOBLOX_SERVER
