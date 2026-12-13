import subprocess

import pytest

pytestmark = pytest.mark.feature('katello')


HOSTNAME = 'proxy.example.com'
TARBALL = f'/var/lib/foremanctl/certs/bundles/{HOSTNAME}.tar.gz'
LEGACY_TARBALL = f'/var/lib/foremanctl/certs/bundles/{HOSTNAME}-certs.tar.gz'

ALIAS = 'loadbalancer.example.com'

EXPECTED_CA_FILES = [
    'certs/ca.crt',
    'certs/server-ca.crt',
    'certs/ca-bundle.crt',
]

EXPECTED_SERVER_FILES = [
    f'certs/{HOSTNAME}.crt',
    f'private/{HOSTNAME}.key',
]

EXPECTED_CLIENT_FILES = [
    f'certs/{HOSTNAME}-client.crt',
    f'private/{HOSTNAME}-client.key',
]

EXPECTED_OAUTH_FILES = [
    'oauth/foreman-oauth-consumer-key',
    'oauth/foreman-oauth-consumer-secret',
]

EXPECTED_LEGACY_FILES = [
    'ssl-build/katello-default-ca.crt',
    'ssl-build/katello-server-ca.crt',
    'ssl-build/ca-bundle.crt',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-apache.crt',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-apache.key',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-foreman-proxy.crt',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-foreman-proxy.key',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-foreman-proxy-client.crt',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-foreman-proxy-client.key',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-puppet-client.crt',
    f'ssl-build/{HOSTNAME}/{HOSTNAME}-puppet-client.key',
]


@pytest.fixture(scope="module")
def generate_custom_proxy_certs(server, certificate_source):
    if certificate_source != 'custom_server':
        return

    result = subprocess.run(
        ['./forge', 'custom-certs', '--hostname', HOSTNAME],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, f'forge custom-certs failed: {result.stdout}\n{result.stderr}'


@pytest.fixture(scope="module")
def generate_bundle(server, certificate_source, generate_custom_proxy_certs):
    command = ['./foremanctl', 'auth-bundle']
    if certificate_source == 'custom_server':
        command.extend([
            '--certificate-server-certificate', f'/root/custom-certificates/certs/{HOSTNAME}.crt',
            '--certificate-server-key', f'/root/custom-certificates/private/{HOSTNAME}.key',
        ])
    command.append(HOSTNAME)

    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, f'auth-bundle failed: {result.stdout}\n{result.stderr}'


@pytest.fixture(scope="module")
def tarball_members(server, generate_bundle):
    result = server.run(f'tar tzf {TARBALL}')
    assert result.succeeded, f'Tarball {TARBALL} not found.'
    return result.stdout.strip().splitlines()


def test_tarball_created(server, generate_bundle):
    assert server.file(TARBALL).exists


@pytest.mark.parametrize("expected_file", EXPECTED_CA_FILES)
def test_tarball_contains_ca_certificate(tarball_members, expected_file):
    assert expected_file in tarball_members


@pytest.mark.parametrize("expected_file", EXPECTED_SERVER_FILES)
def test_tarball_contains_server_certificate(tarball_members, expected_file):
    assert expected_file in tarball_members


@pytest.mark.parametrize("expected_file", EXPECTED_CLIENT_FILES)
def test_tarball_contains_client_certificate(tarball_members, expected_file):
    assert expected_file in tarball_members


@pytest.mark.parametrize("expected_file", EXPECTED_OAUTH_FILES)
def test_tarball_contains_oauth_credentials(tarball_members, expected_file):
    assert expected_file in tarball_members


@pytest.fixture(scope="module")
def generate_legacy_bundle(server, certificate_source, generate_custom_proxy_certs):
    command = ['./foremanctl', 'auth-bundle', '--legacy']
    if certificate_source == 'custom_server':
        command.extend([
            '--certificate-server-certificate', f'/root/custom-certificates/certs/{HOSTNAME}.crt',
            '--certificate-server-key', f'/root/custom-certificates/private/{HOSTNAME}.key',
        ])
    command.append(HOSTNAME)

    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, f'legacy auth-bundle failed: {result.stdout}\n{result.stderr}'


@pytest.fixture(scope="module")
def legacy_tarball_members(server, generate_legacy_bundle):
    result = server.run(f'tar tzf {LEGACY_TARBALL}')
    assert result.succeeded, f'Legacy tarball {LEGACY_TARBALL} not found.'
    return result.stdout.strip().splitlines()


def test_legacy_tarball_created(server, generate_legacy_bundle):
    assert server.file(LEGACY_TARBALL).exists


@pytest.mark.parametrize("expected_file", EXPECTED_LEGACY_FILES)
def test_legacy_tarball_matches_ssl_build_layout(legacy_tarball_members, expected_file):
    assert expected_file in legacy_tarball_members


def test_legacy_tarball_excludes_new_auth_bundle_layout(legacy_tarball_members):
    assert not any(member.startswith('oauth/') for member in legacy_tarball_members)
    assert 'certs/ca.crt' not in legacy_tarball_members


def test_proxy_certs_stored_in_hosts_subdirectory(server, generate_bundle):
    """Verify proxy certificates are stored in a per-host subdirectory."""
    proxy_cert = server.file(f'/var/lib/foremanctl/certs/hosts/{HOSTNAME}/certs/{HOSTNAME}.crt')
    assert proxy_cert.exists
    proxy_client_cert = server.file(f'/var/lib/foremanctl/certs/hosts/{HOSTNAME}/certs/{HOSTNAME}-client.crt')
    assert proxy_client_cert.exists


def test_server_ca_and_default_ca_identical_for_default_deployment(server, generate_bundle, default_certificates):
    """For default (non-custom) deployments, server-ca.crt and ca.crt should be identical."""
    server_ca = server.run(f'tar xzf {TARBALL} -O certs/server-ca.crt')
    assert server_ca.succeeded
    default_ca = server.run(f'tar xzf {TARBALL} -O certs/ca.crt')
    assert default_ca.succeeded
    assert server_ca.stdout == default_ca.stdout


def test_server_ca_and_default_ca_differ_for_custom_deployment(server, generate_bundle, custom_certificates):
    """For custom server cert deployments, server-ca.crt (custom) differs from ca.crt (internal)."""
    server_ca = server.run(f'tar xzf {TARBALL} -O certs/server-ca.crt')
    assert server_ca.succeeded
    default_ca = server.run(f'tar xzf {TARBALL} -O certs/ca.crt')
    assert default_ca.succeeded
    assert server_ca.stdout != default_ca.stdout


@pytest.fixture(scope="module")
def generate_auth_bundle_with_alias(server, default_certificates):
    """--proxy-alias only applies to certificates issued by the internal CA."""
    result = subprocess.run(
        ['./foremanctl', 'auth-bundle', '--proxy-alias', ALIAS, HOSTNAME],
        capture_output=True, text=True,
    )
    assert result.returncode == 0, f'auth-bundle failed: {result.stdout}\n{result.stderr}'


def test_server_certificate_includes_server_alias_san(server, generate_auth_bundle_with_alias):
    """--proxy-alias must add the given name as a SAN, e.g. for a load balancer in front of a proxy."""
    cert_path = f'/var/lib/foremanctl/certs/hosts/{HOSTNAME}/certs/{HOSTNAME}.crt'
    result = server.run(f'openssl x509 -in {cert_path} -noout -text')
    assert result.succeeded
    assert f'DNS:{ALIAS}' in result.stdout


def test_custom_auth_bundle_contains_server_chain(server, generate_bundle, custom_certificates):
    from tests.certificates_test import pem_certificates

    cert = server.run(f"tar xzf {TARBALL} -O certs/{HOSTNAME}.crt")
    ca = server.run(f"tar xzf {TARBALL} -O certs/server-ca.crt")
    assert cert.succeeded and ca.succeeded
    chain = pem_certificates(cert.stdout)
    assert chain[1:] == pem_certificates(ca.stdout)
    disk = server.file(f"/var/lib/foremanctl/certs/hosts/{HOSTNAME}/certs/{HOSTNAME}.crt")
    assert chain == pem_certificates(disk.content_string)
