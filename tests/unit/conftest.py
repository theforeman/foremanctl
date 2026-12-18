import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'development', 'filter_plugins'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..', 'src', 'filter_plugins'))


TEST_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.abspath(os.path.join(TEST_DIR, '..', '..'))
ROLES_DIR = os.path.join(REPO_DIR, 'src', 'roles')
COLLECTIONS_DIR = os.path.join(REPO_DIR, 'build', 'collections', 'foremanctl')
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


def openssl_supports_ml_dsa():
    try:
        result = subprocess.run(['openssl', 'list', '-signature-algorithms'], text=True, capture_output=True)
    except FileNotFoundError:
        return False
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
def run_certificate_tasks():
    """Provide a callable for running certificate role task files locally."""
    def run(directory, algorithm=None, tasks_from='issue'):
        ansible_playbook = shutil.which('ansible-playbook')
        if ansible_playbook is None:
            pytest.skip('ansible-playbook is not available')

        playbook = directory / 'playbook.yml'
        playbook.write_text(PLAYBOOK.format(directory=directory, hostname=HOSTNAME, tasks_from=tasks_from))

        command = [
            ansible_playbook, '-i', 'localhost,', str(playbook),
            '-e', json.dumps({'ansible_python_interpreter': sys.executable}),
        ]
        if algorithm is not None:
            command.extend(['-e', json.dumps({'certificates_algorithms': [algorithm]})])

        environment = dict(os.environ, ANSIBLE_ROLES_PATH=ROLES_DIR)
        if os.path.isdir(COLLECTIONS_DIR):
            environment['ANSIBLE_COLLECTIONS_PATH'] = COLLECTIONS_DIR

        return subprocess.run(command, text=True, capture_output=True, env=environment)

    return run
