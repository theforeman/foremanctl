import json
import os
import shutil
import subprocess

import pytest
import yaml

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
ROLE_DIR = os.path.abspath(os.path.join(TEST_DIR, '..', '..', 'src', 'roles', 'certificates'))
DEFAULTS_FILE = os.path.join(ROLE_DIR, 'defaults', 'main.yml')
VARS_DIR = os.path.join(ROLE_DIR, 'vars')

PLAYBOOK = """
- hosts: localhost
  gather_facts: false
  connection: local
  tasks:
    - name: Load role defaults
      ansible.builtin.include_vars:
        file: "{defaults}"
    - name: Load role vars
      ansible.builtin.include_vars:
        file: "{vars_dir}/{{{{ certificates_primary_algorithm }}}}.yml"
    - name: Write resolved algorithm variables
      ansible.builtin.copy:
        content: "{{{{ {{'key_parameters': _certificates_key_parameters, 'key_usage': _certificates_key_usage}} | to_json }}}}"
        dest: "{output}"
        mode: '0644'
"""


def resolve_algorithm(tmp_path, algorithm=None):
    """Resolve the certificates role algorithm variables for the given algorithm."""
    ansible_playbook = shutil.which('ansible-playbook')
    if ansible_playbook is None:
        pytest.skip('ansible-playbook is not available')

    output = tmp_path / 'algorithm.json'
    playbook = tmp_path / 'playbook.yml'
    playbook.write_text(PLAYBOOK.format(defaults=DEFAULTS_FILE, vars_dir=VARS_DIR, output=output))

    command = [ansible_playbook, '-i', 'localhost,', str(playbook)]
    if algorithm is not None:
        command.extend(['-e', json.dumps({'certificates_algorithms': [algorithm]})])

    result = subprocess.run(command, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout

    return json.loads(output.read_text())


def test_default_algorithm_is_rsa():
    defaults = yaml.safe_load(open(DEFAULTS_FILE))
    assert defaults['certificates_default_algorithms'] == ['RSA']


def test_rsa_key_parameters_use_size(tmp_path):
    parameters = resolve_algorithm(tmp_path)['key_parameters']
    assert parameters['type'] == 'RSA'
    assert int(parameters['size']) == 4096
    assert 'curve' not in parameters


def test_ecc_key_parameters_use_curve(tmp_path):
    parameters = resolve_algorithm(tmp_path, 'ECC')['key_parameters']
    assert parameters['type'] == 'ECC'
    assert parameters['curve'] == 'secp384r1'
    assert 'size' not in parameters


@pytest.mark.parametrize('algorithm', ['ML-DSA-87'])
def test_ml_dsa_key_parameters_have_neither_size_nor_curve(tmp_path, algorithm):
    parameters = resolve_algorithm(tmp_path, algorithm)['key_parameters']
    assert parameters['type'] == algorithm
    assert 'size' not in parameters
    assert 'curve' not in parameters


def test_rsa_certificates_request_key_encipherment(tmp_path):
    assert resolve_algorithm(tmp_path)['key_usage'] == ['digitalSignature', 'keyEncipherment']


@pytest.mark.parametrize('algorithm', ['ECC', 'ML-DSA-87'])
def test_non_rsa_certificates_only_request_digital_signature(tmp_path, algorithm):
    assert resolve_algorithm(tmp_path, algorithm)['key_usage'] == ['digitalSignature']


@pytest.mark.parametrize('change_algorithm', [False, True], ids=['same-algorithm', 'changed-algorithm'])
def test_existing_ca_requires_renewal_for_algorithm_change(tmp_path, certificate_authority, run_certificate_tasks, change_algorithm):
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
