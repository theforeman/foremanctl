"""Run the real lifecycle tasks with systemd/Podman/HTTP boundaries replaced.

File ownership, atomic copies, conditions and task ordering
execute through Ansible. No real containers or services are operated here.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
BASE = 'b' * 64
PREPARED = 'c' * 64
REFERENCE = 'registry.example.com/product/foreman@sha256:' + 'a' * 64
TARGET = 'localhost/foremanctl-packit/foreman:test'


@pytest.fixture
def workflow(tmp_path):
    role = tmp_path / 'roles/deploy_packit'
    shutil.copytree(ROOT / 'development/roles/deploy_packit', role)
    fixture = tmp_path / 'runtime.json'
    quadlets = tmp_path / 'quadlets'
    quadlets.mkdir()
    binding = quadlets / 'foreman.container.d/zz-foremanctl-packit.conf'
    consumers = [{'unit': name + '.service', 'quadlet': name + '.container', 'source_path': str(quadlets / (name + '.container')),
                  'container': name, 'running': True, 'oneshot': False, 'reference': REFERENCE, 'pull': ''}
                 for name in ('foreman', 'dynflow-sidekiq@worker')]
    fixture.write_text(json.dumps({
        'calls': [], 'reference': REFERENCE, 'target': TARGET, 'binding': str(binding),
        'images': {REFERENCE: BASE, TARGET: PREPARED, BASE: BASE, PREPARED: PREPARED},
        'component': {'component': 'foreman', 'existing': True, 'reference': REFERENCE, 'base': BASE, 'source': REFERENCE,
                      'local_base': True, 'target': TARGET,
                      'auth_file': '/etc/product-auth.json', 'consumers': consumers},
        'lifecycle': {'exists': True,
                      'migration_units': {'foreman-db-migrate.service': True, 'foreman-db-migration-check.service': True},
                      'services': [{'unit': 'foreman.service', 'active': True}], 'containers': ['foreman'],
                      'activators': ['foreman.socket', 'foreman-recurring@sync.timer'], 'backends': ['postgresql.service']},
    }))
    shutil.copyfile(Path(__file__).parent / 'helpers/packit_runtime.py', role / 'library/packit_test_boundary.py')
    boundaries = {'ansible.builtin.command': 'command', 'ansible.builtin.systemd_service': 'systemd',
                  'ansible.builtin.uri': 'uri', 'ansible.builtin.wait_for': 'wait', 'packit_quadlet_info': 'info'}

    def replace(tasks):
        for task in tasks:
            for branch in ('block', 'rescue', 'always'):
                if branch in task:
                    replace(task[branch])
            for name, kind in boundaries.items():
                if name in task:
                    task['packit_test_boundary'] = {'fixture': str(fixture), 'kind': kind, 'arguments': task.pop(name)}
            if 'retries' in task:
                task.update(retries=1, delay=0)

    prepared = yaml.safe_load((role / 'tasks/main.yaml').read_text())[-3:-1]
    (role / 'tasks/prepared.yaml').write_text(yaml.safe_dump(prepared))
    for path in (role / 'tasks').glob('*.yaml'):
        tasks = yaml.safe_load(path.read_text())
        replace(tasks)
        path.write_text(yaml.safe_dump(tasks))
    variables = {'ansible_connection': 'local', 'ansible_python_interpreter': sys.executable, 'ansible_become': False,
                 'deploy_packit_deployment': 'server',
                 'deploy_packit_quadlet_dir': str(quadlets), 'deploy_packit_request_component': 'foreman',
                 'deploy_packit_requests': {'foreman': ['theforeman-foreman-100']},
                 'deploy_packit_images': {'foreman': ''}, 'deploy_packit_show_next_step': False}

    def run(mode='apply', **updates):
        component = updates.pop('component_name', 'foreman')
        deployment = updates.pop('deployment', 'proxy' if component == 'foreman-proxy' else 'server')
        expected_base = updates.pop('expected_base', BASE)
        current = json.loads(fixture.read_text())
        current.update(updates)
        fixture.write_text(json.dumps(current))
        variables.update(deploy_packit_action=mode, deploy_packit_component=component,
                         deploy_packit_deployment=deployment,
                         deploy_packit_request_component=component, deploy_packit_requests={component: ['test-100']},
                         deploy_packit_images={component: ''}, expected_base=expected_base)
        tasks = [{'name': 'Discover', 'ansible.builtin.include_role': {'name': 'deploy_packit', 'tasks_from': 'discover.yaml'}}]
        tasks.append({'name': 'Check effective registry auth', 'ansible.builtin.assert': {'that': [
            'deploy_packit_plan.components[deploy_packit_component].auth_file == "/etc/product-auth.json"',
            'deploy_packit_plan.components[deploy_packit_component].base == expected_base',
        ]}})
        tasks.append({'name': 'Inspect prepared image', 'ansible.builtin.include_role': {
            'name': 'deploy_packit', 'tasks_from': 'prepared.yaml'}})
        tasks.append({'name': 'Apply', 'ansible.builtin.include_role': {'name': 'deploy_packit', 'tasks_from': 'apply.yaml'}})
        playbook = tmp_path / 'workflow.yaml'
        playbook.write_text(yaml.safe_dump([{'hosts': 'localhost', 'gather_facts': False, 'vars': variables,
                                           'vars_files': [str(ROOT / 'src/vars/images.yml')], 'tasks': tasks}]))
        result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook), '-e', json.dumps(variables)], capture_output=True, text=True,
                                env=os.environ | {'ANSIBLE_ROLES_PATH': str(tmp_path / 'roles'),
                                                  'ANSIBLE_STDOUT_CALLBACK': 'default',
                                                  'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible')})
        (tmp_path / 'ansible-output.log').write_text(result.stdout + result.stderr)
        result.stdout = result.stdout[-7000:]
        return result, json.loads(fixture.read_text())

    run.binding, run.fixture = binding, fixture
    return run


@pytest.mark.parametrize(('mode', 'status'), [('prepare', 0), ('deploy', 0), ('apply', 1)])
def test_actual_lifecycle_tasks_preserve_order_and_verify_identity(workflow, mode, status):
    data = json.loads(workflow.fixture.read_text())
    if mode == 'apply':
        data['lifecycle']['services'][0]['active'] = False
    result, state = workflow(mode=mode, migration_status=status, stopped=mode == 'apply', lifecycle=data['lifecycle'])
    assert result.returncode == 0, result.stdout + result.stderr
    calls = state['calls']
    stops = [i for i, c in enumerate(calls) if c['arguments'].get('argv', [])[:2] == ['systemctl', 'stop']]
    starts = [i for i, c in enumerate(calls) if c['arguments'].get('argv', [])[:2] == ['systemctl', 'start']]
    assert bool(stops) == (mode != 'prepare')
    assert bool(starts) == (mode == 'apply')
    if stops:
        assert any(c['arguments'].get('argv', [])[-1:] == [TARGET] for c in calls[:stops[0]])
        assert workflow.binding.exists()
        assert state['running_id'] == PREPARED if starts else state['stopped']
        assert 'foreman.socket' in calls[stops[0]]['arguments']['argv']
        assert 'foreman-recurring@sync.timer' in calls[stops[0]]['arguments']['argv']
        if starts:
            assert 'foreman.service' in calls[starts[0]]['arguments']['argv']
            assert 'dynflow-sidekiq@worker.service' in calls[starts[0]]['arguments']['argv']
    else:
        assert not workflow.binding.exists()
    migrations = [c for c in calls if c['arguments'].get('name') == 'foreman-db-migrate.service']
    assert bool(migrations) == (mode == 'apply' and status == 1)
    if mode == 'apply':
        assert all(c['arguments']['state'] == 'restarted' for c in calls
                   if c['arguments'].get('name', '').startswith('foreman-db-'))


@pytest.mark.parametrize('failure', ['migration_fails', 'wrong_live_binding', 'move_after_record'])
def test_failures_do_not_restart_application(workflow, failure):
    result, state = workflow(mode='apply', migration_status=1, **{failure: True})
    assert result.returncode != 0, result.stdout
    assert not any(c['arguments'].get('argv', [])[:2] == ['systemctl', 'start'] for c in state['calls'])
    assert state.get('stopped', False) == (failure != 'move_after_record')
    if failure == 'wrong_live_binding':
        assert workflow.binding.exists()


def test_reapplying_updated_build_uses_current_image_and_retains_auth(workflow):
    result, state = workflow()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not any(c['arguments'].get('name') == 'foreman-db-migrate.service' for c in state['calls'])
    assert any(c['arguments'].get('name') == 'foreman-db-migration-check.service' for c in state['calls'])
    updated = 'd' * 64
    result, state = workflow(expected_base=PREPARED, new_prepared_id=updated)
    assert result.returncode == 0, result.stdout + result.stderr
    assert state['running_id'] == updated
    assert 'REGISTRY_AUTH_FILE=/etc/product-auth.json' in workflow.binding.read_text()


def test_apply_leaves_forking_recurring_jobs_to_their_timers(workflow):
    data = json.loads(workflow.fixture.read_text())
    service = 'foreman-recurring@monthly.service'
    timer = 'foreman-recurring@monthly.timer'
    job = dict(data['component']['consumers'][0])
    job.update(unit=service, quadlet='foreman-recurring@monthly.container',
               container='foreman-recurring-monthly', running=True, oneshot=False)
    data['component']['consumers'].append(job)
    data['lifecycle']['services'].append({'unit': service, 'active': True})
    data['lifecycle']['activators'].append(timer)
    workflow.fixture.write_text(json.dumps(data))
    result, state = workflow()
    assert result.returncode == 0, result.stdout + result.stderr
    start = next(c['arguments']['argv'] for c in state['calls']
                 if c['arguments'].get('argv', [])[:2] == ['systemctl', 'start'])
    assert service not in start
    assert timer in start
    assert not any(c['arguments'].get('argv', [])[:3] == ['podman', 'container', 'inspect']
                   and c['arguments']['argv'][-1] == job['container'] for c in state['calls'])
    binding = workflow.binding.parent.parent / 'foreman-recurring@monthly.container.d/zz-foremanctl-packit.conf'
    assert 'Image=' + TARGET in binding.read_text()


def test_local_proxy_update_keeps_configuration_and_skips_foreman_migrations(workflow):
    data = json.loads(workflow.fixture.read_text())
    consumer = data['component']['consumers'][0]
    consumer.update(unit='foreman-proxy.service', quadlet='foreman-proxy.container', container='foreman-proxy')
    data['component']['consumers'] = [consumer]
    data['lifecycle']['migration_units'] = {}
    data['lifecycle']['services'] = [{'unit': 'foreman-proxy.service', 'active': True}]
    workflow.binding = workflow.binding.parent.parent / 'foreman-proxy.container.d/zz-foremanctl-packit.conf'
    data['binding'] = str(workflow.binding)
    workflow.fixture.write_text(json.dumps(data))
    result, state = workflow(component_name='foreman-proxy', deployment='server')
    assert result.returncode == 0, result.stdout + result.stderr
    assert state['running_id'] == PREPARED
    assert not any(c['arguments'].get('name', '').startswith('foreman-db-') for c in state['calls'])
    assert any(c['kind'] == 'uri' for c in state['calls'])


@pytest.mark.parametrize('symlink', [False, True])
def test_unowned_binding_is_rejected_before_preparation(workflow, tmp_path, symlink):
    workflow.binding.parent.mkdir()
    user_file = tmp_path / 'user.conf'
    user_file.write_text('[Container]\nImage=registry.example.com/another:product\n')
    if symlink:
        workflow.binding.symlink_to(user_file)
    else:
        workflow.binding.write_text(user_file.read_text())
    result, state = workflow()
    assert result.returncode != 0
    assert workflow.binding.read_text() == user_file.read_text()
    assert not any(c['arguments'].get('argv', [])[:2] == ['systemctl', 'stop'] for c in state['calls'])


@pytest.mark.parametrize('failure', ['missing_target', 'missing_migration_units'])
def test_missing_or_unsafe_lifecycle_prerequisites_fail_before_mutation(workflow, failure):
    lifecycle = json.loads(workflow.fixture.read_text())['lifecycle']
    if failure == 'missing_target':
        lifecycle = {'exists': False}
    elif failure == 'missing_migration_units':
        lifecycle['migration_units']['foreman-db-migrate.service'] = False
    result, state = workflow(lifecycle=lifecycle)
    assert result.returncode != 0
    assert not workflow.binding.exists()
    assert not any(c['arguments'].get('argv', [])[:2] == ['systemctl', 'stop'] for c in state['calls'])


def test_role_loads_real_info_module_on_a_fresh_target(tmp_path):
    role = tmp_path / 'roles/deploy_packit'
    shutil.copytree(ROOT / 'development/roles/deploy_packit', role)
    binaries = tmp_path / 'bin'
    binaries.mkdir()
    (binaries / 'systemctl').write_text(
        '#!/usr/bin/python3\nimport sys\n'
        'assert sys.argv[1] in ("show", "list-unit-files", "list-units")\n'
        'print("LoadState=not-found" if sys.argv[1] == "show" else "")\n')
    (binaries / 'podman').write_text('#!/usr/bin/python3\nraise SystemExit(125)\n')
    for path in binaries.iterdir():
        path.chmod(0o755)
    variables = {'ansible_connection': 'local', 'ansible_python_interpreter': sys.executable, 'ansible_become': False,
                 'deploy_packit_deployment': 'server', 'deploy_packit_action': 'prepare',
                 'deploy_packit_request_component': 'foreman', 'deploy_packit_requests': {'foreman': ['test-100']},
                 'deploy_packit_images': {'foreman': ''}}
    playbook = tmp_path / 'fresh.yaml'
    playbook.write_text(yaml.safe_dump([{'hosts': 'localhost', 'gather_facts': False,
                                       'vars_files': [str(ROOT / 'src/vars/images.yml')], 'tasks': [
        {'name': 'Load actual role-local module', 'ansible.builtin.include_role': {
            'name': 'deploy_packit', 'tasks_from': 'discover.yaml'}},
        {'name': 'Check native module result', 'ansible.builtin.assert': {'that': [
            'not deploy_packit_plan.components.foreman.existing',
            'not deploy_packit_plan.components.foreman.local_base',
            'deploy_packit_plan.components.foreman.base == "quay.io/foreman/foreman:nightly"',
            'deploy_packit_plan.components.foreman.consumers == []',
        ]}},
    ]}]))
    result = subprocess.run(['ansible-playbook', '-i', 'localhost,', str(playbook), '-e', json.dumps(variables)],
                            capture_output=True, text=True, env=os.environ | {
                                'PATH': str(binaries) + os.pathsep + os.environ['PATH'],
                                'ANSIBLE_ROLES_PATH': str(tmp_path / 'roles'), 'ANSIBLE_STDOUT_CALLBACK': 'default',
                                'ANSIBLE_LOCAL_TEMP': str(tmp_path / 'ansible'),
                            })
    assert result.returncode == 0, result.stdout + result.stderr
