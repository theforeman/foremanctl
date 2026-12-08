"""Generates certificates with the certificates role and inspects the result."""

import json
import os
import shutil
import subprocess

import pytest

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.abspath(os.path.join(TEST_DIR, '..', '..'))
ROLES_DIR = os.path.join(REPO_DIR, 'src', 'roles')
COLLECTIONS_DIR = os.path.join(REPO_DIR, 'build', 'collections', 'foremanctl')
CHECK_SCRIPT = os.path.join(ROLES_DIR, 'certificate_checks', 'files', 'foreman-certificate-check')

HOSTNAME = 'foreman.example.com'

PLAYBOOK = """
- hosts: localhost
  gather_facts: false
  connection: local
  tasks:
    - name: Create certificate directories
      ansible.builtin.file:
        path: "{{{{ item }}}}"
        state: directory
        mode: '0755'
      loop:
        - "{directory}/certs"
        - "{directory}/private"
        - "{directory}/requests"
    - name: Run certificate tasks
      ansible.builtin.include_role:
        name: certificates
        tasks_from: "{tasks_from}"
      vars:
        certificates_ca_directory: "{directory}"
        certificates_hostname: "{hostname}"
"""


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


def openssl_supports_ml_dsa():
    result = subprocess.run(['openssl', 'list', '-signature-algorithms'], text=True, capture_output=True)
    return 'ML-DSA-87' in result.stdout


def cryptography_supports_ml_dsa():
    try:
        from cryptography.hazmat.primitives.asymmetric import mldsa  # noqa: F401
    except ImportError:
        return False
    return True


# Generating ML-DSA keys needs a python-cryptography that understands the
# algorithm (49.0.0+), and inspecting or validating the resulting certificates
# additionally needs the system openssl to understand ML-DSA (3.5+). Older
# platforms can still offer the algorithm; they just cannot exercise these
# tests, so skip them where either piece is missing.
requires_ml_dsa = pytest.mark.skipif(
    not (openssl_supports_ml_dsa() and cryptography_supports_ml_dsa()),
    reason='ML-DSA needs system openssl 3.5+ and python-cryptography 49.0.0+')


@pytest.fixture(scope='module', params=[
    'RSA',
    'ECC',
    pytest.param('ML-DSA-87', marks=requires_ml_dsa),
])
def certificate_authority(request, tmp_path_factory):
    """Create a CA using the selected algorithm.

    Use OpenSSL to keep these tests unprivileged:
    the role's ca.yml explicitly requires root ownership of the CA key.
    """
    algorithm = request.param
    directory = tmp_path_factory.mktemp(algorithm.lower())
    (directory / 'certs').mkdir()
    (directory / 'private').mkdir()

    key_options = {
        'RSA': ['-newkey', 'rsa:4096'],
        'ECC': ['-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:secp384r1'],
        # cryptography loads the seed-only encoding, whereas OpenSSL's default
        # includes both the seed and expanded private key.
        'ML-DSA-87': ['-newkey', 'ML-DSA-87', '-provparam', 'ml-dsa.output_formats=seed-only'],
    }
    ca_certificate = directory / 'certs' / 'ca.crt'
    ca_key = directory / 'private' / 'ca.key'
    subprocess.run([
        'openssl', 'req', '-x509', *key_options[algorithm], '-nodes', '-days', '1',
        '-keyout', str(ca_key),
        '-out', str(ca_certificate), '-subj', '/CN=Test CA',
        '-addext', 'basicConstraints=critical,CA:TRUE',
        '-addext', 'keyUsage=critical,keyCertSign,cRLSign',
    ], capture_output=True, check=True)

    return {
        'directory': directory,
        'ca_certificate': str(ca_certificate),
        'ca_key': str(ca_key),
        'algorithm': algorithm,
    }


@pytest.fixture(scope='module')
def issued_certificates(certificate_authority):
    """Run the real issuance tasks against the selected CA."""
    algorithm = certificate_authority['algorithm']
    # Omitting the option for RSA also exercises the role's default selection.
    paths = issue_certificates(certificate_authority['directory'], None if algorithm == 'RSA' else algorithm)
    return {**certificate_authority, **paths}


def run_certificate_tasks(directory, algorithm=None, tasks_from='issue'):
    ansible_playbook = shutil.which('ansible-playbook')
    if ansible_playbook is None:
        pytest.skip('ansible-playbook is not available')

    playbook = directory / 'playbook.yml'
    playbook.write_text(PLAYBOOK.format(directory=directory, hostname=HOSTNAME, tasks_from=tasks_from))

    command = [ansible_playbook, '-i', 'localhost,', str(playbook)]
    if algorithm is not None:
        command.extend(['-e', json.dumps({'certificates_algorithms': [algorithm]})])

    environment = dict(os.environ, ANSIBLE_ROLES_PATH=ROLES_DIR)
    if os.path.isdir(COLLECTIONS_DIR):
        environment['ANSIBLE_COLLECTIONS_PATH'] = COLLECTIONS_DIR

    return subprocess.run(command, text=True, capture_output=True, env=environment)


def issue_certificates(directory, algorithm=None):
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


@pytest.mark.parametrize('change_algorithm', [False, True], ids=['same-algorithm', 'changed-algorithm'])
def test_existing_ca_requires_renewal_for_algorithm_change(tmp_path, certificate_authority, change_algorithm):
    """Exercise the real CA guard, without regenerating or modifying the CA."""
    certs = tmp_path / 'certs'
    private = tmp_path / 'private'
    certs.mkdir()
    private.mkdir()
    ca_certificate = certs / 'ca.crt'
    ca_key = private / 'ca.key'
    shutil.copyfile(certificate_authority['ca_certificate'], ca_certificate)
    shutil.copyfile(certificate_authority['ca_key'], ca_key)
    original_certificate = ca_certificate.read_bytes()
    original_key = ca_key.read_bytes()

    existing_algorithm = certificate_authority['algorithm']
    requested_algorithm = existing_algorithm
    if change_algorithm:
        requested_algorithm = 'ECC' if existing_algorithm == 'RSA' else 'RSA'

    # certificates_ca_renew defaults to false. An existing CA also prevents
    # the generation block (which requires root ownership) from running.
    result = run_certificate_tasks(tmp_path, requested_algorithm, tasks_from='ca')
    output = result.stdout + result.stderr
    if change_algorithm:
        assert result.returncode == 2, output
        assert f'The existing CA key uses {existing_algorithm}, but' in output
        assert f'--add-certificate-algorithm requested {requested_algorithm}.' in output
        assert 'Pass --certificate-ca-renew to reissue the CA and all certificates.' in output
    else:
        assert result.returncode == 0, output

    assert ca_certificate.read_bytes() == original_certificate
    assert ca_key.read_bytes() == original_key
