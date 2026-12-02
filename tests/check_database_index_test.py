"""Regression test for SAT-54336: backup preflight must fail on index corruption.

The test creates a scratch table whose unique index is out of sync with the
heap (rows inserted while pg_index.indisready was false). amcheck reports
"lacks matching index tuple" for it, which must make `foremanctl checks` and
`foremanctl backup` fail instead of continuing.

Requires an internal Foreman database (local postgresql container). Content
proxy and external-database CI jobs are skipped.
"""

import shlex
import subprocess

import pytest

pytestmark = pytest.mark.feature("foreman")

DB = "foreman"
TABLE = "public.zz_amcheck_demo"
INDEX = "public.zz_amcheck_demo_idx"
PG = "podman exec postgresql psql -U postgres -d {db} -v ON_ERROR_STOP=1 -At -c "
BACKUP_DIR = "/var/tmp/foremanctl-amcheck-test"


def psql(host, sql, db=DB):
    result = host.run(PG.format(db=db) + shlex.quote(sql))
    assert result.rc == 0, f"psql failed: {sql}\n{result.stderr}"
    return result.stdout.strip()


def output(result):
    return result.stdout + result.stderr


@pytest.fixture
def amcheck_extension(database, database_mode):
    """Make sure amcheck is installed; remove it afterwards only if we added it."""
    if database_mode != "internal":
        pytest.skip("amcheck fixture requires a local postgresql container")

    existed = psql(database, "SELECT 1 FROM pg_extension WHERE extname = 'amcheck'") == "1"
    if not existed:
        psql(database, "CREATE EXTENSION amcheck")
    yield
    if not existed:
        psql(database, "DROP EXTENSION IF EXISTS amcheck")


@pytest.fixture
def corrupted_index(database, amcheck_extension):
    """Scratch table with a unique index that is missing 100 heap rows."""
    psql(database, f"DROP TABLE IF EXISTS {TABLE}")
    psql(database, f"CREATE TABLE {TABLE} (id int)")
    psql(database, f"INSERT INTO {TABLE} SELECT generate_series(1, 1000)")
    psql(database, f"CREATE UNIQUE INDEX zz_amcheck_demo_idx ON {TABLE} (id)")
    # The foreman database user must be able to read it, otherwise pg_dump
    # fails later for an unrelated reason.
    psql(database, f"GRANT ALL ON {TABLE} TO foreman")
    psql(database, f"UPDATE pg_index SET indisready = false WHERE indexrelid = '{INDEX}'::regclass")
    psql(database, f"INSERT INTO {TABLE} SELECT generate_series(1001, 1100)")
    psql(database, f"UPDATE pg_index SET indisready = true WHERE indexrelid = '{INDEX}'::regclass")
    yield
    psql(database, f"DROP TABLE IF EXISTS {TABLE}")


def test_fixture_really_corrupts_the_index(database, corrupted_index):
    """Guard: if this fails, the tests below prove nothing."""
    result = database.run(
        PG.format(db=DB)
        + shlex.quote(f"SELECT bt_index_check('{INDEX}'::regclass, true)")
    )
    assert result.rc != 0
    assert "lacks matching index tuple" in result.stderr


def test_checks_fail_on_corrupted_index(corrupted_index):
    # checks has no --target-host; run from the controller checkout against the
    # default inventory host (quadlet), matching tests/health_test.py.
    result = subprocess.run(["./foremanctl", "checks"], capture_output=True, text=True)
    text = output(result)
    assert result.returncode != 0
    assert "database index check (amcheck) failed" in text
    assert "lacks matching index tuple" in text


def test_backup_aborts_in_preflight_on_corrupted_index(server, server_hostname, corrupted_index):
    server.run(f"rm -rf {BACKUP_DIR}")
    try:
        result = subprocess.run(
            [
                "./foremanctl",
                "backup",
                "--skip-pulp-content",
                BACKUP_DIR,
                "--target-host",
                server_hostname,
            ],
            capture_output=True,
            text=True,
        )
        text = output(result)
        assert result.returncode != 0
        assert "Backup failed" in text
        assert "database index check (amcheck) failed" in text
        # Preflight runs before the timestamped directory is created and
        # before services are stopped.
        assert server.run(f"ls -d {BACKUP_DIR}/foreman-backup-*").rc != 0
        assert server.service("foreman.target").is_running
    finally:
        server.run(f"rm -rf {BACKUP_DIR}")


def test_checks_pass_after_reindex(database, corrupted_index):
    psql(database, f"REINDEX INDEX {INDEX}")
    result = subprocess.run(["./foremanctl", "checks"], capture_output=True, text=True)
    text = output(result)
    assert result.returncode == 0, text
    assert "foreman database index check: PASSED" in text
