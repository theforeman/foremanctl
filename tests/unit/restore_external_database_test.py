import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ('initdb', 'pg_ctl', 'pg_dump', 'pg_restore', 'psql', 'ansible-playbook')


@pytest.mark.skipif(os.getuid() == 0 or not all(shutil.which(tool) for tool in TOOLS),
                    reason='Requires a non-root user, Ansible and PostgreSQL client and server binaries')
def test_restore_external_databases_as_application_users(tmp_path):
    cluster = tmp_path / 'cluster'
    subprocess.run(['initdb', '-D', cluster, '-U', 'postgres', '--auth=trust'], check=True, capture_output=True)
    (cluster / 'pg_hba.conf').write_text('local all postgres trust\nlocal all all scram-sha-256\n')
    # PostgreSQL limits the length of Unix socket paths, including on macOS.
    with tempfile.TemporaryDirectory(dir='/tmp') as socket_dir:
        env = dict(os.environ, PGHOST=socket_dir, PGPORT='5432', PGDATABASE='postgres', PGUSER='postgres')

        def sql(statement, **connection):
            return subprocess.check_output(
                ['psql', '-XAtw', '-v', 'ON_ERROR_STOP=1', '-c', statement],
                env=env | connection, text=True,
            ).strip()

        subprocess.run(['pg_ctl', '-D', cluster, '-l', tmp_path / 'postgres.log',
                        '-o', f"-k {socket_dir} -c listen_addresses=''", '-w', 'start'], check=True)
        try:
            params = {'database_mode': 'external', 'database_host': socket_dir}
            mapping = {'foreman': 'foreman_db', 'pulp': 'pulpcore'}
            for component, database in mapping.items():
                sql(f"CREATE ROLE {component} LOGIN PASSWORD '{component}-test'")
                sql(f'CREATE DATABASE {database} OWNER {component}')
                app = dict(PGDATABASE=database, PGUSER=component, PGPASSWORD=f'{component}-test')
                sql(f'ALTER SCHEMA public OWNER TO postgres; GRANT CREATE ON SCHEMA public TO {component}; '
                    "COMMENT ON SCHEMA public IS 'backup comment'", PGDATABASE=database)
                sql('CREATE TABLE sample (id int PRIMARY KEY); INSERT INTO sample VALUES (1)', **app)
                sql("COMMENT ON TABLE sample IS 'application comment'", **app)
                sql('CREATE SCHEMA app; CREATE TABLE app.events (id int) PARTITION BY RANGE (id); '
                    'CREATE TABLE app.events_2025 PARTITION OF app.events FOR VALUES FROM (0) TO (10001); '
                    'ALTER TABLE app.events_2025 ADD PRIMARY KEY (id); '
                    'INSERT INTO app.events SELECT generate_series(1, 10000)', **app)
                subprocess.run(['pg_dump', '-Fc', '-f', tmp_path / f'{database}.dump'], env=env | app, check=True)
                sql("COMMENT ON SCHEMA public IS 'current DBA comment'", PGDATABASE=database)
                sql('UPDATE sample SET id = 2; CREATE TABLE app.later '
                    '(id int REFERENCES sample, event_id int REFERENCES app.events_2025)', **app)
                params[f'{component}_database_name'] = database
                params[f'{component}_database_password'] = app['PGPASSWORD']

            play = tmp_path / 'restore.yaml'
            play.write_text(yaml.safe_dump([{
                'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
                'vars_files': [str(ROOT / 'src/vars/database.yml')],
                'vars': {'ansible_python_interpreter': sys.executable,
                         'obsah_state_path': str(tmp_path), 'restore_backup_dir': str(tmp_path),
                         'restore_backup_metadata': {'databases': list(mapping), 'database_mapping': mapping}},
                'tasks': [{'ansible.builtin.include_role': {'name': 'restore',
                                                            'tasks_from': 'restore_external_databases.yaml'}}],
            }]))

            def restore(settings):
                (tmp_path / 'parameters.yaml').write_text(yaml.safe_dump(settings))
                return subprocess.run(['ansible-playbook', '-i', 'localhost,', play], capture_output=True, text=True,
                                      env=os.environ | {'ANSIBLE_ROLES_PATH': str(ROOT / 'src/roles')})

            # The second login must be verified before the first database changes.
            rejected = restore(params | {'pulp_database_password': 'incorrect'})
            assert rejected.returncode != 0
            assert 'External database check failed for pulp' in rejected.stdout, rejected.stdout + rejected.stderr
            assert sql('SELECT id FROM sample', PGDATABASE='foreman_db') == '2'

            # The second dump has a valid TOC but is missing part of its table data.
            archive = tmp_path / 'pulpcore.dump'
            original = archive.read_bytes()
            archive.write_bytes(original[:len(original) // 2])
            subprocess.run(['pg_restore', '--list', archive], capture_output=True, check=True)
            rejected = restore(params)
            assert rejected.returncode != 0
            assert 'External database check failed for pulp' in rejected.stdout
            assert sql('SELECT id FROM sample', PGDATABASE='foreman_db') == '2'
            archive.write_bytes(original)

            # A DBA-owned dependency must cause a rollback, including the FK cleanup.
            sql('CREATE VIEW monitor AS SELECT id FROM sample', PGDATABASE='foreman_db')
            blocked = restore(params)
            assert blocked.returncode != 0
            assert 'External database restore failed for foreman' in blocked.stdout
            assert sql('SELECT id FROM monitor', PGDATABASE='foreman_db') == '2'
            assert sql("SELECT count(*) FROM pg_constraint WHERE conrelid = 'app.later'::regclass",
                       PGDATABASE='foreman_db') == '2'
            sql('DROP VIEW monitor', PGDATABASE='foreman_db')

            original_oid = sql("SELECT oid FROM pg_database WHERE datname = 'foreman_db'")
            for _ in range(2):
                result = restore(params)
                assert result.returncode == 0, result.stdout + result.stderr
                assert 'foreman-test' not in result.stdout
                for database in mapping.values():
                    assert sql("SELECT id, to_regclass('app.later') IS NULL FROM sample", PGDATABASE=database) == '1|t'
                    assert sql('SELECT count(*) FROM app.events_2025', PGDATABASE=database) == '10000'
                    assert sql("SELECT obj_description('public'::regnamespace, 'pg_namespace')",
                               PGDATABASE=database) == 'current DBA comment'
                    assert sql("SELECT obj_description('sample'::regclass, 'pg_class')",
                               PGDATABASE=database) == 'application comment'
            assert sql("SELECT oid FROM pg_database WHERE datname = 'foreman_db'") == original_oid
        finally:
            subprocess.run(['pg_ctl', '-D', cluster, '-m', 'fast', '-w', 'stop'], check=True)
