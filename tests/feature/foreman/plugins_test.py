import pytest


@pytest.mark.feature('openscap')
def test_foreman_openscap_plugin(foreman_plugins):
    assert 'foreman_openscap' in foreman_plugins


@pytest.mark.feature('azure-rm')
def test_foreman_compute_resources_azure_rm(foreman_plugins):
    assert 'foreman_azure_rm' in foreman_plugins


@pytest.mark.feature('google')
def test_foreman_compute_resources_google(foreman_plugins):
    assert 'foreman_google' in foreman_plugins
