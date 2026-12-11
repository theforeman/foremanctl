import json
import os
import time
from pathlib import Path

import pytest
import yaml

PULP_API_SOCKET = '/run/httpd.pulp-api.sock'
PULP_CONTENT_SOCKET = '/run/httpd.pulp-content.sock'
PULP_STATUS_POLL_INTERVAL = 5
PULP_STATUS_POLL_TIMEOUT = 60


@pytest.fixture(scope="module")
def pulp_status_curl(server, server_fqdn):
    return server.run(f"curl -k -s -w '%{{stderr}}%{{http_code}}' --unix-socket {PULP_API_SOCKET} http://{server_fqdn}/pulp/api/v3/status/")


@pytest.fixture(scope="module")
def pulp_status(pulp_status_curl):
    return json.loads(pulp_status_curl.stdout)


@pytest.fixture(scope="module")
def pulp_import_export_paths(obsah_params):
    return obsah_params.get('pulp_import_paths', []),  obsah_params.get('pulp_export_paths', [])


@pytest.fixture(scope="module")
def pulp_smart_proxy_settings(server):
    py = (
        'from django.conf import settings; import json; '
        'print(json.dumps({"rhsm_url": settings.SMART_PROXY_RHSM_URL}))'
    )
    return json.loads(server.check_output(f"podman exec pulp-api pulpcore-manager shell -c '{py}'"))


def test_pulp_api_service(server):
    pulp_api = server.service("pulp-api")
    assert pulp_api.is_running


def test_pulp_content_service(server):
    pulp_content = server.service("pulp-content")
    assert pulp_content.is_running


def test_pulp_worker_services(server):
    result = server.run("systemctl list-units --all --type=service --no-legend 'pulp-worker@*.service' | awk '{print $1}'")
    worker_services = [s.strip() for s in result.stdout.split('\n') if s.strip()]
    assert len(worker_services) > 0

    for worker_service in worker_services:
        worker = server.service(worker_service)
        assert worker.is_running


def test_pulp_api_socket(server):
    assert server.socket(f"unix://{PULP_API_SOCKET}").is_listening


def test_pulp_content_socket(server):
    assert server.socket(f"unix://{PULP_CONTENT_SOCKET}").is_listening


def test_pulp_status(pulp_status_curl):
    assert pulp_status_curl.succeeded
    assert pulp_status_curl.stderr == '200'


def test_pulp_status_database_connection(pulp_status):
    assert pulp_status['database_connection']['connected']


def test_pulp_status_redis_connection(pulp_status):
    assert pulp_status['redis_connection']['connected']


def test_pulp_status_api(pulp_status):
    assert pulp_status['online_api_apps']


def test_pulp_status_content(pulp_status):
    assert pulp_status['online_content_apps']


def _fetch_pulp_status(server, server_fqdn):
    result = server.run(
        f"curl -k -s -w '%{{stderr}}%{{http_code}}' --unix-socket {PULP_API_SOCKET} "
        f"http://{server_fqdn}/pulp/api/v3/status/"
    )
    if not result.succeeded or result.stderr != '200':
        return None
    try:
        status = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return status if isinstance(status, dict) else None


def test_pulp_status_workers(server, server_fqdn):
    # Workers can take a moment to heartbeat after systemd reports them running.
    deadline = time.monotonic() + PULP_STATUS_POLL_TIMEOUT
    status = None
    while time.monotonic() < deadline:
        status = _fetch_pulp_status(server, server_fqdn)
        if status and status.get('online_workers'):
            return
        time.sleep(PULP_STATUS_POLL_INTERVAL)

    assert status and status.get('online_workers'), "Pulp workers did not appear online in status endpoint"


def test_pulp_volumes(server):
    assert server.file("/var/lib/pulp").is_directory


def test_pulp_worker_target(server):
    pulp_worker_target = server.service("pulp-worker.target")
    assert pulp_worker_target.is_running
    assert pulp_worker_target.is_enabled


def test_pulp_manager_check(server):
    result = server.run("podman exec -ti pulp-api pulpcore-manager check --deploy")
    assert result.succeeded


@pytest.mark.parametrize("container", ["pulp-api", "pulp-content", "pulp-worker-1"])
def test_pulp_allowed_content_checksums_settings(server, container):
    state_dir = Path(os.environ.get('OBSAH_STATE', '.var/lib/foremanctl'))
    saved = yaml.safe_load((state_dir / 'pulp-allowed-content-checksums.yaml').read_text())
    optional_checksums = saved['pulp_allowed_content_checksums']
    assert 'sha256' not in optional_checksums
    expected = ['sha256', *optional_checksums]
    py = (
        'from django.conf import settings; import json; '
        'print(json.dumps(list(settings.ALLOWED_CONTENT_CHECKSUMS)))'
    )
    result = server.run(f"podman exec {container} pulpcore-manager shell -c '{py}'")
    assert result.succeeded, result.stderr
    checksums = json.loads(result.stdout)
    assert 'sha256' in checksums
    assert sorted(checksums) == sorted(expected)


def test_pulp_allowed_hosts_settings(server, server_fqdn, obsah_params):
    expected_hosts = [server_fqdn, 'localhost'] + (
        obsah_params.get('server_aliases') or []
    )
    py = 'from django.conf import settings; import json; print(json.dumps(list(settings.ALLOWED_HOSTS)))'
    result = server.run(f"podman exec pulp-api pulpcore-manager shell -c '{py}'")
    assert result.succeeded
    assert json.loads(result.stdout) == expected_hosts


def test_pulp_host_injection(server):
    cmd = server.run(
        f"curl -k -s -w '%{{stderr}}%{{http_code}}' --unix-socket {PULP_API_SOCKET} "
        "-H 'Host: evil.hackers.test' http://evil.hackers.test/pulp/api/v3/status/"
    )
    assert cmd.succeeded
    assert cmd.stderr == '400'


def test_pulp_host_injection_via_httpd(curl_request):
    host = 'unauthorized.example'
    request = {
        'base_url': f"https://{host}",
        'headers': {'Host': host},
        'resolve': f"{host}:443:127.0.0.1",
        'insecure': True,
    }
    status = curl_request('pulp/api/v3/status/', **request)
    assert status.succeeded, f"Failed to query Pulp via httpd: {status.stderr}"
    assert status.stdout.strip() == '400', f"Expected HTTP 400, got {status.stdout.strip()}"


def test_pulp_import_export_settings(server, pulp_import_export_paths):
    expected_import_paths, expected_export_paths = pulp_import_export_paths
    py = 'from django.conf import settings; import json; print(json.dumps({"import": list(settings.ALLOWED_IMPORT_PATHS), "export": list(settings.ALLOWED_EXPORT_PATHS)}))'
    result = server.run(f"podman exec pulp-api pulpcore-manager shell -c '{py}'")
    assert result.succeeded
    data = json.loads(result.stdout)
    for path in expected_import_paths:
        assert path in data['import'], f"expected {path} in Pulp ALLOWED_IMPORT_PATHS"
    for path in expected_export_paths:
        assert path in data['export'], f"expected {path} in Pulp ALLOWED_EXPORT_PATHS"


def test_pulp_import_directories(server, pulp_import_export_paths):
    import_paths, _ = pulp_import_export_paths
    for path in import_paths:
        assert server.file(path).is_directory


def test_pulp_export_directories(server, pulp_import_export_paths):
    _, export_paths = pulp_import_export_paths
    for path in export_paths:
        assert server.file(path).is_directory


@pytest.mark.parametrize("container", ["pulp-api", "pulp-content", "pulp-worker-1"])
def test_pulp_import_export_volume_mounts(server, container, pulp_import_export_paths):
    import_paths, export_paths = pulp_import_export_paths
    result = server.run(f"podman inspect {container} --format '{{{{json .Mounts}}}}'")
    assert result.succeeded
    mounts = json.loads(result.stdout)
    destinations = [mount['Destination'] for mount in mounts]

    for path in import_paths + export_paths:
        mounted = path in destinations or any(path.startswith(d + '/') for d in destinations)
        assert mounted, f"expected {path} to be mounted as a volume in {container}"


def test_pulp_rhsm_url_empty_on_server(pulp_smart_proxy_settings, obsah_params):
    if obsah_params.get('flavor') in ('foreman-proxy-content', 'capsule'):
        pytest.skip("content proxy deployments set PULP_SMART_PROXY_RHSM_URL")

    assert pulp_smart_proxy_settings["rhsm_url"] == ""
