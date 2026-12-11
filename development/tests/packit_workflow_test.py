"""Exercise the shared Packit workflow without building images or changing services."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import obsah
import pytest
import yaml
from obsah.constraints import validate_constraints

ROOT = Path(__file__).resolve().parents[2]
FOREMAN = 'https://github.com/theforeman/foreman/pull/100'
PROXY = 'https://github.com/theforeman/smart-proxy/pull/200'
FOREMAN_PLUGIN = 'https://github.com/theforeman/foreman_ansible/pull/300'
PROXY_PLUGIN = 'https://github.com/theforeman/smart_proxy_ansible/pull/400'
FOREMAN_IMAGE = 'localhost:5000/test/foreman:pull-request-160'
PROXY_IMAGE = 'quay.io/foreman/stage/foreman-proxy@sha256:' + 'a' * 64


@pytest.fixture
def parser(monkeypatch, tmp_path):
    monkeypatch.setenv('OBSAH_DATA', str(ROOT / 'development'))
    monkeypatch.setenv('OBSAH_STATE', str(tmp_path))
    monkeypatch.setenv('OBSAH_PERSIST_PARAMS', 'false')
    return obsah.obsah_argument_parser(obsah.ApplicationConfig, targets=[])


@pytest.mark.parametrize(('command', 'options', 'expected'), [
    ('deploy-proxy-packit', ['--pr', '200', '--base-image', PROXY_IMAGE], {'foreman-proxy': PROXY_IMAGE}),
    ('deploy-packit', ['--component', 'foreman-proxy', '--pr', '200', '--base-image', PROXY_IMAGE,
                      '--foreman-pr-url', FOREMAN], {'foreman': '', 'foreman-proxy': PROXY_IMAGE}),
])
def test_discovery_request_preserves_component_and_explicit_base(parser, tmp_path, command, options, expected):
    args = parser.parse_args([command] + options)
    assert not validate_constraints(args.playbook.metadata, args)
    variables = json.loads(obsah.generate_ansible_args('unused', args, parser.obsah_arguments)[-1])
    variables['deploy_packit_deployment'] = 'proxy' if command == 'deploy-proxy-packit' else 'server'
    variables['expected_images'] = expected
    defaults = yaml.safe_load((ROOT / 'development/roles/deploy_packit/defaults/main.yaml').read_text())
    discovery = yaml.safe_load((ROOT / 'development/roles/deploy_packit/tasks/discover.yaml').read_text())
    playbook = tmp_path / 'request.yaml'
    playbook.write_text(yaml.safe_dump([{
        'hosts': 'localhost', 'gather_facts': False,
        'vars': {'deploy_packit_component_images': defaults['deploy_packit_component_images']},
        'vars_files': [str(ROOT / 'src/vars/images.yml')],
        'tasks': [
            {'name': 'Normalize actual options', 'ansible.builtin.import_tasks': str(
                ROOT / 'development/playbooks/deploy-packit/tasks/requests.yaml')},
            {'name': 'Initialize request', 'ansible.builtin.set_fact': {'deploy_packit_discovery_components': {}}},
            next(task for task in discovery if task['name'] == 'Select components to inspect'),
            {'name': 'Check discovery request', 'ansible.builtin.assert': {'that': [
                'deploy_packit_discovery_components.keys() | sort == expected_images.keys() | sort',
            ]}},
            {'name': 'Check selected images', 'ansible.builtin.assert': {'that': [
                'deploy_packit_discovery_components[item.key].image == item.value',
                'deploy_packit_discovery_components[item.key].fallback == "quay.io/foreman/" ~ item.key ~ ":nightly"',
            ]}, 'loop': '{{ expected_images | dict2items }}'},
        ],
    }]))
    result = subprocess.run([
        'ansible-playbook', '-i', 'localhost,', '-c', 'local', str(playbook), '-e', json.dumps(variables),
    ], env=os.environ | {'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible')}, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture
def run_workflow(parser, tmp_path):
    """Run the public playbook composition, replacing remote role operations."""
    def run(command, options, projects, images=None, fail_build=False):
        return _run_workflow(parser, tmp_path, command, options, projects, images or {}, fail_build)

    return run


def _run_workflow(parser, tmp_path, command, options, projects, images, fail_build):
    proxy = command == 'deploy-proxy-packit'
    arguments = [command] + options
    action = 'deploy' if '--deploy' in options else 'apply' if '--apply' in options else 'prepare'
    target = options[options.index('--target-host') + 1] if '--target-host' in options else 'proxy' if proxy else 'quadlet'
    expected_bases = {name: images.get(name, f'quay.io/foreman/{name}:nightly') for name in projects}
    args = parser.parse_args(arguments)
    assert not validate_constraints(args.playbook.metadata, args)
    variables = json.loads(obsah.generate_ansible_args('unused', args, parser.obsah_arguments)[-1])
    variables['stub_build_fails'] = fail_build
    variables['stub_expected_bases'] = expected_bases
    variables['stub_projects'] = projects
    variables['stub_target'] = target
    variables['stub_plan'] = {
        'components': {key: {
            'base': base, 'target': f'quay.io/foreman/{key}:nightly', 'existing': action == 'apply',
            'auth_file': '/tmp/no-auth', 'local_base': False,
        } for key, base in expected_bases.items()},
        'lifecycle': {}, 'deployment': 'proxy' if proxy else 'server',
    }
    role = tmp_path / 'roles/deploy_packit/tasks'
    role.mkdir(parents=True)
    (role / 'workflow.yaml').write_text((ROOT / 'development/roles/deploy_packit/tasks/workflow.yaml').read_text())
    (role / 'discover.yaml').write_text(yaml.safe_dump([{
        'name': 'Stub remote discovery', 'ansible.builtin.set_fact': {'deploy_packit_plan': '{{ stub_plan }}'},
    }]))
    (role / 'apply.yaml').write_text(yaml.safe_dump([{
        'name': 'Record lifecycle invocation', 'ansible.builtin.debug': {'msg': 'APPLY {{ deploy_packit_action }}'},
        'when': 'deploy_packit_action != "prepare"',
    }]))
    (role / 'verify.yaml').write_text(yaml.safe_dump([{
        'name': 'Record verification', 'ansible.builtin.debug': {'msg': 'VERIFY CALLED'},
    }]))
    defaults = role.parent / 'defaults'
    defaults.mkdir()
    (defaults / 'main.yaml').write_text((ROOT / 'development/roles/deploy_packit/defaults/main.yaml').read_text())
    (role / 'main.yaml').write_text(yaml.safe_dump([
        {'name': 'Check builder mode', 'ansible.builtin.assert': {'that': [
            'inventory_hostname == stub_target',
            'groups["forge_packit_targets"] == [stub_target]',
            'deploy_packit_pull == (deploy_packit_deploy | default(false) and not stub_plan.components[deploy_packit_component].existing)',
            'deploy_packit_projects == stub_projects[deploy_packit_component]',
            'deploy_packit_component == deploy_packit_request.key',
            'deploy_packit_base_image == stub_expected_bases[deploy_packit_request.key]',
            'deploy_packit_target_image == "quay.io/foreman/" ~ deploy_packit_request.key ~ ":nightly"',
        ]}},
        {'name': 'Record preparation', 'ansible.builtin.debug': {'msg': 'PREPARE {{ deploy_packit_component }}'}},
        {'name': 'Simulate a build failure', 'ansible.builtin.fail': {'msg': 'Build failed'},
         'when': 'stub_build_fails and deploy_packit_component == "foreman-proxy"'},
    ]))
    inventory = tmp_path / 'inventory.yaml'
    hosts = ('localhost', 'quadlet', 'proxy')
    inventory.write_text(yaml.safe_dump({'all': {
        'hosts': {name: {'ansible_connection': 'local'} for name in hosts},
        'vars': {'ansible_connection': 'local', 'ansible_python_interpreter': sys.executable, 'ansible_become': False},
    }}))
    deployment = tmp_path / 'deployment.yaml'
    deployment.write_text(yaml.safe_dump([{
        'hosts': 'proxy' if proxy else 'quadlet', 'gather_facts': False,
        'tasks': [{'name': 'Record deployment', 'ansible.builtin.debug': {'msg': 'DEPLOY CALLED'}}],
    }]))
    # Replace only the external deployment boundary; reuse the actual composition and builder workflow.
    entry = yaml.safe_load((ROOT / f'development/playbooks/{command}/{command}.yaml').read_text())
    workflow = yaml.safe_load((ROOT / 'development/playbooks/deploy-packit/playbooks/_workflow.yaml').read_text())
    workflow[0]['tasks'][0]['ansible.builtin.import_tasks'] = str(
        ROOT / 'development/playbooks/deploy-packit/tasks/requests.yaml')
    workflow[1]['vars_files'] = [str(ROOT / 'src/vars/images.yml')]
    shared = tmp_path / 'prepare.yaml'
    shared.write_text(yaml.safe_dump(workflow))
    entry[0]['ansible.builtin.import_playbook'] = str(shared)
    entry[1]['ansible.builtin.import_playbook'] = str(deployment)
    playbook = tmp_path / 'workflow.yaml'
    playbook.write_text(yaml.safe_dump(entry))
    result = subprocess.run([
        'ansible-playbook', '-i', str(inventory), str(playbook),
        '-e', json.dumps(variables),
    ], env=os.environ | {
        'ANSIBLE_ROLES_PATH': str(tmp_path / 'roles'),
        'ANSIBLE_STDOUT_CALLBACK': 'default',
        'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible'),
    }, capture_output=True, text=True)
    output = result.stdout + result.stderr
    assert (result.returncode != 0) == fail_build, output
    assert re.findall(r'PREPARE ([\w-]+)', output) == list(projects), output
    if fail_build:
        assert 'APPLY ' not in output
        assert 'DEPLOY CALLED' not in output
        assert 'VERIFY CALLED' not in output
        return output
    if action == 'prepare':
        assert 'APPLY ' not in output
    else:
        assert output.rindex('PREPARE ') < output.index('APPLY ' + action)
    if action == 'deploy':
        assert output.index('APPLY deploy') < output.index('DEPLOY CALLED') < output.index('VERIFY CALLED')
    else:
        assert 'DEPLOY CALLED' not in output
        assert 'VERIFY CALLED' not in output
    return output


def test_prepare_combines_legacy_and_grouped_core_and_plugin_prs(run_workflow):
    run_workflow('deploy-packit', [
        '--component', 'foreman-proxy', '--pr', '200',
        '--foreman-pr-url', FOREMAN, '--foreman-pr-url', FOREMAN_PLUGIN, '--foreman-pr-url', FOREMAN,
        '--proxy-pr-url', PROXY, '--proxy-pr-url', PROXY_PLUGIN,
    ], {'foreman': ['theforeman-foreman-100', 'theforeman-foreman_ansible-300'],
        'foreman-proxy': ['theforeman-smart-proxy-200', 'theforeman-smart_proxy_ansible-400']})


def test_deploy_prepares_both_images_and_prs_before_native_deployment(run_workflow):
    run_workflow('deploy-packit', [
        '--deploy', '--initial-admin-password', 'test-password', '--tuning', 'development',
        '--add-feature', 'foreman-proxy', '--foreman-pr-url', FOREMAN, '--proxy-pr-url', PROXY,
        '--foreman-image', FOREMAN_IMAGE, '--foreman-proxy-image', PROXY_IMAGE,
    ], {'foreman': ['theforeman-foreman-100'], 'foreman-proxy': ['theforeman-smart-proxy-200']},
        {'foreman': FOREMAN_IMAGE, 'foreman-proxy': PROXY_IMAGE})


def test_standalone_deploy_inherits_bundle_options_and_defaults_to_proxy(run_workflow):
    run_workflow('deploy-proxy-packit', [
        '--deploy', '--pr', '200', '--auth-bundle', '/tmp/auth bundle.tar.gz',
        '--foreman-fqdn', 'foreman.example.com',
    ], {'foreman-proxy': ['theforeman-smart-proxy-200']})


def test_second_component_build_failure_prevents_lifecycle_and_deployment(run_workflow):
    run_workflow('deploy-packit', [
        '--deploy', '--add-feature', 'foreman-proxy',
        '--foreman-pr-url', FOREMAN, '--proxy-pr-url', PROXY,
    ], {'foreman': ['theforeman-foreman-100'], 'foreman-proxy': ['theforeman-smart-proxy-200']},
        fail_build=True)


def test_image_only_apply_prepares_only_the_requested_component(run_workflow):
    run_workflow('deploy-packit', ['--apply', '--foreman-image', FOREMAN_IMAGE],
                 {'foreman': []}, {'foreman': FOREMAN_IMAGE})


def test_apply_accepts_a_host_outside_the_inventory(run_workflow):
    run_workflow('deploy-proxy-packit', [
        '--target-host', 'proxy.example.com', '--apply', '--proxy-pr-url', PROXY,
    ], {'foreman-proxy': ['theforeman-smart-proxy-200']})


@pytest.mark.parametrize('options', [
    [],
    ['--base-image', FOREMAN_IMAGE, '--foreman-image', FOREMAN_IMAGE],
    ['--base-image', PROXY_IMAGE, '--foreman-proxy-image', PROXY_IMAGE],
    ['--pr', '100', '--apply', '--deploy'],
])
def test_image_selection_constraints(parser, options):
    args = parser.parse_args(['deploy-packit'] + options)
    assert validate_constraints(args.playbook.metadata, args)


@pytest.mark.parametrize(('command', 'option'), [
    ('deploy', '--foreman-image'), ('deploy-proxy', '--foreman-proxy-image'),
])
def test_test_image_options_are_not_exposed_in_production(parser, monkeypatch, command, option):
    monkeypatch.setenv('OBSAH_DATA', str(ROOT / 'src'))
    production_parser = obsah.obsah_argument_parser(obsah.ApplicationConfig, targets=[])
    with pytest.raises(SystemExit):
        production_parser.parse_args([command, option, FOREMAN_IMAGE])
