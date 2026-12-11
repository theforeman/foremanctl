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

BACKUP_DIR = "/tmp/foremanctl-backup-test"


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
        result = subprocess.run(
            ['tar', '-czf', '/dev/null', f'--listed-incremental={snapshot}',
             '-C', str(state_dir.parent), state_dir.name],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, f'Failed to create stale snapshot:\n{result.stdout}\n{result.stderr}'
        yield state_dir
    finally:
        if had_snapshot:
            shutil.copy2(saved_snapshot, snapshot)
        else:
            snapshot.unlink(missing_ok=True)


@pytest.fixture(scope="module")
def backup_result(server, server_hostname, state_with_stale_snapshot):
    server.run(f"rm -rf {BACKUP_DIR}")

    result = server.run(f"mkdir -p {BACKUP_DIR}")
    assert result.rc == 0, f"Failed to create backup directory on VM: {result.stderr}"

    result = subprocess.run(
        ['./foremanctl', 'backup', BACKUP_DIR, '--target-host', server_hostname],
        capture_output=True, text=True,
    )
    returncode = result.returncode

    find_result = server.run(f"ls -1 {BACKUP_DIR}")
    assert find_result.rc == 0, f"Backup directory should exist on VM. ls output: {find_result.stderr}"

    backup_dirs = [d for d in find_result.stdout.split('\n') if d.startswith('foreman-backup-')]
    assert len(backup_dirs) > 0, \
        f"Should have created a timestamped backup directory. Command rc={returncode}, stdout={result.stdout}, stderr={result.stderr}, ls output={find_result.stdout}"

    backup_dir_name = backup_dirs[0]
    full_backup_path = f"{BACKUP_DIR}/{backup_dir_name}"

    return {
        'returncode': returncode,
        'stdout': result.stdout,
        'stderr': result.stderr,
        'backup_dir': full_backup_path,
        'backup_dir_name': backup_dir_name,
    }


@pytest.fixture(scope="module")
def backup_metadata(server, backup_result):
    """Load and parse the backup metadata.yml file"""
    backup_dir = backup_result['backup_dir']
    metadata_file = f"{backup_dir}/metadata.yml"
    content = server.file(metadata_file).content_string
    return yaml.safe_load(content)


def test_backup_directory_created(server, backup_result):
    """Test that backup creates a timestamped directory with correct permissions"""
    backup_dir_name = backup_result['backup_dir_name']
    backup_dir = backup_result['backup_dir']

    timestamp_pattern = r'foreman-backup-\d{8}T\d{6}'
    assert re.match(timestamp_pattern, backup_dir_name), \
        f"Backup directory should match pattern foreman-backup-YYYYMMDDTHHMMSS, got: {backup_dir_name}"

    # Check directory permissions
    dir_check = server.file(backup_dir)
    assert dir_check.is_directory
    assert dir_check.mode == 0o770 or dir_check.mode == 0o40770, \
        f"Backup directory should have mode 0770, got {oct(dir_check.mode)}"


def test_backup_command_succeeded(backup_result):
    """Test that backup command completed successfully"""
    returncode = backup_result['returncode']
    stdout = backup_result['stdout']
    stderr = backup_result['stderr']
    assert returncode == 0, f"Backup command should succeed, got rc={returncode}\nstdout: {stdout}\nstderr: {stderr}"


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


def test_database_dumps_created(server, backup_result, expected_databases, backup_metadata):
    """Test that all database dump files are created and valid"""
    backup_dir = backup_result['backup_dir']
    database_mapping = backup_metadata.get('database_mapping', {})

    for database_name in expected_databases:
        actual_db_name = database_mapping.get(database_name, database_name)
        dump_file = f"{actual_db_name}.dump"
        dump_path = f"{backup_dir}/{dump_file}"
        file_check = server.file(dump_path)
        assert file_check.exists, f"Database dump {dump_file} should exist at {dump_path}"
        assert file_check.is_file, f"{dump_file} should be a file"
        assert file_check.size > 0, f"{dump_file} should not be empty"
        assert file_check.mode & 0o400, f"{dump_file} should be readable by owner"

        # Verify pg_dump custom format
        result = server.run(f"head -c 5 {dump_path}")
        assert result.rc == 0
        assert result.stdout.startswith('PGDMP'), \
            f"{dump_file} should be a valid pg_dump custom format file (should start with PGDMP)"


@pytest.mark.feature("iop")
def test_iop_database_dumps_created(server, backup_result, backup_metadata):
    """Test that all IOP database dump files are created and valid"""
    backup_dir = backup_result['backup_dir']
    database_mapping = backup_metadata.get('database_mapping', {})

    expected_iop_databases = [
        'iop_advisor',
        'iop_compliance',
        'iop_inventory',
        'iop_remediation',
        'iop_vmaas',
        'iop_vulnerability',
    ]

    for db_name in expected_iop_databases:
        actual_db_name = database_mapping.get(db_name, db_name)
        dump_file = f"{actual_db_name}.dump"
        dump_path = f"{backup_dir}/{dump_file}"
        file_check = server.file(dump_path)
        assert file_check.exists, f"IOP database dump {dump_file} should exist at {dump_path}"
        assert file_check.is_file, f"{dump_file} should be a file"
        assert file_check.size > 0, f"{dump_file} should not be empty"
        assert file_check.mode & 0o400, f"{dump_file} should be readable by owner"

        # Verify pg_dump custom format
        result = server.run(f"head -c 5 {dump_path}")
        assert result.rc == 0
        assert result.stdout.startswith('PGDMP'), \
            f"{dump_file} should be a valid pg_dump custom format file (should start with PGDMP)"


def test_foremanctl_state_archived(server, backup_result):
    """
    Test that foremanctl state directory is archived.

    The backup role archives the controller's obsah_state_path to capture
    deployment state including secrets and configuration. This works for:
    - Local deployment: controller and target are the same machine
    - Quadlet deployment: controller has the state, archive transferred to target
    - Proxy deployment: similar to quadlet
    """
    backup_dir = backup_result['backup_dir']
    state_archive = f"{backup_dir}/foremanctl-state.tar.gz"

    file_check = server.file(state_archive)
    assert file_check.exists, "foremanctl-state.tar.gz should exist"
    assert file_check.is_file, "foremanctl-state.tar.gz should be a file"
    assert file_check.size > 0, "foremanctl-state.tar.gz should not be empty"
    assert file_check.mode & 0o400, "foremanctl-state.tar.gz should be readable by owner"

    result = server.run(f"tar -tzf {state_archive} | head -5")
    assert result.rc == 0, "foremanctl-state.tar.gz should be a valid tar.gz archive"


def test_foremanctl_state_archive_contents(server, backup_result, state_with_stale_snapshot):
    """Test that foremanctl state archive contains expected deployment files"""
    backup_dir = backup_result['backup_dir']
    state_archive = f"{backup_dir}/foremanctl-state.tar.gz"

    # Get archive contents
    result = server.run(f"tar -tzf {state_archive}")
    assert result.rc == 0, "Should be able to list archive contents"

    archive_contents = result.stdout
    file_list = [f for f in archive_contents.split('\n') if f and not f.endswith('/')]

    assert len(file_list) > 0, "Archive should contain at least one file"
    assert f'{state_with_stale_snapshot.name}/parameters.yaml' in file_list, \
        'Full backups must include unchanged deployment parameters despite a stale snapshot'


def test_pulp_content_archived(server, backup_result):
    backup_dir = backup_result['backup_dir']
    pulp_archive = f"{backup_dir}/pulp-content.tar.gz"

    file_check = server.file(pulp_archive)
    assert file_check.exists, "pulp-content.tar.gz should exist"
    assert file_check.is_file, "pulp-content.tar.gz should be a file"
    assert file_check.size > 0, "pulp-content.tar.gz should not be empty"
    assert file_check.mode & 0o400, "pulp-content.tar.gz should be readable by owner"

    result = server.run(f"tar -tzf {pulp_archive} | head -10")
    assert result.rc == 0, "pulp-content.tar.gz should be a valid tar.gz archive"

    archive_contents = server.run(f"tar -tzf {pulp_archive}").stdout
    assert 'media' in archive_contents, "Archive should contain media directory"
    assert 'database_fields.symmetric.key' in archive_contents, "Archive should contain database encryption key"
    assert 'django_secret_key' in archive_contents, "Archive should contain django secret key"


def test_pulp_content_excludes_correct_directories(server, backup_result):
    backup_dir = backup_result['backup_dir']
    pulp_archive = f"{backup_dir}/pulp-content.tar.gz"

    archive_contents = server.run(f"tar -tzf {pulp_archive}").stdout

    assert 'media/exports' not in archive_contents, "Archive should exclude media/exports"
    assert 'media/imports' not in archive_contents, "Archive should exclude media/imports"
    assert 'media/sync_imports' not in archive_contents, "Archive should exclude media/sync_imports"


def test_metadata_file_exists(server, backup_result):
    backup_dir = backup_result['backup_dir']
    metadata_file = f"{backup_dir}/metadata.yml"

    file_check = server.file(metadata_file)
    assert file_check.exists, "metadata.yml should exist"
    assert file_check.is_file, "metadata.yml should be a file"
    assert file_check.size > 0, "metadata.yml should not be empty"
    assert file_check.mode & 0o400, "metadata.yml should be readable by owner"


def test_metadata_structure(backup_metadata, expected_databases):
    required_fields = ['hostname', 'os_version', 'type', 'timestamp', 'databases', 'database_mode']
    for field in required_fields:
        assert field in backup_metadata, f"Metadata should contain '{field}' field"

    assert backup_metadata['type'] == 'offline', "Backup type should be 'offline'"
    assert backup_metadata['incremental']['is_incremental'] is False, "Backup should not be incremental"
    assert backup_metadata['database_mode'] in ['internal', 'external'], "Database mode should be 'internal' or 'external'"

    # Verify expected databases are present
    expected_db_set = set(expected_databases)
    actual_databases = set(backup_metadata['databases'])
    assert expected_db_set == actual_databases, \
        f"Expected databases {expected_db_set} should match actual {actual_databases}"


def test_metadata_backed_up_components(backup_metadata):
    assert 'backed_up_components' in backup_metadata, "Metadata should list backed up components"

    expected_components = {'databases', 'container_images', 'foremanctl_state', 'pulp_content'}
    components_set = set(backup_metadata['backed_up_components'])

    assert expected_components.issubset(components_set), \
        f"Backed up components should include {expected_components}, got {components_set}"


@pytest.mark.feature("iop")
def test_metadata_includes_iop_databases(backup_metadata, expected_databases):
    assert 'databases' in backup_metadata, "Metadata should contain 'databases' field"

    # With IOP enabled, expected_databases fixture should include IOP databases
    expected_db_set = set(expected_databases)
    actual_databases = set(backup_metadata['databases'])

    # Verify IOP databases are present
    # Note: These are the 'name' values from database.yml, not the actual PostgreSQL database names
    expected_iop_databases = {
        'iop_advisor',
        'iop_compliance',
        'iop_inventory',
        'iop_remediation',
        'iop_vmaas',
        'iop_vulnerability',
    }
    assert expected_iop_databases.issubset(actual_databases), \
        f"With IOP enabled, databases should include {expected_iop_databases}, got {actual_databases}"

    assert expected_db_set == actual_databases, \
        f"Expected databases {expected_db_set} should match actual {actual_databases}"


def test_metadata_timestamp_valid(backup_result, backup_metadata):
    backup_dir_name = backup_result['backup_dir_name']
    dir_timestamp = backup_dir_name.replace('foreman-backup-', '')

    assert backup_metadata['timestamp'] == dir_timestamp, \
        "Metadata timestamp should match backup directory timestamp"


def test_health_check_passes_after_backup(server, backup_result):
    """Verify system is healthy after backup using foremanctl health check"""
    result = subprocess.run(['./foremanctl', 'health'], capture_output=True, text=True)
    assert result.returncode == 0, f"Health check should pass after backup. Output:\n{result.stdout}\n{result.stderr}"


def active_unit_timestamps(server, *patterns):
    units = server.check_output(
        'systemctl list-units --state=active --output=json ' + ' '.join(['%s'] * len(patterns)), *patterns,
    )
    return {
        unit['unit']: server.check_output('systemctl show --value -p ActiveEnterTimestampMonotonic %s', unit['unit'])
        for unit in json.loads(units)
    }


@pytest.mark.parametrize('case', ['split', 'skip', 'failure'])
def test_online_backup(server, server_hostname, server_fqdn, local_request, expected_databases, case):
    workers = active_unit_timestamps(server, 'pulp-worker@*.service', 'dynflow-sidekiq@worker*.service')
    kept = active_unit_timestamps(server, 'foreman.target', 'foreman.service', 'dynflow-sidekiq@orchestrator.service',
                                  'pulp-api.service', 'pulp-content.service', 'candlepin.service', 'postgresql.service',
                                  'valkey.service')
    assert workers
    if 'foreman.service' in kept:
        assert {'dynflow-sidekiq@worker.service', 'dynflow-sidekiq@worker-hosts-queue.service'} <= workers.keys()
        assert 'dynflow-sidekiq@orchestrator.service' in kept
    if 'pulp-api.service' in kept:
        assert any(unit.startswith('pulp-worker@') for unit in workers)

    directory = server.check_output('mktemp -d /tmp/foremanctl-online-backup-XXXXXXXX')
    args = ['./foremanctl', 'backup', '--online', directory, '--target-host', server_hostname]
    env = os.environ.copy()
    if case == 'failure':
        env['OBSAH_ALLOW_EXTRA_VARS'] = 'true'
        args.extend(['--extra-vars', f'backup_pulp_storage_path={directory}/missing'])
    elif case == 'split':
        args.extend(['--tar-volume-size', '5M'])
    else:
        args.append('--skip-pulp-content')

    saw_workers_stopped = False
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            backup = pool.submit(subprocess.run, args, env=env, capture_output=True, text=True, timeout=600)
            while not backup.done():
                response = local_request.get(f'https://{server_fqdn}/api/status', auth=('admin', 'changeme'),
                                             verify=False, timeout=5)
                assert response.status_code == 200
                states = server.run('systemctl is-active ' + ' '.join(['%s'] * len(workers)), *workers)
                saw_workers_stopped |= set(states.stdout.splitlines()) == {'inactive'}
                time.sleep(0.5)
            result = backup.result()

        assert saw_workers_stopped, result.stdout
        restarted = active_unit_timestamps(server, *workers)
        assert restarted.keys() == workers.keys()
        assert all(restarted[unit] != workers[unit] for unit in workers)
        assert active_unit_timestamps(server, *kept) == kept
        if case == 'failure':
            assert result.returncode != 0
            assert 'Backup failed' in result.stdout
            assert not server.check_output('find %s -name metadata.yml', directory)
        else:
            assert result.returncode == 0, result.stdout + result.stderr
            metadata_file = server.check_output('find %s -name metadata.yml', directory)
            metadata = yaml.safe_load(server.file(metadata_file).content_string)
            assert metadata['type'] == 'online'
            assert ('pulp_content' in metadata['backed_up_components']) == (case == 'split')
            assert (metadata['pulp_volume_count'] > 0) == (case == 'split')
            for database in expected_databases:
                dump = Path(metadata_file).parent / (metadata['database_mapping'][database] + '.dump')
                assert server.file(str(dump)).size > 0
    finally:
        server.run('rm -rf -- %s', directory)
