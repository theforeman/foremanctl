import pytest


@pytest.mark.feature('openscap')
def test_hammer_openscap_command(server):
    hammer = server.run("hammer scap-content --help")
    assert hammer.succeeded


def test_hammer_ping(server):
    hammer = server.run("hammer ping")
    assert hammer.succeeded


def test_hammer_organizations_list(server):
    hammer = server.run("hammer organization list")
    assert hammer.succeeded
