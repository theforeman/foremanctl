import json
import os
import subprocess
import sys
from pathlib import Path

import obsah
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLE = ROOT / 'src/roles/pulp'
DEFAULTS = ['sha1', 'sha224', 'sha384', 'sha512']
STATE_FILE = 'pulp-allowed-content-checksums.yaml'


@pytest.mark.parametrize('command', ['deploy', 'deploy-proxy'])
def test_checksum_cli(command, monkeypatch, tmp_path):
    monkeypatch.setenv('OBSAH_DATA', str(ROOT / 'src'))
    monkeypatch.setenv('OBSAH_STATE', str(tmp_path))
    monkeypatch.setenv('OBSAH_PERSIST_PARAMS', 'true')
    parser = obsah.obsah_argument_parser(targets=[])
    args = parser.parse_args([
        command,
        '--pulp-allowed-content-checksum-add', 'md5',
        '--pulp-allowed-content-checksum-add', 'md5',
        '--pulp-allowed-content-checksum-remove', 'sha1',
        '--pulp-allowed-content-checksums-reset',
    ])
    expected = {
        'pulp_allowed_content_checksums_add': ['md5'],
        'pulp_allowed_content_checksums_remove': ['sha1'],
        'pulp_allowed_content_checksums_reset': True,
    }
    assert {name: getattr(args, name) for name in expected} == expected
    obsah.persist_args(obsah.ApplicationConfig, args, parser.obsah_dont_persist)
    saved = yaml.safe_load((tmp_path / 'parameters.yaml').read_text())
    assert not expected.keys() & saved.keys()

    for operation in ('add', 'remove'):
        with pytest.raises(SystemExit) as error:
            parser.parse_args([command, f'--pulp-allowed-content-checksum-{operation}', 'sha256'])
        assert error.value.code == 2


@pytest.fixture
def run_checksums(tmp_path):
    state = tmp_path / 'state'
    main = yaml.safe_load((ROLE / 'tasks/main.yaml').read_text())
    save = next(task for task in main if task['name'] == 'Persist allowed Pulp content checksums')
    # Run only checksum resolution and the real save block, never Pulp deployment.
    playbook = [{
        'hosts': 'localhost',
        'connection': 'local',
        'gather_facts': False,
        'become': False,
        'vars': {'ansible_python_interpreter': sys.executable},
        'vars_files': [str(ROLE / 'defaults/main.yaml')],
        'tasks': [
            {'ansible.builtin.include_tasks': str(ROLE / 'tasks/checksums.yaml')},
            {'ansible.builtin.assert': {'that': [
                "'sha256' not in pulp_allowed_content_checksums",
                (
                    'pulp_effective_allowed_content_checksums == '
                    "((['sha256'] + pulp_allowed_content_checksums) | unique | sort)"
                ),
            ]}},
            save,
        ],
    }]
    playbook_path = tmp_path / 'checksums.yaml'
    playbook_path.write_text(yaml.safe_dump(playbook))
    config = tmp_path / 'ansible.cfg'
    config.write_text('[defaults]\n')

    def run(**variables):
        subprocess.run(
            [
                sys.executable, '-m', 'ansible.cli.playbook',
                '-i', 'localhost,', str(playbook_path),
                '-e', json.dumps({'obsah_state_path': str(state), **variables}),
            ],
            check=True,
            timeout=30,
            env=os.environ | {
                'ANSIBLE_CONFIG': str(config),
                'ANSIBLE_LOG_PATH': os.devnull,
                'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible-local'),
                'ANSIBLE_REMOTE_TEMP': str(tmp_path / 'ansible-remote'),
            },
        )
        return yaml.safe_load((state / STATE_FILE).read_text())['pulp_allowed_content_checksums']

    return run


def test_checksum_state_round_trip(run_checksums):
    assert run_checksums() == DEFAULTS
    customized = ['md5', *DEFAULTS[1:]]
    assert run_checksums(
        pulp_allowed_content_checksums_add=['md5', 'md5'],
        pulp_allowed_content_checksums_remove=['sha1'],
    ) == customized
    assert run_checksums() == customized
    assert run_checksums(
        pulp_allowed_content_checksums_reset=True,
        pulp_allowed_content_checksums_remove=['sha512'],
    ) == DEFAULTS[:-1]
    assert run_checksums(pulp_allowed_content_checksums_reset=True) == DEFAULTS
    assert run_checksums(pulp_allowed_content_checksums_remove=DEFAULTS) == []
    assert run_checksums() == []


def test_saved_checksum_policy_excludes_required_algorithms(run_checksums, tmp_path):
    state_file = tmp_path / 'state' / STATE_FILE
    state_file.parent.mkdir()
    state_file.write_text(yaml.safe_dump({
        'pulp_allowed_content_checksums': ['md5', 'sha256', 'sha512'],
    }))
    assert run_checksums() == ['md5', 'sha512']


def test_invalid_checksum_policy_preserves_saved_state(run_checksums, tmp_path):
    run_checksums()
    state_file = tmp_path / 'state' / STATE_FILE
    original = state_file.read_bytes()
    with pytest.raises(subprocess.CalledProcessError):
        run_checksums(pulp_allowed_content_checksums_add=['sha999'])
    assert state_file.read_bytes() == original
