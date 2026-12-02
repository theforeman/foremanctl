"""Regression test for SAT-54336: backup preflight must fail on index corruption.

The test creates a scratch table whose unique index is out of sync with the
heap (rows inserted while pg_index.indisready was false). amcheck reports
"lacks matching index tuple" for it, which must make `foremanctl checks` and
`foremanctl backup` fail instead of continuing.

Uses the shared `server` testinfra fixture from tests/conftest.py.
PostgreSQL runs in a container named "postgresql"; amcheck must be available
in the image (PostgreSQL contrib).
"""

import shlex

import pytest

DB = "foreman"
TABLE = "public.zz_amcheck_demo"
INDEX = "public.zz_amcheck_demo_idx"
PG = "podman exec postgresql psql -U postgres -d {db} -v ON_ERROR_STOP=1 -At -c "


def psql(server, sql, db=DB):
    result = server.run(PG.format(db=db) + shlex.quote(sql))
    assert result.rc == 0, f"psql failed: {sql}\n{result.stderr}"
    return result.stdout.strip()


def output(result):
    return result.stdout + result.stderr


@pytest.fixture
def amcheck_extension(server):
    """Make sure amcheck is installed; remove it afterwards only if we added it."""
    existed = psql(server, "SELECT 1 FROM pg_extension WHERE extname = 'amcheck'") == "1"
    if not existed:
        psql(server, "CREATE EXTENSION amcheck")
    yield
    if not existed:
        psql(server, "DROP EXTENSION IF EXISTS amcheck")


@pytest.fixture
def corrupted_index(server, amcheck_extension):
    """Scratch table with a unique index that is missing 100 heap rows."""
    psql(server, f"DROP TABLE IF EXISTS {TABLE}")
    psql(server, f"CREATE TABLE {TABLE} (id int)")
    psql(server, f"INSERT INTO {TABLE} SELECT generate_series(1, 1000)")
    psql(server, f"CREATE UNIQUE INDEX zz_amcheck_demo_idx ON {TABLE} (id)")
    # The foreman database user must be able to read it, otherwise pg_dump
    # fails later for an unrelated reason.
    psql(server, f"GRANT ALL ON {TABLE} TO foreman")
    psql(server, f"UPDATE pg_index SET indisready = false WHERE indexrelid = '{INDEX}'::regclass")
    psql(server, f"INSERT INTO {TABLE} SELECT generate_series(1001, 1100)")
    psql(server, f"UPDATE pg_index SET indisready = true WHERE indexrelid = '{INDEX}'::regclass")
    yield
    psql(server, f"DROP TABLE IF EXISTS {TABLE}")


def test_fixture_really_corrupts_the_index(server, corrupted_index):
    """Guard: if this fails, the tests below prove nothing."""
    result = server.run(
        PG.format(db=DB)
        + shlex.quote(f"SELECT bt_index_check('{INDEX}'::regclass, true)")
    )
    assert result.rc != 0
    assert "lacks matching index tuple" in result.stderr


def test_checks_fail_on_corrupted_index(server, corrupted_index):
    result = server.run("foremanctl checks")
    text = output(result)
    assert result.rc != 0
    assert "database index check (amcheck) failed" in text
    assert "lacks matching index tuple" in text


def test_backup_aborts_in_preflight_on_corrupted_index(server, corrupted_index, tmp_path_factory):
    backup_dir = "/var/tmp/foremanctl-amcheck-test"
    server.run(f"rm -rf {backup_dir}")
    try:
        result = server.run(f"foremanctl backup --skip-pulp-content {backup_dir}")
        text = output(result)
        assert result.rc != 0
        assert "Backup failed" in text
        assert "database index check (amcheck) failed" in text
        # Preflight runs before the timestamped directory is created and
        # before services are stopped.
        assert server.run(f"ls -d {backup_dir}/foreman-backup-*").rc != 0
        assert server.service("foreman.target").is_running
    finally:
        server.run(f"rm -rf {backup_dir}")


def test_checks_pass_after_reindex(server, corrupted_index):
    psql(server, f"REINDEX INDEX {INDEX}")
    result = server.run("foremanctl checks")
    text = output(result)
    assert result.rc == 0, text
    assert "foreman database index check: PASSED" in text
