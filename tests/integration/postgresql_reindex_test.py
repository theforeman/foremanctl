"""Controller-side tests using the normal Forge VM fixtures and real Ansible tasks.

Enable only against a disposable development VM; repair stops foreman.target.
"""

import json
import os
import shlex
import subprocess
import time
from pathlib import Path
from pathlib import PurePosixPath

import pytest

from tests.conftest import OBSAH_INVENTORY

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'tests/fixtures/postgresql_reindex'
# Published official postgres:16.15-bookworm and postgres:16.16-bookworm.
IMAGES = {
    'old': 'docker.io/library/postgres@sha256:5264710be20f409750ac6dc4e5706dcef929c87e241605463f0f9aefa932a8d9',
    'new': 'docker.io/library/postgres@sha256:cd0e9518bda5f2ea667ff84d22795d089720c883f288e215d97ce57437e8ef37',
}
pytestmark = pytest.mark.skipif(
    os.environ.get('FOREMANCTL_REINDEX_INTEGRATION') != '1',
    reason='requires explicit opt-in against a disposable systemd/Podman VM',
)


@pytest.fixture(scope='module')
def postgresql_images(server):
    for image in IMAGES.values():
        server.check_output('podman pull %s', image)
    return IMAGES


class PostgreSQL:
    name = 'foremanctl-reindex-integration'

    def __init__(self, host, hostname, logs, images):
        self.host, self.hostname, self.logs, self.images = host, hostname, logs, images
        self.path = PurePosixPath(self.run('mktemp', '-d', '/var/tmp/foremanctl-reindex-test.XXXXXX').stdout.strip())
        self.data = self.path / 'data'
        self.run('mkdir', '-m', '0700', str(self.data))
        self.run('chown', '999:999', str(self.data))
        self.password = 'integration-only-password'
        self.databases = ['postgres']
        self.play_count = 0
        self.port = int(self.run('python3', '-c',
            'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])').stdout)
        self.unit = PurePosixPath('/etc/systemd/system') / f'{self.name}.service'
        assert not self.host.file(str(self.unit)).exists, 'Refusing to overwrite an existing unit'
        self.write(self.unit,
            '[Unit]\nPartOf=foreman.target\n[Service]\nType=oneshot\nRemainAfterExit=yes\n'
            f'ExecStart=/usr/bin/podman start {self.name}\nExecStop=/usr/bin/podman stop {self.name}\n'
            'ExecStartPost=/usr/bin/timeout 60 /bin/sh -c '
            f"'until /usr/bin/pg_isready --host=127.0.0.1 --port={self.port} --quiet; "
            "do /usr/bin/sleep 0.2; done'\n"
        )
        self.run('systemctl', 'daemon-reload')

    def run(self, *args, check=True):
        command = shlex.join(args)
        return self.host.run_expect([0], command) if check else self.host.run(command)

    def write(self, path, content):
        self.host.run_expect([0], 'printf %%s %s > %s', content, str(path))

    @property
    def marker(self):
        return self.host.file(str(self.data / '.foreman-bpchar-reindex'))

    def start(self, image):
        self.run('podman', 'create', '--name', self.name,
                 '-e', 'POSTGRES_PASSWORD=' + self.password,
                 '-v', str(self.data) + ':/var/lib/postgresql/data:rw,Z',
                 '-p', f'127.0.0.1:{self.port}:5432', image)
        self.run('systemctl', 'start', self.name)
        for _attempt in range(60):
            if self.sql('postgres', 'SELECT 1', check=False).succeeded:
                time.sleep(2)
                return
            time.sleep(1)
        raise AssertionError('PostgreSQL fixture did not become ready')

    def sql(self, database, query, check=True):
        return self.run('env', 'PGHOST=127.0.0.1', 'PGPORT=' + str(self.port), 'PGUSER=postgres',
                        'PGPASSWORD=' + self.password, 'PGDATABASE=' + database,
                        'psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-c', query, check=check)

    def switch(self, image):
        self.run('systemctl', 'stop', self.name)
        self.run('podman', 'rm', self.name)
        self.start(image)

    def variables(self):
        return {
            'ansible_python_interpreter': '/usr/bin/python3',
            'database_management_host': '127.0.0.1', 'database_port': self.port, 'database_mode': 'internal',
            'postgresql_admin_password': self.password, 'postgresql_container_name': self.name,
            'postgresql_data_dir': str(self.data),
            'postgresql_databases': [{'name': name} for name in self.databases],
            'test_plan_file': str(self.logs / 'plan.json'),
        }

    def play(self, fixture='run_maintenance.yaml', **overrides):
        extra = self.logs / 'variables.json'
        extra.write_text(json.dumps(self.variables() | overrides))
        extra.chmod(0o600)
        config = self.logs / 'ansible.cfg'
        config.write_text('[defaults]\nstdout_callback=default\nroles_path=' + str(ROOT / 'src/roles') + '\n')
        env = os.environ | {'ANSIBLE_CONFIG': str(config),
                            'ANSIBLE_COLLECTIONS_PATH': str(ROOT / 'build/collections/foremanctl'),
                            'ANSIBLE_COLLECTIONS_SCAN_SYS_PATH': 'false',
                            'ANSIBLE_FILTER_PLUGINS': str(ROOT / 'src/filter_plugins')}
        result = subprocess.run(['ansible-playbook', '-i', OBSAH_INVENTORY, '--limit', self.hostname,
                                 str(FIXTURES / fixture), '-e', '@' + str(extra)],
                                text=True, capture_output=True, cwd=ROOT, env=env)
        self.play_count += 1
        (self.logs / f'ansible-{self.play_count}.log').write_text(result.stdout + result.stderr)
        return result

    def close(self):
        self.run('systemctl', 'stop', self.name, check=False)
        self.run('podman', 'rm', '-f', self.name, check=False)
        self.run('rm', '-f', str(self.unit))
        self.run('rm', '-rf', str(self.unit) + '.d', str(self.path))
        self.run('systemctl', 'daemon-reload')
        self.run('systemctl', 'start', 'foreman.target')


@pytest.fixture
def pg(server, server_hostname, tmp_path, request, postgresql_images):
    assert server.service('foreman.target').is_running
    image = postgresql_images['old' if getattr(request, 'param', None) == 'old' else 'new']
    pg = PostgreSQL(server, server_hostname, tmp_path, postgresql_images)
    try:
        pg.start(image)
        yield pg
    finally:
        pg.close()


def target_timestamp(pg):
    return pg.run('systemctl', 'show', 'foreman.target', '-p', 'ActiveEnterTimestampMonotonic', '--value').stdout


def filenodes(pg):
    return json.loads(pg.sql('postgres', "SELECT json_object_agg(relname,relfilenode) FROM pg_class WHERE relname LIKE 'review_%' AND relkind='i'").stdout)


def test_no_candidates_records_completion_without_an_outage(pg):
    pg.sql('postgres', 'CREATE TABLE review_empty(id int); CREATE INDEX review_integer ON review_empty(id);')
    before = target_timestamp(pg)
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads((pg.logs / 'plan.json').read_text()) == []
    assert pg.marker.exists
    assert target_timestamp(pg) == before


@pytest.mark.parametrize('pg', ['old'], indirect=True)
def test_older_release_does_not_record_completion_or_stop_services(pg):
    before = target_timestamp(pg)
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    assert not pg.marker.exists
    assert target_timestamp(pg) == before


def test_standalone_maintenance_does_not_manage_application_services(pg):
    pg.sql('postgres', 'CREATE TABLE review_data(value bpchar); CREATE INDEX review_value ON review_data(value);')
    before = target_timestamp(pg)
    result = pg.play('run_standalone.yaml')
    assert result.returncode == 0, result.stdout + result.stderr
    assert pg.marker.exists
    assert target_timestamp(pg) == before


@pytest.mark.parametrize('suffix', ['', '\n'])
def test_installer_completion_survives_container_data_layout_change(pg, suffix):
    pg.sql('postgres', 'CREATE TABLE review_data(value bpchar); CREATE INDEX review_value ON review_data(value);')
    identifier = pg.sql('postgres', 'SELECT system_identifier FROM pg_control_system()').stdout.strip()
    pg.write(pg.data / '.foreman-bpchar-reindex', identifier + suffix)
    before = filenodes(pg)
    timestamp = target_timestamp(pg)
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    assert filenodes(pg) == before and target_timestamp(pg) == timestamp

    # Simulate SCLorg moving an installer cluster and its hidden marker into
    # userdata. The official test image mounts the resulting cluster directly.
    pg.run('systemctl', 'stop', pg.name)
    pg.run('podman', 'rm', pg.name)
    container_data = pg.path / 'container-data'
    pg.run('mkdir', str(container_data))
    pg.run('mv', str(pg.data), str(container_data / 'userdata'))
    pg.data = container_data / 'userdata'
    pg.start(pg.images['new'])

    result = pg.play(postgresql_data_dir=str(container_data))
    assert result.returncode == 0, result.stdout + result.stderr
    assert pg.marker.content_string.strip() == identifier
    assert filenodes(pg) == before and target_timestamp(pg) == timestamp


def test_explicit_marker_path_is_preserved(pg):
    marker = pg.path / 'custom-completion'
    result = pg.play(postgresql_bpchar_reindex_marker=str(marker))
    assert result.returncode == 0, result.stdout + result.stderr
    assert pg.host.file(str(marker)).exists
    assert not pg.marker.exists


@pytest.mark.parametrize('pg', ['old'], indirect=True)
def test_real_char_transition_repair_and_completed_rerun(pg):
    pg.sql('postgres', '''CREATE EXTENSION amcheck;
        CREATE TABLE review_data(id int, fixed char(36), value bpchar);
        INSERT INTO review_data SELECT n,n::text,n::text FROM generate_series(1,1000)n;
        CREATE INDEX review_fixed ON review_data(fixed);
        CREATE INDEX review_pattern ON review_data(fixed bpchar_pattern_ops);
        CREATE INDEX review_value ON review_data(value);
        CREATE INDEX review_multi ON review_data(id,value);
        CREATE INDEX review_expression ON review_data((left(value::text,4)::bpchar));
        CREATE INDEX review_integer ON review_data(id);
        CREATE INDEX review_include ON review_data(fixed) INCLUDE(id);
        CREATE INDEX review_hash ON review_data USING hash(value);
        CREATE INDEX review_invalid ON review_data(value);
        UPDATE pg_index SET indisvalid=false WHERE indexrelid='review_invalid'::regclass;
        CREATE TABLE review_partitioned(id int,value bpchar) PARTITION BY RANGE(id);
        CREATE TABLE review_leaf PARTITION OF review_partitioned FOR VALUES FROM(0) TO(100);
        CREATE INDEX review_parent ON review_partitioned(value);''')
    before = filenodes(pg)
    pg.switch(pg.images['new'])
    affected = ('review_fixed', 'review_pattern', 'review_value', 'review_multi',
                'review_expression', 'review_leaf_value_idx')
    for index in affected:
        error = pg.sql('postgres', f"SELECT bt_index_check('{index}'::regclass)", check=False)
        assert error.rc != 0 and 'deduplication is safe' in error.stderr
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    after = filenodes(pg)
    for index in affected:
        assert before[index] != after[index]
        pg.sql('postgres', f"SELECT bt_index_check('{index}'::regclass)")
    for index in ('review_integer', 'review_include', 'review_hash', 'review_invalid'):
        assert before[index] == after[index]
    assert pg.run('systemctl', 'is-active', '--quiet', 'foreman.target').succeeded
    timestamp = target_timestamp(pg)
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    assert filenodes(pg) == after and target_timestamp(pg) == timestamp


@pytest.mark.parametrize('failure', ['startup', 'reindex'])
def test_real_failure_keeps_services_stopped_and_retries(pg, failure):
    database = 'postgres'
    pg.sql('postgres', 'CREATE TABLE review_first(value bpchar); CREATE INDEX review_first_index ON review_first(value);')
    if failure == 'reindex':
        database = "zz review'=1"
        pg.sql('postgres', 'CREATE DATABASE "' + database + '"')
        pg.databases.append(database)
    pg.sql(database, '''CREATE TABLE review_retry(id int, value bpchar);
        INSERT INTO review_retry VALUES(1,'same');
        CREATE UNIQUE INDEX review_unique ON review_retry(value);''')
    first_filenode = pg.sql('postgres', "SELECT pg_relation_filenode('review_first_index')").stdout
    dropin = PurePosixPath(str(pg.unit) + '.d') / 'failure.conf'
    if failure == 'startup':
        pg.run('mkdir', '-p', str(dropin.parent))
        pg.write(dropin, '[Service]\nExecStartPre=/usr/bin/false\n')
        pg.run('systemctl', 'daemon-reload', check=True)
    else:
        pg.sql(database, '''UPDATE pg_index SET indisready=false WHERE indexrelid='review_unique'::regclass;
            INSERT INTO review_retry VALUES(2,'same');
            UPDATE pg_index SET indisready=true WHERE indexrelid='review_unique'::regclass;''')
    result = pg.play()
    assert result.returncode != 0
    if failure == 'reindex':
        assert 'could not create unique index' in result.stdout + result.stderr
        assert pg.sql('postgres', "SELECT pg_relation_filenode('review_first_index')").stdout != first_filenode
    else:
        assert 'Unable to start service' in result.stdout + result.stderr
    assert not pg.marker.exists
    assert not pg.run('systemctl', 'is-active', '--quiet', 'foreman.target', check=False).succeeded
    if failure == 'startup':
        pg.run('rm', str(dropin))
        pg.run('systemctl', 'daemon-reload', check=True)
        pg.run('systemctl', 'reset-failed', pg.name, check=True)
        pg.run('systemctl', 'start', pg.name, check=True)
    else:
        pg.sql(database, 'DELETE FROM review_retry WHERE id=2')
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    assert pg.marker.exists
    assert pg.run('systemctl', 'is-active', '--quiet', 'foreman.target').succeeded


def test_deferring_index_checks_preserves_real_external_connectivity_checks(pg):
    database = {'name': 'test', 'database': 'postgres', 'host': '127.0.0.1',
                'user': 'postgres', 'password': pg.password}
    variables = {'database_mode': 'external', 'checks_to_execute': ['check_database_connection'],
                 'checks_database_indexes': False, 'enabled_features': [], 'checks_databases': [database]}
    result = pg.play('run_connectivity.yaml', **variables)
    assert result.returncode == 0, result.stdout + result.stderr
    variables['checks_databases'] = [database | {'host': '127.0.0.2'}]
    result = pg.play('run_connectivity.yaml', **variables)
    assert result.returncode != 0, 'An unreachable external database must fail preflight'


def test_cluster_replacement_invalidates_completion_marker(pg):
    pg.sql('postgres', 'CREATE TABLE review_old(value bpchar); CREATE INDEX review_old_index ON review_old(value);')
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    old_identifier = pg.marker.content_string
    pg.run('systemctl', 'stop', pg.name, check=True)
    pg.run('podman', 'rm', pg.name, check=True)
    pg.run('mv', str(pg.data), str(pg.path / 'old-data'))
    pg.run('mkdir', '-m', '0700', str(pg.data))
    pg.run('chown', '999:999', str(pg.data))
    pg.start(pg.images['new'])
    # A copied completion file must not make the replacement cluster look repaired.
    pg.write(pg.data / '.foreman-bpchar-reindex', old_identifier)
    identifier = pg.sql('postgres', 'SELECT system_identifier FROM pg_control_system()').stdout.strip()
    assert identifier != old_identifier.strip()
    pg.sql('postgres', 'CREATE TABLE review_new(value bpchar); CREATE INDEX review_new_index ON review_new(value);')
    before = filenodes(pg)
    result = pg.play()
    assert result.returncode == 0, result.stdout + result.stderr
    assert pg.marker.content_string.strip() == identifier
    assert filenodes(pg)['review_new_index'] != before['review_new_index']
    assert pg.run('systemctl', 'is-active', '--quiet', 'foreman.target').succeeded
