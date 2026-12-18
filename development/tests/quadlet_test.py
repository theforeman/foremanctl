"""Test discovery and lifecycle policy without running systemd, Podman, or VMs."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOWNSTREAM = 'registry.example.com/product/foreman@sha256:' + 'a' * 64
BASE_ID = 'b' * 64
PREPARED_ID = 'c' * 64
FALLBACK = 'quay.io/foreman/foreman:nightly'


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('packit_quadlet', ROOT / 'development/roles/deploy_packit/library/packit_quadlet_info.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.DROPINS = tmp_path / 'quadlets'
    module.DROPINS.mkdir()
    units = {}
    images = {DOWNSTREAM: BASE_ID, FALLBACK: BASE_ID}
    calls = []
    generated = tmp_path / 'generated'
    generated.mkdir()

    def add(unit, section, image='', **properties):
        path = generated / unit
        path.write_text(f'[{section}]\nImage={image}\n')
        units[unit] = {
            'LoadState': 'loaded', 'FragmentPath': str(path),
            'SourcePath': str(module.DROPINS / (unit.removesuffix('.service') + '.container')),
            'DropInPaths': '', 'Environment': '', 'EnvironmentFiles': '', 'Type': 'simple',
            'ActiveState': 'inactive', 'SubState': 'dead', **properties,
        }
        return path

    add('foreman-image.service', 'X-Image', DOWNSTREAM, Environment='REGISTRY_AUTH_FILE=/etc/registry-auth.json')
    add('foreman.service', 'X-Container', 'foreman.image')
    add('dynflow-sidekiq@worker.service', 'X-Container', 'foreman.image')
    module.test_unit_names = module.unit_names
    module.test_image_id = module.image_id
    monkeypatch.setattr(module, 'properties', lambda unit, *names: units.get(unit, {'LoadState': 'not-found'}))
    monkeypatch.setattr(module, 'unit_names', lambda kind: [name for name in units if name.endswith('.' + kind)])
    monkeypatch.setattr(module, 'image_id', lambda ref: images.get(ref, ref if ref in images.values() else ''))

    def run(arguments, required=True, env=None):
        calls.append(arguments)
        return subprocess.CompletedProcess(arguments, 0, '', '')

    monkeypatch.setattr(module, 'run', run)
    module.test_units = units
    module.test_images = images
    module.test_calls = calls
    module.test_add = add
    return module


def discover(runtime, explicit=''):
    return runtime.discover_component('foreman', FALLBACK, explicit, '/etc/foreman/registry-auth.json')


def plan_for(runtime):
    selected = discover(runtime)
    runtime.test_images[selected['target']] = PREPARED_ID
    return {'components': {'foreman': selected}, 'lifecycle': {}, 'deployment': 'server'}


def test_stopped_server_uses_downstream_digest_and_effective_auth(runtime):
    selected = discover(runtime)
    assert selected['source'] == DOWNSTREAM
    assert selected['base'] == BASE_ID
    assert selected['local_base']
    assert selected['target'] == 'localhost/foremanctl-packit/foreman:test'
    assert selected['auth_file'] == '/etc/registry-auth.json'
    assert len(selected['consumers']) == 2
    assert not runtime.test_calls


def test_component_and_lifecycle_discovery_never_query_bare_templates(runtime, monkeypatch):
    runtime.test_units['foreman.target'] = {'LoadState': 'loaded'}
    runtime.test_units['foreman.socket'] = {'Triggers': 'foreman.service', 'ActiveState': 'active'}
    runtime.test_units['foreman-recurring@sync.timer'] = {
        'Triggers': 'foreman-recurring@sync.service', 'ActiveState': 'active',
    }
    runtime.test_units['cockpit-wsinstance-https@1.socket'] = {
        'Triggers': 'cockpit-wsinstance-https@1.service', 'ActiveState': 'active',
    }
    templates = {'service': 'dynflow-sidekiq@.service', 'socket': 'cockpit-wsinstance-https@.socket',
                 'timer': 'foreman-recurring@.timer'}
    lookup = runtime.properties
    queried = []

    def properties(unit, *names):
        assert unit not in templates.values(), 'systemctl show cannot query bare templates'
        queried.append(unit)
        return lookup(unit, *names)

    def listing(argv, **kwargs):
        kind = next(argument.removeprefix('--type=') for argument in argv if argument.startswith('--type='))
        names = [name for name in runtime.test_units if name.endswith('.' + kind)]
        # A loaded worker need not have a separately listed unit file.
        if argv[1] == 'list-unit-files':
            names = [name for name in names if name != 'dynflow-sidekiq@worker.service'] + [templates[kind]]
        return subprocess.CompletedProcess(argv, 0, '\n'.join(name + ' generated' for name in names), '')

    monkeypatch.setattr(runtime, 'unit_names', runtime.test_unit_names)
    monkeypatch.setattr(runtime, 'properties', properties)
    monkeypatch.setattr(runtime, 'run', listing)
    selected = discover(runtime)
    snapshot = runtime.lifecycle_snapshot()
    assert {consumer['unit'] for consumer in selected['consumers']} == {'foreman.service', 'dynflow-sidekiq@worker.service'}
    assert 'dynflow-sidekiq@worker.service' in queried
    assert set(snapshot['activators']) == {'foreman.socket', 'foreman-recurring@sync.timer'}
    assert 'cockpit-wsinstance-https@1.socket' in queried


def test_direct_container_override_is_the_consumed_image(runtime):
    runtime.test_units.pop('dynflow-sidekiq@worker.service')
    runtime.test_add('foreman.service', 'X-Container', 'registry.example.com/direct:product')
    selected = discover(runtime)
    assert selected['source'] == 'registry.example.com/direct:product'
    assert selected['target'] == selected['source']


def test_inconsistent_container_and_worker_images_are_rejected(runtime):
    runtime.test_add('foreman.service', 'X-Container', 'registry.example.com/direct:other')
    with pytest.raises(RuntimeError, match='consumers select different images'):
        discover(runtime)
    assert not runtime.test_calls


@pytest.mark.parametrize(('auth_setting', 'environment', 'expected'), [
    ('/etc/image-auth.json', 'REGISTRY_AUTH_FILE=/etc/service-auth.json', '/etc/image-auth.json'),
    ('', 'REGISTRY_AUTH_FILE=/etc/service-auth.json', '/etc/service-auth.json'),
    ('', '', '/etc/fallback.json'),
])
def test_registry_auth_precedence(runtime, auth_setting, environment, expected):
    assert runtime.auth_file({'Environment': environment}, {'AuthFile': auth_setting}, '/etc/fallback.json') == expected


def test_cached_explicit_base_is_pulled_by_reference_not_by_image_id(runtime):
    runtime.test_images['quay.io/foreman/stage/foreman:pr-160'] = PREPARED_ID
    selected = discover(runtime, 'quay.io/foreman/stage/foreman:pr-160')
    assert selected['base'] == 'quay.io/foreman/stage/foreman:pr-160'
    assert selected['reference'] == DOWNSTREAM
    assert not selected['local_base']


def test_fresh_host_without_podman_has_no_cached_images(runtime, monkeypatch):
    def missing_podman(*args, **kwargs):
        raise FileNotFoundError('podman')

    monkeypatch.setattr(runtime, 'run', missing_podman)
    assert runtime.test_image_id(FALLBACK) == ''


@pytest.mark.parametrize('property_name', ['EnvironmentFiles', 'DropInPaths'])
def test_opaque_service_overrides_fail_closed(runtime, tmp_path, property_name):
    override = tmp_path / 'service.conf'
    override.write_text('[Service]\nExecStart=/usr/bin/podman run unexpected\n')
    runtime.test_units['foreman.service'][property_name] = str(override)
    with pytest.raises(RuntimeError, match='unsupported|ambiguous'):
        discover(runtime)


@pytest.mark.parametrize('conflict', [False, True])
def test_native_quadlet_preflight_uses_isolated_output_and_detects_conflicts(runtime, monkeypatch, conflict):
    plan = plan_for(runtime)
    files = {str(runtime.DROPINS / (c['quadlet'] + '.d') / 'zz-foremanctl-packit.conf'):
             '[Container]\nImage=' + plan['components']['foreman']['target'] + '\nPull=never\n'
             for c in plan['components']['foreman']['consumers']}
    generator = runtime.DROPINS / 'generator'
    generator.write_text('test generator boundary')
    generator.chmod(0o755)
    monkeypatch.setattr(runtime, 'GENERATORS', [str(generator)])
    higher_priority = str(runtime.DROPINS.parent / 'run')
    monkeypatch.setattr(runtime, 'QUADLET_ROOTS', [higher_priority, str(runtime.DROPINS)])

    def compile_units(arguments, required=True, env=None):
        assert arguments[0] == str(generator)
        search = env['QUADLET_UNIT_DIRS'].split(':')
        assert search[0] == higher_priority
        proposed = Path(search[1])
        assert proposed != runtime.DROPINS
        assert str(runtime.DROPINS) in env['QUADLET_UNIT_DIRS']
        for selected in plan['components'].values():
            for consumer in selected['consumers']:
                dropin = proposed / (consumer['quadlet'] + '.d') / 'zz-foremanctl-packit.conf'
                text = dropin.read_text()
                if conflict:
                    text = '[Container]\nImage=quay.io/other:unexpected\n'
                # Generated instances can share a template service file.
                unit = 'dynflow-sidekiq@.service' if '@' in consumer['unit'] else consumer['unit']
                (Path(arguments[1]) / unit).write_text(text.replace('[Container]', '[X-Container]'))
        return subprocess.CompletedProcess(arguments, 0, '', '')

    monkeypatch.setattr(runtime, 'run', compile_units)
    proposal = {'components': plan['components'], 'files': files,
                'quadlet_dir': str(runtime.DROPINS)}
    if conflict:
        with pytest.raises(RuntimeError, match='another override wins'):
            runtime.validate_proposal(proposal)
    else:
        runtime.validate_proposal(proposal)
    assert not list(runtime.DROPINS.glob('**/' + 'zz-foremanctl-packit.conf'))


def test_lifecycle_tracks_support_services_and_activators_without_stopping_external_backends(runtime):
    runtime.test_units['foreman.target'] = {'LoadState': 'loaded'}
    runtime.test_add('httpd.service', 'Service', PartOf='foreman.target', ActiveState='active')
    runtime.test_add('postgresql.service', 'Service', ActiveState='active')
    runtime.test_add('foreman-recurring@sync.service', 'X-Container', 'foreman.image',
                     PartOf='foreman.target', Type='oneshot', ActiveState='active')
    runtime.test_units['httpd.socket'] = {'Triggers': 'httpd.service', 'ActiveState': 'active'}
    runtime.test_units['foreman-recurring@sync.timer'] = {
        'Triggers': 'foreman-recurring@sync.service', 'ActiveState': 'active',
    }
    snapshot = runtime.lifecycle_snapshot()
    assert snapshot['backends'] == ['postgresql.service']
    assert {'unit': 'httpd.service', 'active': True} in snapshot['services']
    assert {'unit': 'foreman-recurring@sync.service', 'active': False} in snapshot['services']
    assert not any(s['unit'] == 'postgresql.service' for s in snapshot['services'])
    assert set(snapshot['activators']) == {'httpd.socket', 'foreman-recurring@sync.timer'}
