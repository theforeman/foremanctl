import json
import pathlib
import shlex

import obsah
import pytest
import yaml
from foremanctl import quadlet_environment
from foremanctl import update_pulp_content_checksums

ROOT = pathlib.Path(__file__).resolve().parents[2]
SETTING = 'PULP_ALLOWED_CONTENT_CHECKSUMS'
DEFAULTS = ['sha1', 'sha224', 'sha256', 'sha384', 'sha512']
ADD = '--add-pulp-allowed-content-checksum'
REMOVE = '--remove-pulp-allowed-content-checksum'
RESET = '--reset-pulp-allowed-content-checksums'


def environment_line(value):
    # Match containers.podman's Quadlet writer, including embedded single quotes.
    return f'Environment={shlex.quote(f"{SETTING}={value}")}\n'


@pytest.mark.parametrize('value', [str(DEFAULTS), json.dumps(DEFAULTS)])
def test_quadlet_environment_reads_generated_quoting(value):
    content = '[Container]\nEnvironment=OTHER=value\n' + environment_line(value)
    assert quadlet_environment(content, SETTING) == value


def test_quadlet_environment_uses_last_assignment_in_container_section():
    content = (
        '[Unit]\n' + environment_line('["md5"]')
        + '[Container]\n' + environment_line('["sha1", "sha256"]')
        + 'Environment=OTHER=one ' + shlex.quote(f'{SETTING}=["sha256"]') + '\n'
        + '[Service]\n' + environment_line('["sha512"]')
    )
    assert yaml.safe_load(quadlet_environment(content, SETTING)) == ['sha256']


def test_quadlet_environment_handles_whitespace_continuations_and_comments():
    content = (
        '# Generated Quadlet\n[Container]\n'
        ' Environment = "PULP_ALLOWED_CONTENT_CHECKSUMS=[\'sha1\', \\\n'
        '# A comment between continued lines\n'
        '; Another comment\n'
        '  \'sha256\']"\n'
    )
    assert yaml.safe_load(quadlet_environment(content, SETTING)) == ['sha1', 'sha256']


def test_quadlet_environment_can_be_redefined_after_reset():
    content = '[Container]\n' + environment_line('["sha1", "sha256"]') + 'Environment=\n' + environment_line('["sha256"]')
    assert yaml.safe_load(quadlet_environment(content, SETTING)) == ['sha256']


@pytest.mark.parametrize('content, message', [
    ('[Container]\nEnvironment=OTHER=value\n', 'is missing'),
    ('[Service]\n' + environment_line('["sha256"]'), 'is missing'),
    ('[Container]\n' + environment_line('["sha256"]') + 'Environment=\n', 'is missing'),
    ('[Container]\nEnvironment="unterminated\n', 'Cannot parse Environment'),
    ('[Container]\nEnvironment=INVALID\n', 'Invalid Environment assignment'),
    ('[Container]\nEnvironment=OTHER=value \\', 'Unfinished continuation'),
])
def test_quadlet_environment_rejects_missing_or_malformed_configuration(content, message):
    with pytest.raises(ValueError, match=message):
        quadlet_environment(content, SETTING)


@pytest.mark.parametrize('current, additions, removals, expected', [
    (DEFAULTS, [], [], DEFAULTS),
    (DEFAULTS, ['md5'], [], DEFAULTS + ['md5']),
    (DEFAULTS, [], ['sha1'], DEFAULTS[1:]),
    (DEFAULTS, ['md5'], ['sha1'], DEFAULTS[1:] + ['md5']),
    (DEFAULTS, ['sha1', 'sha256'], ['md5'], DEFAULTS),
    (DEFAULTS, [], ['sha1', 'sha224', 'sha384', 'sha512'], ['sha256']),
    (['sha256'], [], [], ['sha256']),
    (['sha256'], ['sha1', 'sha1', 'md5'], [], ['sha256', 'sha1', 'md5']),
    (['sha512', 'sha256', 'md5'], [], ['md5', 'md5'], ['sha512', 'sha256']),
])
def test_update_pulp_content_checksums(current, additions, removals, expected):
    original = [list(values) for values in (current, additions, removals)]
    assert update_pulp_content_checksums(current, additions, removals) == expected
    assert [current, additions, removals] == original


def test_checksum_changes_can_be_reversed():
    allowed = update_pulp_content_checksums(DEFAULTS, ['md5'], ['sha1'])
    allowed = update_pulp_content_checksums(allowed, ['sha1'], ['md5'])
    assert set(allowed) == set(DEFAULTS)
    assert update_pulp_content_checksums(allowed, [], []) == allowed


@pytest.mark.parametrize('current, additions, removals, message', [
    (DEFAULTS, [], ['sha256'], 'Cannot remove sha256'),
    (DEFAULTS, ['md5'], ['md5'], 'Cannot add and remove'),
    (['sha1'], ['sha256'], [], 'configured Pulp content checksums must include sha256'),
    ([], [], [], 'configured Pulp content checksums must include sha256'),
    (['sha256', 'unknown'], [], [], 'Configured checksums contain unsupported'),
    (DEFAULTS, ['unknown'], [], 'Checksum additions contain unsupported'),
    (DEFAULTS, [], ['unknown'], 'Checksum removals contain unsupported'),
    ('sha256', [], [], 'Configured checksums must be a list'),
    (None, [], [], 'Configured checksums must be a list'),
    ({'sha256': True}, [], [], 'Configured checksums must be a list'),
    ([['sha256']], [], [], 'Configured checksums must be a list'),
    ([True, 'sha256'], [], [], 'Configured checksums must be a list'),
    (DEFAULTS, 'md5', [], 'Checksum additions must be a list'),
    (DEFAULTS, [], None, 'Checksum removals must be a list'),
])
def test_update_pulp_content_checksums_rejects_invalid_changes(current, additions, removals, message):
    with pytest.raises(ValueError, match=message):
        update_pulp_content_checksums(current, additions, removals)


@pytest.fixture
def checksum_cli(monkeypatch, tmp_path):
    monkeypatch.setenv('OBSAH_DATA', str(ROOT / 'src'))
    monkeypatch.setenv('OBSAH_STATE', str(tmp_path))
    monkeypatch.setenv('OBSAH_PERSIST_PARAMS', 'true')
    return tmp_path


@pytest.mark.parametrize('command', ['deploy', 'deploy-proxy'])
def test_checksum_cli_collects_repeatable_operations(checksum_cli, command):
    parser = obsah.obsah_argument_parser(targets=[])
    args = parser.parse_args([command, ADD, 'md5', ADD, 'sha1', ADD, 'md5', REMOVE, 'sha384', REMOVE, 'sha512'])
    assert args.pulp_content_checksums_to_add == ['md5', 'sha1']
    assert args.pulp_content_checksums_to_remove == ['sha384', 'sha512']


@pytest.mark.parametrize('command', ['deploy', 'deploy-proxy'])
@pytest.mark.parametrize('changes', [[], [ADD, 'md5', REMOVE, 'sha1']])
def test_checksum_cli_accepts_explicit_reset(checksum_cli, command, changes):
    parser = obsah.obsah_argument_parser(targets=[])
    args = parser.parse_args([command, RESET] + changes)
    args = obsah.reset_args(obsah.ApplicationConfig, args.playbook.metadata, args)
    assert args.pulp_content_checksums_reset is True
    extra_vars = json.loads(obsah.generate_ansible_args('inventory', args, parser.obsah_arguments)[-1])
    assert extra_vars['pulp_content_checksums_reset'] is True
    if changes:
        assert extra_vars['pulp_content_checksums_to_add'] == ['md5']
        assert extra_vars['pulp_content_checksums_to_remove'] == ['sha1']


@pytest.mark.parametrize('flag', [ADD, REMOVE])
@pytest.mark.parametrize('value', ['', 'sha256,sha512', 'unknown', 'SHA256'])
def test_checksum_cli_rejects_invalid_names(checksum_cli, flag, value):
    parser = obsah.obsah_argument_parser(targets=[])
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(['deploy', flag, value])
    assert exc.value.code == 2


@pytest.mark.parametrize('reset_args', [[], [RESET]])
def test_checksum_cli_rejects_sha256_removal(checksum_cli, reset_args):
    parser = obsah.obsah_argument_parser(targets=[])
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(['deploy', REMOVE, 'sha256'] + reset_args)
    assert exc.value.code == 2


def test_checksum_cli_does_not_replay_operations_or_forward_legacy_list(checksum_cli):
    parameters = checksum_cli / 'parameters.yaml'
    parameters.write_text(yaml.safe_dump({'pulp_allowed_content_checksums': ['sha256']}), encoding='utf-8')
    parser = obsah.obsah_argument_parser(targets=[])
    args = parser.parse_args(['deploy', ADD, 'md5', REMOVE, 'sha1', RESET])
    args = obsah.reset_args(obsah.ApplicationConfig, args.playbook.metadata, args)
    extra_vars = json.loads(obsah.generate_ansible_args('inventory', args, parser.obsah_arguments)[-1])
    assert extra_vars['pulp_content_checksums_reset'] is True
    assert extra_vars['pulp_content_checksums_to_add'] == ['md5']
    assert extra_vars['pulp_content_checksums_to_remove'] == ['sha1']
    assert 'pulp_allowed_content_checksums' not in extra_vars

    obsah.persist_args(obsah.ApplicationConfig, args, parser.obsah_dont_persist)
    persisted = yaml.safe_load(parameters.read_text(encoding='utf-8'))
    assert 'pulp_content_checksums_reset' not in persisted
    assert 'pulp_content_checksums_to_add' not in persisted
    assert 'pulp_content_checksums_to_remove' not in persisted

    parser = obsah.obsah_argument_parser(targets=[])
    args = parser.parse_args(['deploy'])
    extra_vars = json.loads(obsah.generate_ansible_args('inventory', args, parser.obsah_arguments)[-1])
    assert 'pulp_allowed_content_checksums' not in extra_vars
    assert 'pulp_content_checksums_reset' not in extra_vars
    assert 'pulp_content_checksums_to_add' not in extra_vars
    assert 'pulp_content_checksums_to_remove' not in extra_vars


def test_checksum_cli_no_longer_accepts_csv_option(checksum_cli):
    parser = obsah.obsah_argument_parser(targets=[])
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(['deploy', '--pulp-allowed-content-checksums', 'sha256'])
    assert exc.value.code == 2
