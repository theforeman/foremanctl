"""Generates certificates with the certificates role and inspects the result."""

import os
import subprocess

import pytest

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.abspath(os.path.join(TEST_DIR, '..', '..'))
ROLES_DIR = os.path.join(REPO_DIR, 'src', 'roles')
CHECK_SCRIPT = os.path.join(ROLES_DIR, 'certificate_checks', 'files', 'foreman-certificate-check')

HOSTNAME = 'foreman.example.com'


def certificate_text(certificate):
    return subprocess.run(['openssl', 'x509', '-in', certificate, '-noout', '-text'],
                          text=True, capture_output=True, check=True).stdout


def certificate_extension(certificate, name):
    lines = certificate_text(certificate).splitlines()
    index = next(i for i, line in enumerate(lines) if f'X509v3 {name}:' in line)
    return lines[index + 1].strip()


def key_usage(certificate):
    return [usage.strip() for usage in certificate_extension(certificate, 'Key Usage').split(',')]


def public_key_algorithm(certificate):
    line = next(line for line in certificate_text(certificate).splitlines() if 'Public Key Algorithm:' in line)
    return line.split('Public Key Algorithm:')[1].strip()


@pytest.fixture(scope='module')
def issued_certificates(certificate_authority, run_certificate_tasks):
    """Run the real issuance tasks against the selected CA."""
    algorithm = certificate_authority['algorithm']
    # Omitting the option for RSA also exercises the role's default selection.
    paths = issue_certificates(
        certificate_authority['directory'], run_certificate_tasks, None if algorithm == 'RSA' else algorithm,
    )
    return {**certificate_authority, **paths}


def issue_certificates(directory, run_certificate_tasks, algorithm=None):
    result = run_certificate_tasks(directory, algorithm)
    assert result.returncode == 0, result.stdout + result.stderr

    return {
        'certificate': str(directory / 'certs' / f'{HOSTNAME}.crt'),
        'key': str(directory / 'private' / f'{HOSTNAME}.key'),
        'client_certificate': str(directory / 'certs' / f'{HOSTNAME}-client.crt'),
        'client_key': str(directory / 'private' / f'{HOSTNAME}-client.key'),
    }


@pytest.fixture(params=['server', 'client'])
def certificate_pair(request, issued_certificates):
    """Apply the same checks to both kinds of certificate."""
    role = request.param
    prefix = 'client_' if role == 'client' else ''
    return role, issued_certificates[f'{prefix}certificate'], issued_certificates[f'{prefix}key']


def test_certificates_use_selected_algorithm(issued_certificates, certificate_pair):
    _, certificate, key = certificate_pair
    expected = {'RSA': 'rsaEncryption', 'ECC': 'id-ecPublicKey', 'ML-DSA-87': 'ML-DSA-87'}
    assert public_key_algorithm(certificate) == expected[issued_certificates['algorithm']]

    text = certificate_text(certificate)
    if issued_certificates['algorithm'] == 'RSA':
        assert 'Public-Key: (4096 bit)' in text
    elif issued_certificates['algorithm'] == 'ECC':
        assert 'ASN1 OID: secp384r1' in text
        # Candlepin requires PKCS#8 rather than the default SEC1 EC encoding.
        with open(key) as stream:
            assert stream.readline().strip() == '-----BEGIN PRIVATE KEY-----'


def test_certificates_have_expected_key_usage(issued_certificates, certificate_pair):
    _, certificate, _ = certificate_pair
    expected = ['Digital Signature']
    if issued_certificates['algorithm'] == 'RSA':
        expected.append('Key Encipherment')
    assert key_usage(certificate) == expected


def test_certificates_match_private_keys(certificate_pair):
    _, certificate, key = certificate_pair
    certificate_public_key = subprocess.run([
        'openssl', 'x509', '-in', certificate, '-noout', '-pubkey',
    ], capture_output=True, check=True).stdout
    key_public_key = subprocess.run([
        'openssl', 'pkey', '-in', key, '-pubout',
    ], capture_output=True, check=True).stdout
    assert certificate_public_key == key_public_key


def test_certificates_have_only_their_intended_tls_purpose(certificate_pair):
    role, certificate, _ = certificate_pair
    expected = 'TLS Web Server Authentication' if role == 'server' else 'TLS Web Client Authentication'
    assert certificate_extension(certificate, 'Extended Key Usage') == expected


def test_certificates_contain_hostname(certificate_pair):
    _, certificate, _ = certificate_pair
    assert certificate_extension(certificate, 'Subject Alternative Name') == f'DNS:{HOSTNAME}'


def test_certificate_chain_verifies_for_tls_purpose(issued_certificates, certificate_pair):
    role, certificate, _ = certificate_pair
    purpose = 'sslserver' if role == 'server' else 'sslclient'
    result = subprocess.run([
        'openssl', 'verify', '-CAfile', issued_certificates['ca_certificate'],
        '-purpose', purpose, '-verify_hostname', HOSTNAME, certificate,
    ], text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_server_certificates_pass_the_certificate_check(issued_certificates):
    result = subprocess.run([
        CHECK_SCRIPT,
        '-c', issued_certificates['certificate'],
        '-k', issued_certificates['key'],
        '-b', issued_certificates['ca_certificate'],
    ], text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'Validation succeeded' in result.stdout
