"""Check Packit component selection locally without building images or using VMs."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import obsah
import pytest
import yaml
from obsah.constraints import validate_constraints

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def fake_dnf(tmp_path, monkeypatch):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    executable = bin_dir / 'dnf'
    shutil.copyfile(Path(__file__).parent / 'helpers/dnf.py', executable)
    executable.chmod(0o755)
    log = tmp_path / 'dnf-calls.jsonl'
    monkeypatch.setenv('PATH', f'{bin_dir}:{os.environ["PATH"]}')
    monkeypatch.setenv('DNF_LOG', str(log))
    return log


@pytest.fixture
def packit_parser(monkeypatch, tmp_path):
    monkeypatch.setenv('OBSAH_DATA', str(ROOT / 'development'))
    monkeypatch.setenv('OBSAH_STATE', str(tmp_path))
    monkeypatch.setenv('OBSAH_PERSIST_PARAMS', 'false')
    return obsah.obsah_argument_parser(obsah.ApplicationConfig, targets=[])


@pytest.mark.parametrize(
    ('cli_args', 'image_vars', 'repository', 'base_image', 'target_image'),
    [
        (['--pr', '100'], {}, 'foreman',
         'quay.io/foreman/foreman:nightly', 'quay.io/foreman/foreman:nightly'),
        (['--component', 'foreman-proxy', '--pr', '100'], {}, 'smart-proxy',
         'quay.io/foreman/foreman-proxy:nightly', 'quay.io/foreman/foreman-proxy:nightly'),
        (['--component', 'foreman-proxy', '--pr', '100'],
         {'foreman_proxy_container_image': 'registry.example.com/proxy', 'foreman_proxy_container_tag': 'custom'},
         'smart-proxy', 'registry.example.com/proxy:custom', 'registry.example.com/proxy:custom'),
        (['--component', 'foreman-proxy', '--pr', '100', '--repo-org', 'example',
          '--repo-name', 'smart_proxy_ansible', '--base-image', 'registry.example.com/proxy:base'],
         {}, 'smart_proxy_ansible', 'registry.example.com/proxy:base', 'quay.io/foreman/foreman-proxy:nightly'),
    ],
    ids=['foreman-default', 'proxy-default', 'configured-image', 'plugin-base-override'],
)
def test_component_image_selection(packit_parser, tmp_path, cli_args, image_vars, repository, base_image, target_image):
    organization = 'example' if '--repo-org' in cli_args else 'theforeman'
    _check_selection(packit_parser, tmp_path, cli_args, image_vars,
                     [f'{organization}-{repository}-100'], base_image, target_image)


def _check_selection(parser, tmp_path, cli_args, image_vars, projects, base_image, target_image, succeeds=True):
    if not shutil.which('ansible-playbook'):
        pytest.skip('ansible-playbook is required')
    args = parser.parse_args(['deploy-packit'] + cli_args)
    assert not validate_constraints(args.playbook.metadata, args)
    builder_defaults = yaml.safe_load((ROOT / 'development/roles/deploy_packit/defaults/main.yaml').read_text())
    builder_defaults['deploy_packit_component'] = '{{ deploy_packit_request_component }}'
    variables = yaml.safe_load((ROOT / 'src/vars/images.yml').read_text())
    variables.update(image_vars)
    cli_variables = {key: value for key, value in vars(args).items()
                     if key.startswith('deploy_packit_') and value is not None}
    variables['expected_projects'] = projects
    variables['expected_base_image'] = base_image
    variables['expected_target_image'] = target_image
    playbook = tmp_path / 'check-component.yaml'
    playbook.write_text(yaml.safe_dump([{
        'hosts': 'localhost',
        'gather_facts': False,
        'vars': variables,
        'tasks': [{
            'name': 'Parse the requested projects',
            'ansible.builtin.import_tasks': str(ROOT / 'development/playbooks/deploy-packit/tasks/requests.yaml'),
        }, {
            'name': 'Check selected image and repository',
            'vars': builder_defaults,
            'ansible.builtin.assert': {
                'that': [
                    'deploy_packit_requests[deploy_packit_request_component] == expected_projects',
                    'deploy_packit_base_image == expected_base_image',
                    'deploy_packit_target_image == expected_target_image',
                ],
            },
        }],
    }]))
    result = subprocess.run(
        ['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(playbook), '-e', json.dumps(cli_variables)],
        env=os.environ | {'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible')},
        capture_output=True,
        text=True,
    )
    assert (result.returncode == 0) == succeeds, result.stdout + result.stderr


def test_legacy_urls_select_proxy_core_and_plugins(packit_parser, tmp_path):
    _check_selection(packit_parser, tmp_path, [
        '--component', 'foreman-proxy',
        '--pr-url', 'https://github.com/theforeman/smart-proxy/pull/100',
        '--pr-url', 'https://github.com/example/smart_proxy_ansible/pull/200/',
    ], {}, ['theforeman-smart-proxy-100', 'example-smart_proxy_ansible-200'],
        'quay.io/foreman/foreman-proxy:nightly', 'quay.io/foreman/foreman-proxy:nightly')


@pytest.mark.parametrize('extra_args', [
    ['--pr', '100'], ['--repo-org', 'example'], ['--repo-name', 'foreman_ansible'],
])
def test_pull_request_urls_reject_repository_overrides(packit_parser, extra_args):
    args = packit_parser.parse_args([
        'deploy-packit', '--pr-url', 'https://github.com/theforeman/foreman/pull/100',
    ] + extra_args)
    assert validate_constraints(args.playbook.metadata, args)


def test_every_pull_request_url_is_validated(packit_parser, tmp_path):
    _check_selection(packit_parser, tmp_path, [
        '--pr-url', 'https://github.com/theforeman/foreman/pull/100',
        '--pr-url', 'https://github.com/invalid organization/foreman_ansible/pull/200',
    ], {}, [], '', '', succeeds=False)


@pytest.mark.parametrize(('component', 'image_option', 'reference'), [
    ('foreman', 'deploy_packit_foreman_image', 'localhost:5000/test/foreman:pr-160'),
    ('foreman-proxy', 'deploy_packit_proxy_image', 'quay.io/test/proxy@sha256:' + 'a' * 64),
])
def test_image_only_preparation_skips_packit_build(tmp_path, component, image_option, reference):
    role = ROOT / 'development/roles/deploy_packit'
    tasks = yaml.safe_load((role / 'tasks/main.yaml').read_text())
    # Stub Podman/package operations, preserving the role's actual arguments and conditions.
    for task in tasks:
        if 'ansible.builtin.package' in task:
            task.pop('ansible.builtin.package')
            task['ansible.builtin.debug'] = {'msg': 'Podman available'}
        elif 'containers.podman.podman_image' in task:
            pull = task.pop('containers.podman.podman_image')
            task['ansible.builtin.assert'] = {
                'that': ['selected_image == expected_image', 'force_pull', 'pull_policy == "always"',
                         'selected_auth == expected_auth if expected_auth else selected_auth == omit'],
            }
            task['vars'] = {'selected_image': pull['name'], 'force_pull': pull['force'], 'pull_policy': pull['pull_policy'],
                            'selected_auth': pull['auth_file']}
        elif 'containers.podman.podman_tag' in task:
            tag = task.pop('containers.podman.podman_tag')
            task['ansible.builtin.assert'] = {
                'that': ['source == expected_image', 'targets == [expected_target]'], 'success_msg': 'IMAGE TAGGED',
            }
            task['vars'] = {'source': tag['image'], 'targets': tag['target_names']}
        elif 'containers.podman.podman_image_info' in task:
            task.pop('containers.podman.podman_image_info')
            task['ansible.builtin.fail'] = {'msg': 'Image-only preparation must not inspect the build user'}
        elif 'block' in task:
            task['block'] = [{'ansible.builtin.fail': {'msg': 'Image-only preparation must not build a Containerfile'}}]
            task.pop('always')
    variables = yaml.safe_load((role / 'defaults/main.yaml').read_text())
    variables.update(yaml.safe_load((ROOT / 'src/vars/images.yml').read_text()))
    variables.update({
        'deploy_packit_component': component, image_option: reference, 'expected_image': reference,
        'expected_target': f'quay.io/foreman/{component}:nightly',
        'deploy_packit_pull': True, 'deploy_packit_show_next_step': False,
        'ansible_become': False, 'images_registry_auth_file': str(tmp_path / 'auth.json'),
        'expected_auth': str(tmp_path / 'auth.json') if component == 'foreman' else '',
    })
    if component == 'foreman':
        (tmp_path / 'auth.json').write_text('{}')
    playbook = tmp_path / 'image-only.yaml'
    playbook.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'gather_facts': False, 'vars': variables, 'tasks': tasks,
    }]))
    result = subprocess.run(
        ['ansible-playbook', '-i', 'localhost,', '-c', 'local', str(playbook)],
        env=os.environ | {'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible'), 'ANSIBLE_STDOUT_CALLBACK': 'default'},
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'IMAGE TAGGED' in result.stdout


@pytest.mark.parametrize('failure', [None, 'enable', 'query-second', 'empty-second', 'upgrade'])
def test_repositories_upgrade_in_one_transaction(fake_dnf, failure):
    """Execute the Containerfile's RPM commands with a DNF stub that records calls."""
    containerfile = (ROOT / 'development/roles/deploy_packit/files/Containerfile').read_text()
    command = 'set -e && ' + containerfile.split('RUN set -e && ', 1)[1].split('\nUSER ', 1)[0]
    result = subprocess.run(
        ['/bin/sh', '-c', command],
        env=os.environ | {
            'DNF_FAILURE': failure or '',
            'PACKIT_PROJECTS': 'theforeman-smart-proxy-100 example-smart_proxy_ansible-200',
        },
        capture_output=True, text=True,
    )
    calls = [json.loads(line) for line in fake_dnf.read_text().splitlines()]
    if failure:
        assert result.returncode != 0, result.stdout + result.stderr
        assert ['clean', 'all'] not in calls
        if failure != 'upgrade':
            assert not any('upgrade' in call for call in calls)
        if failure == 'empty-second':
            assert 'No packages found in packit/example-smart_proxy_ansible-200' in result.stderr
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert calls[:2] == [
            ['copr', 'enable', '-y', 'packit/theforeman-smart-proxy-100', 'rhel-10-x86_64'],
            ['copr', 'enable', '-y', 'packit/example-smart_proxy_ansible-200', 'rhel-10-x86_64'],
        ]
        queries = [call for call in calls if 'repoquery' in call]
        assert len(queries) == 2
        assert '--repo=copr:copr.fedorainfracloud.org:packit:theforeman-smart-proxy-100' in queries[0]
        assert '--repo=copr:copr.fedorainfracloud.org:packit:example-smart_proxy_ansible-200' in queries[1]
        assert all('--nevra' in query for query in queries)
        assert [call for call in calls if 'upgrade' in call] == [[
            'upgrade', '-y', '--best', 'foreman-proxy-0:5.2.0-0.pr100.noarch',
            'rubygem-smart_proxy_ansible-0:3.0.0-0.pr200.noarch',
        ]]
