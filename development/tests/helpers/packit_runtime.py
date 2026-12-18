"""Ansible test module recording external operations for Packit lifecycle tests."""

import copy
import json
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

module = AnsibleModule(argument_spec={
    'fixture': {'type': 'path', 'required': True},
    'kind': {'type': 'str', 'required': True},
    'arguments': {'type': 'dict', 'required': True},
})
path = Path(module.params['fixture'])
state = json.loads(path.read_text())
kind, args = module.params['kind'], module.params['arguments']
state['calls'].append({'kind': kind, 'arguments': args})


def finish(failure='', **result):
    path.write_text(json.dumps(state))
    if failure:
        module.fail_json(msg=failure, **result)
    module.exit_json(changed=False, **result)


def active_reference():
    binding = Path(state['binding'])
    if binding.exists():
        return next(line[6:] for line in binding.read_text().splitlines() if line.startswith('Image='))
    return state['reference']


if kind == 'info':
    if 'proposal' in args:
        finish(components={})
    components = {name: copy.deepcopy(state['component']) for name in args.get('components', {})}
    for selected in components.values():
        selected['reference'] = active_reference()
        selected['base'] = state['images'].get(active_reference(), state['images'][state['reference']])
        selected['auth_file'] = '/etc/product-auth.json'
        if active_reference() == state['target']:
            environment = next(line[12:] for line in Path(state['binding']).read_text().splitlines()
                               if line.startswith('Environment='))
            selected['auth_file'] = json.loads(environment).split('=', 1)[1]
        for consumer in selected['consumers']:
            consumer.update(reference=active_reference(), pull='never' if Path(state['binding']).exists() else '',
                            running=not state.get('stopped', False))
        if state.get('wrong_live_binding') and Path(state['binding']).exists():
            selected['consumers'][0]['reference'] = 'registry.example.com/wrong:latest'
    result = {'components': components}
    if args.get('include_lifecycle'):
        result['lifecycle'] = state['lifecycle']
    finish(**result)
elif kind == 'command':
    argv = args['argv']
    if argv[:3] == ['podman', 'image', 'inspect']:
        if argv[-1] == state['target']:
            if state.get('new_prepared_id'):
                state['images'][state['target']] = state.pop('new_prepared_id')
            state['target_inspections'] = state.get('target_inspections', 0) + 1
            if state.get('move_after_record') and state['target_inspections'] > 1:
                state['images'][state['target']] = 'd' * 64
        image = state['images'].get(argv[-1], '')
        finish('image unavailable' if not image else '', rc=0 if image else 1, stdout=image)
    elif argv[:3] == ['podman', 'container', 'inspect']:
        image = state.get('running_id', state['images'][state['reference']])
        finish(rc=0, stdout=('false ' if state.get('stopped') else 'true ') + image)
    elif argv[:2] == ['podman', 'ps']:
        finish(rc=0, stdout='', stdout_lines=[])
    elif argv[:2] == ['systemctl', 'stop']:
        state['stopped'] = True
        finish(rc=0, stdout='')
    elif argv[:2] == ['systemctl', 'start']:
        state['stopped'] = False
        state['running_id'] = state['images'][active_reference()]
        finish(rc=0, stdout='')
    elif argv[:2] == ['systemctl', 'show']:
        value = str(state.get('migration_status', 0)) if '--property=ExecMainStatus' in argv else 'failed'
        finish(rc=0, stdout=value)
    elif argv[0] == 'hostname':
        finish(rc=0, stdout='foreman.example.com')
elif kind == 'systemd':
    if args.get('name') == 'foreman-db-migrate.service' and state.get('migration_fails'):
        finish('migration failed')
    finish()
elif kind == 'uri':
    finish(status=200, json={'results': {'katello': {'services': {}}}})
elif kind == 'wait':
    finish()
finish('unexpected boundary operation')
