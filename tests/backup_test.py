import json
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml


@pytest.fixture(scope="module")
def expected_databases(enabled_features):
    """
    Determine expected databases based on enabled features.

    Note: These are the logical 'name' values from database.yml
    (e.g., 'foreman', 'iop_advisor'). Dump filenames use the actual
    database name via database_mapping in backup metadata.
    """
    databases = []

    if 'foreman' in enabled_features:
        databases.append('foreman')

    if 'candlepin' in enabled_features:
        databases.append('candlepin')

    if 'pulp' in enabled_features:
        databases.append('pulp')

    if 'container-gateway' in enabled_features:
        databases.append('container_gateway')

    # Add IOP databases if IOP feature is enabled
    if 'iop' in enabled_features:
        databases.extend([
            'iop_advisor',
            'iop_compliance',
            'iop_inventory',
            'iop_remediation',
            'iop_vmaas',
            'iop_vulnerability',
        ])

    return databases


@pytest.fixture(scope="module")
def state_with_stale_snapshot(tmp_path_factory):
    state_dir = Path(os.environ.get('OBSAH_STATE', '.var/lib/foremanctl')).resolve()
    snapshot = state_dir.parent / 'config.snar'
    saved_snapshot = tmp_path_factory.mktemp('backup-state') / 'config.snar'
    had_snapshot = snapshot.exists()
    if had_snapshot:
        shutil.copy2(snapshot, saved_snapshot)

    try:
        snapshot.unlink(missing_ok=True)
        subprocess.run(
            ['tar', '-czf', '/dev/null', f'--listed-incremental={snapshot}',
             '-C', str(state_dir.parent), state_dir.name],
            check=True,
        )
        yield state_dir
    finally:
        if had_snapshot:
            shutil.copy2(saved_snapshot, snapshot)
        else:
            snapshot.unlink(missing_ok=True)


@pytest.fixture(scope='module')
def backup_root(server):
    directory = server.check_output('mktemp -d /tmp/foremanctl-backup-test-XXXXXXXX')
    try:
        yield Path(directory)
    finally:
        server.check_output('rm -rf -- %s', directory)


def run_backup(server_hostname, directory, *options, env=None):
    return subprocess.run(
        ['./foremanctl', 'backup', str(directory), '--target-host', server_hostname, *options],
        capture_output=True, text=True, timeout=600, env=env,
    )


def find_backup_directories(server, directory):
    if not server.file(str(directory)).is_directory:
        return []
    backups = server.check_output(
        'find %s -mindepth 1 -maxdepth 1 -type d -name %s', str(directory), 'foreman-backup-*',
    ).splitlines()
    return [Path(path) for path in backups]


@pytest.fixture(scope='module', params=['offline', 'online'])
def backup_result(request, server, server_hostname, backup_root, state_with_stale_snapshot):
    mode = request.param
    directory = backup_root / mode
    options = ('--online',) if mode == 'online' else ()
    result = run_backup(server_hostname, directory, *options)
    return {'mode': mode, 'command': result, 'directories': find_backup_directories(server, directory)}


@pytest.fixture(scope='module')
def backup_metadata_file(server, backup_result):
    return server.file(str(backup_result['directories'][0] / 'metadata.yml'))


def test_backup_directory_created(server, backup_result):
    # Parameterized against both online and offline backups.
    command = backup_result['command']
    assert command.returncode == 0, command.stdout + command.stderr
    directories = backup_result['directories']
    assert len(directories) == 1, f'Expected one timestamped backup, found {directories}'
    backup_dir = directories[0]
    assert re.fullmatch(r'foreman-backup-\d{8}T\d{6}', backup_dir.name), f'Invalid backup name: {backup_dir.name}'
    dir_check = server.file(str(backup_dir))
    assert dir_check.is_directory
    assert dir_check.mode in (0o770, 0o40770), f'Backup directory should have mode 0770, got {oct(dir_check.mode)}'


def test_incremental_backup_requires_base_backup_argument(tmp_path):
    backup_dir = tmp_path / 'backup'
    result = subprocess.run(
        ['./foremanctl', 'backup', str(backup_dir), '--base-backup'],
        capture_output=True, text=True, timeout=30,
    )

    assert result.returncode == 2, f'Expected an argument error:\n{result.stdout}\n{result.stderr}'
    assert '--base-backup: expected one argument' in result.stderr
    assert not backup_dir.exists(), 'Failed incremental backup should not create its output directory'


def test_incremental_backup_rejects_nonexistent_base_backup(server, server_hostname, tmp_path):
    backup_dir = tmp_path / 'backup'
    base_backup_dir = tmp_path / 'missing-base'
    assert not server.file(str(backup_dir)).exists
    assert not server.file(str(base_backup_dir)).exists

    result = subprocess.run(
        ['./foremanctl', 'backup', str(backup_dir), '--base-backup', str(base_backup_dir), '--target-host', server_hostname],
        capture_output=True, text=True, timeout=300,
    )

    assert result.returncode != 0, f'Incremental backup should fail:\n{result.stdout}\n{result.stderr}'
    assert (
        f'Previous backup directory does not exist or is not a valid foremanctl backup: {base_backup_dir}'
        in result.stdout
    ), f'Expected an error for the missing base backup:\n{result.stdout}\n{result.stderr}'
    assert not server.file(str(backup_dir)).exists, 'Failed incremental backup should not create its output directory'


def test_database_dumps_created(server, backup_result, expected_databases, backup_metadata_file):
    # Parameterized against both online and offline backups.
    backup_dir = backup_result['directories'][0]
    metadata = yaml.safe_load(backup_metadata_file.content_string)
    for database in expected_databases:
        dump = backup_dir / f"{metadata['database_mapping'][database]}.dump"
        dump_file = server.file(str(dump))
        assert dump_file.is_file, f'{dump} should be a regular file'
        assert dump_file.size > 0, f'{dump} should not be empty'
        assert dump_file.mode & 0o400, f'{dump} should be readable by owner'
        header = server.run('head -c 5 %s', str(dump))
        assert header.rc == 0, header.stderr
        assert header.stdout == 'PGDMP', f'{dump} should use pg_dump custom format'


def test_foremanctl_state_archive_contents(server, backup_result, state_with_stale_snapshot):
    # Parameterized against both online and offline backups.
    archive = backup_result['directories'][0] / 'foremanctl-state.tar.gz'
    archive_file = server.file(str(archive))
    assert archive_file.is_file, f'{archive} should be a regular file'
    assert archive_file.size > 0, f'{archive} should not be empty'
    assert archive_file.mode & 0o400, f'{archive} should be readable by owner'
    listing = server.run('tar -tzf %s', str(archive))
    assert listing.rc == 0, listing.stderr
    members = listing.stdout.splitlines()
    assert f'{state_with_stale_snapshot.name}/parameters.yaml' in members, \
        'Full backups must include unchanged deployment parameters despite a stale snapshot'


@pytest.mark.feature('pulp')
def test_pulp_content_archive(server, backup_result):
    # Parameterized against both online and offline backups.
    archive = backup_result['directories'][0] / 'pulp-content.tar.gz'
    archive_file = server.file(str(archive))
    assert archive_file.is_file, f'{archive} should be a regular file'
    assert archive_file.size > 0, f'{archive} should not be empty'
    assert archive_file.mode & 0o400, f'{archive} should be readable by owner'
    listing = server.run('tar -tzf %s', str(archive))
    assert listing.rc == 0, listing.stderr
    members = {entry.rstrip('/') for entry in listing.stdout.splitlines()}
    required = {'media', 'database_fields.symmetric.key', 'django_secret_key'}
    assert required <= members, f'Missing Pulp archive entries: {required - members}'
    for excluded in ('media/exports', 'media/imports', 'media/sync_imports'):
        assert excluded not in members and not any(member.startswith(excluded + '/') for member in members), \
            f'Archive should exclude {excluded}'


def test_backup_metadata(backup_result, backup_metadata_file, expected_databases, enabled_features):
    # Parameterized against both online and offline backups.
    assert backup_metadata_file.is_file, 'metadata.yml should be a regular file'
    assert backup_metadata_file.size > 0, 'metadata.yml should not be empty'
    assert backup_metadata_file.mode & 0o400, 'metadata.yml should be readable by owner'
    backup_metadata = yaml.safe_load(backup_metadata_file.content_string)
    required = {'hostname', 'os_version', 'type', 'timestamp', 'databases', 'database_mode'}
    assert required <= backup_metadata.keys(), f'Missing metadata fields: {required - backup_metadata.keys()}'
    assert backup_metadata['type'] == backup_result['mode']
    assert backup_metadata['timestamp'] == backup_result['directories'][0].name.removeprefix('foreman-backup-')
    assert backup_metadata['incremental']['is_incremental'] is False
    assert backup_metadata['database_mode'] in ('internal', 'external')
    assert set(backup_metadata['databases']) == set(expected_databases)

    components = {'databases', 'container_images', 'foremanctl_state'}
    if 'pulp' in enabled_features:
        components.add('pulp_content')
    assert components <= set(backup_metadata['backed_up_components'])


@pytest.fixture(scope='module')
def backup_api_urls(server_fqdn, enabled_features):
    urls = []
    if 'foreman' in enabled_features:
        urls.append(f'https://{server_fqdn}/api/v2/ping')
    if 'pulp' in enabled_features:
        urls.append(f'https://{server_fqdn}/pulp/api/v3/status/')
    return urls


def backup_api_responses(server, certificates, backup_api_urls):
    # Foreman's ping can take longer while the backup runs and workers restart.
    write_out = '%{http_code}%{stderr}TLS=%{time_appconnect}s first_byte=%{time_starttransfer}s total=%{time_total}s'
    return {
        url: server.run(
            'curl --silent --show-error --connect-timeout 5 --max-time 60 '
            '--cacert %s --output /dev/null --write-out %s %s',
            certificates['server_ca_certificate'], write_out, url,
        )
        for url in backup_api_urls
    }


def test_services_available_after_backup(server, backup_result, certificates, backup_api_urls):
    # Parameterized against both online and offline backups.
    command = backup_result['command']
    assert command.returncode == 0, command.stdout + command.stderr
    assert server.check_output('systemctl is-active foreman.target') == 'active'
    deadline = time.monotonic() + 60
    responses = backup_api_responses(server, certificates, backup_api_urls)
    while time.monotonic() < deadline and any(
        response.failed or response.stdout != '200' for response in responses.values()
    ):
        time.sleep(1)
        responses = backup_api_responses(server, certificates, backup_api_urls)
    for url, response in responses.items():
        assert response.succeeded, f'{url}: curl exited with code {response.rc}: {response.stderr.strip()}'
        assert response.stdout == '200', f'{url} returned HTTP {response.stdout} ({response.stderr.strip()})'


def active_unit_timestamps(server, *patterns):
    if not patterns:
        return {}
    units = server.check_output(
        'systemctl list-units --state=active --output=json ' + ' '.join(['%s'] * len(patterns)), *patterns,
    )
    return {
        unit['unit']: int(server.check_output('systemctl show --value -p ActiveEnterTimestampMonotonic %s', unit['unit']))
        for unit in json.loads(units)
    }


@pytest.mark.feature('pulp')
def test_online_backup_with_split_pulp_content(server, server_hostname, backup_root, expected_databases):
    directory = backup_root / 'split'
    result = run_backup(server_hostname, directory, '--online', '--tar-volume-size', '5M')
    assert result.returncode == 0, result.stdout + result.stderr
    directories = find_backup_directories(server, directory)
    assert len(directories) == 1, f'Expected one timestamped backup, found {directories}'
    backup_dir = directories[0]
    metadata_file = server.file(str(backup_dir / 'metadata.yml'))
    assert metadata_file.is_file, 'metadata.yml should be a regular file'
    assert metadata_file.size > 0, 'metadata.yml should not be empty'
    assert metadata_file.mode & 0o400, 'metadata.yml should be readable by owner'
    metadata = yaml.safe_load(metadata_file.content_string)
    assert metadata['type'] == 'online'
    assert 'pulp_content' in metadata['backed_up_components']

    for database in expected_databases:
        dump = backup_dir / f"{metadata['database_mapping'][database]}.dump"
        dump_file = server.file(str(dump))
        assert dump_file.is_file, f'{dump} should be a regular file'
        assert dump_file.size > 0, f'{dump} should not be empty'
        assert dump_file.mode & 0o400, f'{dump} should be readable by owner'
        header = server.run('head -c 5 %s', str(dump))
        assert header.rc == 0, header.stderr
        assert header.stdout == 'PGDMP', f'{dump} should use pg_dump custom format'

    parts = server.check_output('find %s -maxdepth 1 -type f -name %s', str(backup_dir), 'pulp-content.tar.gz.part*')
    part_names = sorted(Path(part).name for part in parts.splitlines())
    assert part_names
    assert part_names == [f'pulp-content.tar.gz.part{index:06d}' for index in range(len(part_names))]
    assert metadata['pulp_volume_count'] == len(part_names)
    assert not server.file(str(backup_dir / 'pulp-content.tar.gz')).exists


def test_online_backup_without_pulp_content(server, server_hostname, backup_root, expected_databases):
    directory = backup_root / 'skip'
    result = run_backup(server_hostname, directory, '--online', '--skip-pulp-content')
    assert result.returncode == 0, result.stdout + result.stderr
    directories = find_backup_directories(server, directory)
    assert len(directories) == 1, f'Expected one timestamped backup, found {directories}'
    backup_dir = directories[0]
    metadata_file = server.file(str(backup_dir / 'metadata.yml'))
    assert metadata_file.is_file, 'metadata.yml should be a regular file'
    assert metadata_file.size > 0, 'metadata.yml should not be empty'
    assert metadata_file.mode & 0o400, 'metadata.yml should be readable by owner'
    metadata = yaml.safe_load(metadata_file.content_string)
    assert metadata['type'] == 'online'
    assert 'pulp_content' not in metadata['backed_up_components']
    assert metadata['pulp_volume_count'] == 0
    assert not server.check_output('find %s -maxdepth 1 -name %s', str(backup_dir), 'pulp-content.tar.gz*')
    assert not server.file(str(backup_dir / 'pulp.snar')).exists

    for database in expected_databases:
        dump = backup_dir / f"{metadata['database_mapping'][database]}.dump"
        dump_file = server.file(str(dump))
        assert dump_file.is_file, f'{dump} should be a regular file'
        assert dump_file.size > 0, f'{dump} should not be empty'
        assert dump_file.mode & 0o400, f'{dump} should be readable by owner'
        header = server.run('head -c 5 %s', str(dump))
        assert header.rc == 0, header.stderr
        assert header.stdout == 'PGDMP', f'{dump} should use pg_dump custom format'


@pytest.mark.feature('pulp')
def test_online_backup_restarts_workers_after_pulp_failure(
    server, server_hostname, backup_root, certificates, backup_api_urls,
):
    workers_before = active_unit_timestamps(server, 'pulp-worker@*.service', 'dynflow-sidekiq@worker*.service')
    services_before = active_unit_timestamps(
        server, 'foreman.target', 'httpd.service', 'foreman.service', 'dynflow-sidekiq@orchestrator.service',
        'pulp-api.service', 'pulp-content.service', 'candlepin.service', 'postgresql.service', 'valkey.service',
    )
    assert workers_before, 'Expected active workers before backup'
    if 'foreman.service' in services_before:
        assert {'dynflow-sidekiq@worker.service', 'dynflow-sidekiq@worker-hosts-queue.service'} <= workers_before.keys()
        assert 'dynflow-sidekiq@orchestrator.service' in services_before
    if 'pulp-api.service' in services_before:
        assert any(unit.startswith('pulp-worker@') for unit in workers_before)

    directory = backup_root / 'failure'
    # Take an API sample before the backup starts and keep every sample so a brief outage fails the test.
    api_samples = [backup_api_responses(server, certificates, backup_api_urls)]

    # Run the blocking backup command in a background thread so the test can probe the APIs while it runs.
    with ThreadPoolExecutor(max_workers=1) as pool:
        backup = pool.submit(
            run_backup, server_hostname, directory, '--online',
            '--extra-vars', f'backup_pulp_storage_path={directory}/missing',
            env=os.environ | {'OBSAH_ALLOW_EXTRA_VARS': 'true'},
        )
        while not backup.done():
            api_samples.append(backup_api_responses(server, certificates, backup_api_urls))
            time.sleep(0.5)
        # Get the CLI's exit code and output, or propagate an exception from the background thread.
        result = backup.result()

    assert result.returncode != 0
    assert 'Checksum Pulp modification times before archiving' in result.stdout
    assert 'Backup failed' in result.stdout
    assert not server.check_output('find %s -name metadata.yml', str(directory))

    workers_after = active_unit_timestamps(server, *workers_before)
    assert workers_after.keys() == workers_before.keys()

    # A recorded stop between the two activation timestamps confirms the worker restarted.
    for unit, active_before in workers_before.items():
        stopped_at = int(server.check_output('systemctl show --value -p InactiveEnterTimestampMonotonic %s', unit))
        active_after = workers_after[unit]
        assert active_before < stopped_at < active_after, (
            f'{unit} did not stop and restart during backup. '
            f'Active before={active_before}, inactive={stopped_at}, active after={active_after}'
        )

    assert active_unit_timestamps(server, *services_before) == services_before
    api_samples.append(backup_api_responses(server, certificates, backup_api_urls))
    for responses in api_samples:
        for url, response in responses.items():
            assert response.succeeded, f'{url}: curl exited with code {response.rc}: {response.stderr.strip()}'
            assert response.stdout == '200', f'{url} returned HTTP {response.stdout} ({response.stderr.strip()})'
