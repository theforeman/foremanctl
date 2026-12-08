#!/usr/bin/python3
"""Read effective rootful Quadlet settings and validate proposed drop-ins.

This module performs discovery and isolated native-generator validation only.
Ansible tasks own image preparation, activation and lifecycle operations.
"""

import configparser
import fnmatch
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

DOCUMENTATION = r"""
module: packit_quadlet_info
short_description: Inspect Quadlet consumers and validate development image selections
description:
  - Reads merged X-Container and X-Image metadata from generated systemd units.
  - Optionally compiles proposed drop-ins in an isolated output directory.
options:
  components:
    description: Component names mapped to fallback and optional explicit image references.
    type: dict
    default: {}
  auth_file:
    description: Fallback registry auth file on the target.
    type: path
    default: /etc/foreman/registry-auth.json
  include_lifecycle:
    description: Return the existing target, services, activators and migration prerequisites.
    type: bool
    default: false
  proposal:
    description: Optional components and drop-in files to validate before activation.
    type: dict
"""
EXAMPLES = r"""
- name: Inspect the deployed Foreman image
  packit_quadlet_info:
    components:
      foreman:
        fallback: quay.io/foreman/foreman:nightly
"""
RETURN = r"""
components:
  description: Effective base, auth and consumer settings for each requested component.
  returned: always
  type: dict
lifecycle:
  description: Existing service state and migration prerequisites when requested.
  returned: when include_lifecycle is true
  type: dict
"""

QUADLET_ROOTS = ('/run/containers/systemd', '/etc/containers/systemd', '/usr/share/containers/systemd')
GENERATORS = ('/usr/lib/systemd/system-generators/podman-system-generator',
              '/usr/local/lib/systemd/system-generators/podman-system-generator', '/usr/libexec/podman/quadlet')
FAMILIES = {
    'foreman': ('foreman.service', 'dynflow-sidekiq@*.service', 'foreman-recurring@*.service', 'foreman-db-*.service'),
    'foreman-proxy': ('foreman-proxy.service',),
}
BACKENDS = ('postgresql.service', 'valkey.service', 'candlepin.service')


def run(arguments, required=True, env=None):
    result = subprocess.run(arguments, capture_output=True, text=True, env=env)
    if required and result.returncode:
        # Avoid including full commands/environments, which can contain secrets.
        raise RuntimeError(f'{arguments[0]} {arguments[1]} failed: {result.stderr.strip()}')
    return result


def properties(unit, *names):
    result = run(['systemctl', 'show', unit, '--no-pager', '--property=' + ','.join(names)])
    return dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)


def unit_names(kind):
    names = set()
    # Include unit files and loaded instances. Bare templates cannot be queried
    # with systemctl show; their concrete instances carry the effective state.
    for command in ('list-unit-files', 'list-units'):
        result = run(['systemctl', command, '--all', '--type=' + kind, '--no-legend', '--no-pager', '--plain'])
        names.update(line.split()[0] for line in result.stdout.splitlines() if line.strip())
    return sorted(name for name in names if not name.endswith('@.' + kind))


def words(value):
    # systemctl escapes unusual characters with C escapes. Fail rather than guess.
    if '\\' in value:
        raise RuntimeError('Escaped systemd property values are not supported by forge image discovery')
    return shlex.split(value)


def scalar(value):
    parts = words(value)
    if len(parts) != 1 or '%' in parts[0] or not parts[0]:
        raise RuntimeError('Expected one concrete image reference in the generated Quadlet settings')
    return parts[0]


def settings_from_file(path, section):
    parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=('=',))
    parser.optionxform = str
    try:
        parser.read(path)
    except configparser.Error:
        raise RuntimeError(f'{path}: cannot parse generated Quadlet metadata') from None
    if not parser.has_section(section):
        raise RuntimeError(f'{path}: expected generated Quadlet section {section}')
    return dict(parser.items(section))


def generated(unit, section):
    info = properties(unit, 'LoadState', 'FragmentPath', 'DropInPaths', 'Environment', 'EnvironmentFiles',
                      'Type', 'ActiveState', 'SubState', 'SourcePath')
    if info.get('LoadState') == 'not-found' or not info.get('FragmentPath'):
        return None
    settings = settings_from_file(info['FragmentPath'], section)
    # A service-level replacement can bypass even the retained Quadlet settings.
    for path in words(info.get('DropInPaths', '')):
        if re.search(r'(?m)^\s*ExecStart\s*=', Path(path).read_text()):
            raise RuntimeError(f'{unit}: service override {path} replaces ExecStart; image selection is ambiguous')
    if info.get('EnvironmentFiles'):
        raise RuntimeError(f'{unit}: EnvironmentFile is unsupported by image discovery; cannot infer credentials safely')
    return info, settings


def auth_file(info, settings, fallback):
    if settings.get('Creds'):
        raise RuntimeError('Inline Quadlet registry credentials are unsupported; use an auth file')
    environment = dict(value.split('=', 1) for value in words(info.get('Environment', '')) if '=' in value)
    path = scalar(settings['AuthFile']) if settings.get('AuthFile') else environment.get('REGISTRY_AUTH_FILE') or fallback
    if path and not Path(path).is_absolute():
        raise RuntimeError('Registry auth file must be an absolute path')
    return path


def image_id(reference):
    try:
        result = run(['podman', 'image', 'inspect', '--format', '{{.Id}}', reference], required=False)
    except FileNotFoundError:
        return ''  # Fresh targets install Podman in the preparation role.
    return result.stdout.strip().removeprefix('sha256:') if result.returncode == 0 else ''


def container_name(settings, unit):
    name = unit.removesuffix('.service')
    prefix, _, instance = name.partition('@')
    value = settings.get('ContainerName', 'systemd-%p_%i' if '@' in name else 'systemd-%N')
    value = value.replace('%N', name).replace('%p', prefix).replace('%i', instance)
    if '%' in value:
        raise RuntimeError(f'{unit}: unsupported ContainerName specifier')
    return value


def discover_component(component, fallback, explicit, fallback_auth):
    consumers = []
    references = set()
    auth_paths = set()
    names = [name for name in unit_names('service') if any(fnmatch.fnmatchcase(name, p) for p in FAMILIES[component])]
    for name in names:
        result = generated(name, 'X-Container')
        if result is None:
            continue
        info, settings = result
        reference = scalar(settings.get('Image', ''))
        auth = auth_file(info, settings, fallback_auth)
        if reference.endswith('.image'):
            image = generated(reference.removesuffix('.image') + '-image.service', 'X-Image')
            if image is None:
                raise RuntimeError(f'{name}: referenced image unit {reference} is unavailable')
            image_info, image_settings = image
            reference = scalar(image_settings.get('ImageTag') or image_settings.get('Image', ''))
            auth = auth_file(image_info, image_settings, fallback_auth)
        references.add(reference)
        auth_paths.add(auth)
        source = Path(info.get('SourcePath', '')).name
        if not re.fullmatch(r'[\w.@-]+\.container', source):
            raise RuntimeError(f'{name}: cannot identify its source Quadlet filename')
        consumers.append({'unit': name, 'quadlet': source, 'source_path': info['SourcePath'],
                          'container': container_name(settings, name),
                          'running': info.get('ActiveState') == 'active' and info.get('SubState') != 'exited',
                          'oneshot': info.get('Type') == 'oneshot', 'reference': reference,
                          'pull': settings.get('Pull', '')})
    if len(references) > 1:
        raise RuntimeError(f'{component}: consumers select different images: {sorted(references)}')
    if len(auth_paths) > 1:
        raise RuntimeError(f'{component}: consumers have different registry auth files; specify one consistent configuration')
    original = next(iter(references), fallback)
    base = explicit or original
    cached = image_id(base)
    use_local = bool(cached) and bool(consumers) and not explicit
    # Digest references are immutable. Existing deployments use a separate local
    # test tag, activated only by an explicit lifecycle/deploy action.
    target = f'localhost/foremanctl-packit/{component}:test' if '@' in original else original
    return {'component': component, 'existing': bool(consumers), 'reference': original,
            'base': cached if use_local else base, 'source': base, 'local_base': use_local,
            'target': target,
            'auth_file': next(iter(auth_paths), fallback_auth), 'consumers': consumers}


def lifecycle_snapshot():
    target = properties('foreman.target', 'LoadState')
    if target.get('LoadState') == 'not-found':
        return {'exists': False}
    services = []
    containers = []
    backends = []
    seen = set()
    for name in unit_names('service'):
        info = properties(name, 'Id', 'LoadState', 'PartOf', 'ActiveState', 'SubState', 'Type', 'FragmentPath')
        canonical = info.get('Id', name)
        if info.get('LoadState') == 'not-found':
            continue
        if name in BACKENDS:
            backends.append(canonical)
        application = any(fnmatch.fnmatchcase(name, pattern) for family in FAMILIES.values()
                          for pattern in family if not pattern.startswith('foreman-db-'))
        if 'foreman.target' in info.get('PartOf', '').split() or application:
            if canonical not in seen:
                seen.add(canonical)
                services.append({'unit': canonical, 'active': info.get('ActiveState') == 'active'
                                 and info.get('Type') != 'oneshot'})
                if info.get('FragmentPath'):
                    try:
                        settings = settings_from_file(info['FragmentPath'], 'X-Container')
                    except RuntimeError:
                        continue  # Native backend/support services need no container inspection.
                    containers.append(container_name(settings, canonical))
    activators = []
    for kind in ('socket', 'timer'):
        for name in unit_names(kind):
            info = properties(name, 'Triggers', 'ActiveState')
            if any(trigger in seen or trigger.startswith(('foreman', 'dynflow-sidekiq', 'pulp-'))
                   for trigger in info.get('Triggers', '').split()):
                if info.get('ActiveState') == 'active':
                    activators.append(name)
    return {'exists': True, 'services': services, 'activators': activators, 'containers': containers,
            'backends': sorted(set(backends)),
            'migration_units': {name: properties(name, 'LoadState').get('LoadState') != 'not-found'
                                for name in ('foreman-db-migration-check.service', 'foreman-db-migrate.service')}}


def validate_proposal(proposal):
    """Use Quadlet's own precedence rules without installing generated services."""
    components = proposal['components']
    if not any(selected['consumers'] for selected in components.values()):
        return
    generator = next((path for path in GENERATORS if os.access(path, os.X_OK)), None)
    if not generator:
        raise RuntimeError('Cannot preflight activation: installed Quadlet generator was not found')
    with tempfile.TemporaryDirectory(prefix='forge-quadlet-') as directory:
        root = Path(directory)
        proposed, output = root / 'input', root / 'output'
        proposed.mkdir()
        output.mkdir()
        for selected in components.values():
            for consumer in selected['consumers']:
                source = Path(consumer['source_path']).resolve()
                if not any(source.is_relative_to(Path(path).resolve()) for path in QUADLET_ROOTS):
                    raise RuntimeError(f'{consumer["unit"]}: nonstandard Quadlet search paths are unsupported')
        for filename, content in proposal['files'].items():
            path = Path(filename)
            temporary = proposed / path.parent.name / path.name
            temporary.parent.mkdir(exist_ok=True)
            temporary.write_text(content)
        # Model /etc writes without hiding same-named higher-priority /run files.
        search = list(QUADLET_ROOTS)
        search.insert(search.index(proposal['quadlet_dir']), str(proposed))
        result = run([generator, str(output)], required=False,
                     env=os.environ | {'QUADLET_UNIT_DIRS': ':'.join(search)})
        if result.returncode:
            raise RuntimeError('Quadlet could not compile the proposed test configuration')
        for component, selected in components.items():
            for consumer in selected['consumers']:
                service = output / consumer['unit']
                if not service.exists() and '@' in consumer['unit']:
                    service = output / (consumer['unit'].split('@', 1)[0] + '@.service')
                settings = settings_from_file(service, 'X-Container')
                reference = scalar(settings.get('Image', ''))
                if reference.endswith('.image'):
                    image = settings_from_file(output / (reference.removesuffix('.image') + '-image.service'), 'X-Image')
                    reference = scalar(image.get('ImageTag') or image.get('Image', ''))
                if reference != selected['target'] or settings.get('Pull') != 'never':
                    raise RuntimeError(f'{consumer["unit"]}: another override wins over the proposed image selection')


def main():
    from ansible.module_utils.basic import AnsibleModule

    module = AnsibleModule(argument_spec={
        'components': {'type': 'dict', 'default': {}},
        'auth_file': {'type': 'path', 'default': '/etc/foreman/registry-auth.json'},
        'include_lifecycle': {'type': 'bool', 'default': False},
        'proposal': {'type': 'dict'},
    }, supports_check_mode=True)
    try:
        components = {
            name: discover_component(name, value['fallback'], value.get('image', ''), module.params['auth_file'])
            for name, value in module.params['components'].items()
        }
        result = {'components': components}
        if module.params['include_lifecycle']:
            result['lifecycle'] = lifecycle_snapshot()
        if module.params['proposal'] is not None:
            validate_proposal(module.params['proposal'])
        module.exit_json(changed=False, **result)
    except (RuntimeError, OSError, ValueError, configparser.Error) as error:
        module.fail_json(msg=str(error))


if __name__ == '__main__':
    main()
