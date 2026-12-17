import pytest


@pytest.fixture(scope="module")
def upgraded_environment(server):
    if not server.file("/etc/containers/systemd/foreman-upgrade-run.container").exists:
        pytest.skip("Not an upgraded environment")


def test_upgrade_run_service_succeeded(server, upgraded_environment):
    result = server.run("systemctl show --property=ExecMainStatus --value foreman-upgrade-run.service")
    assert result.rc == 0
    assert result.stdout.strip() == "0"


def test_upgrade_tasks_executed(server, upgraded_environment):
    # Scope to the most recent run; failed tasks from earlier upgrade
    # attempts stay in the journal and must not fail a later clean run
    invocation = server.run("systemctl show --property=InvocationID --value foreman-upgrade-run.service")
    assert invocation.rc == 0
    assert invocation.stdout.strip()
    result = server.run(f"journalctl _SYSTEMD_INVOCATION_ID={invocation.stdout.strip()}")
    assert result.rc == 0
    assert "Upgrade Step" in result.stdout
    assert "Failed upgrade task" not in result.stdout


def test_upgrade_indexing_service_succeeded(server, upgraded_environment):
    # ActiveState distinguishes a completed oneshot (active via RemainAfterExit)
    # from a unit that never existed, where ExecMainStatus still reads 0
    result = server.run("systemctl show --property=ActiveState,ExecMainStatus foreman-upgrade-index.service")
    assert result.rc == 0
    assert "ActiveState=active" in result.stdout
    assert "ExecMainStatus=0" in result.stdout


def test_sync_plans_reenabled(server, upgraded_environment):
    assert not server.file("/var/lib/foremanctl/sync-plans.yml").exists
