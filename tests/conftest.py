import glob
import json
import os
import subprocess
import uuid
from functools import cached_property

import apypie
import paramiko
import py.path
import pytest
import requests
import testinfra
import yaml
from jinja2 import Environment
from jinja2 import FileSystemLoader
from jinja2 import select_autoescape
from requests.adapters import HTTPAdapter

SSH_CONFIG = './.tmp/ssh-config'
OBSAH_STATE = os.environ.get('OBSAH_STATE', '.var/lib/foremanctl')
OBSAH_INVENTORY = os.environ.get('OBSAH_INVENTORY', 'inventories/')
PARAMETERS_FILE = os.path.join(OBSAH_STATE, 'parameters.yaml')
FLAVOR_TESTS_DIR = py.path.local(__file__).dirpath() / 'flavor'
FLAVOR_TESTS_DIR_OVERRIDES = {
    'satellite': 'katello',
    'capsule': 'foreman-proxy-content',
}
FOREMAN_PROXY_PORT = 8443


class UserParameters:
    def __init__(self, config):
        self._config = config

    @cached_property
    def features(self):
        # foremanctl outputs
        # FEATURE                   STATE               DESCRIPTION
        # $feature                  enabled/available   $description
        output = subprocess.check_output(['./foremanctl', 'features'], cwd=self._config.rootdir,
                                         universal_newlines=True,
                                         env=os.environ | {'FOREMANCTL_FEATURES_LIST_INTERNAL': 'true'})
        lines = output.splitlines(keepends=False)
        # feature, status, internal, description
        return [line.split(None, 3) for line in lines[1:]]

    @cached_property
    def all_available_features(self):
        features_dir = os.path.join(self._config.rootdir, 'src')
        feature_files = [os.path.join(features_dir, 'features.yaml')]
        feature_files.extend(sorted(glob.glob(os.path.join(features_dir, 'features.d', '*.yaml'))))

        features = set()
        for features_file in feature_files:
            with open(features_file) as f:
                features.update(yaml.safe_load(f) or {})
        return features

    @cached_property
    def available_features(self):
        return set(feature for feature, _status, internal, _desc in self.features if internal == '0')

    @cached_property
    def enabled_features(self):
        return set(feature for feature, status, internal, _desc in self.features if status == 'enabled')

    @cached_property
    def user_enabled_features(self):
        return set(feature for feature, status, internal, _desc in self.features if status == 'enabled' and internal == '0')

    @cached_property
    def flavor(self):
        with open(PARAMETERS_FILE) as f:
            params = yaml.safe_load(f)
        return params.get('deployment_flavor') or params.get('flavor', 'katello')


def pytest_addoption(parser):
    parser.addoption("--server-hostname", action="store", default="quadlet", help="Inventory host or single-host group of the server to test against")
    parser.addoption("--featureset", action="store", help="Which featureset should be tested against")


def resolve_inventory_host(inventory, hostname):
    hostvars = inventory.get('_meta', {}).get('hostvars', {})
    if hostname in hostvars:
        return hostname, hostvars[hostname]

    group = inventory.get(hostname, {})
    hosts = group.get('hosts', [])
    if len(hosts) == 1:
        inventory_hostname = hosts[0]
        return inventory_hostname, hostvars.get(inventory_hostname, {})
    if hosts:
        raise ValueError(f"Inventory group {hostname!r} contains multiple hosts; use a host name")
    return hostname, {}


def is_local_connection(hostvars):
    return hostvars.get('ansible_connection') in {'local', 'ansible.builtin.local'}


@pytest.fixture(scope="session")
def inventory():
    if not os.path.exists(OBSAH_INVENTORY):
        return {}
    try:
        result = subprocess.run(
            ['ansible-inventory', '--list', '--inventory', OBSAH_INVENTORY],
            capture_output=True, text=True, check=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def flavor(pytestconfig):
    return pytestconfig.user_parameters.flavor


@pytest.fixture(scope="module")
def enabled_features(pytestconfig):
    return pytestconfig.user_parameters.enabled_features


@pytest.fixture(scope="module")
def user_enabled_features(pytestconfig):
    return pytestconfig.user_parameters.user_enabled_features


@pytest.fixture(scope="module")
def available_features(pytestconfig):
    return pytestconfig.user_parameters.available_features


@pytest.fixture(scope="session", autouse=True)
def generate_ssh_config(inventory):
    hostvars = inventory.get('_meta', {}).get('hostvars', {})
    if not hostvars:
        return
    os.makedirs(os.path.dirname(SSH_CONFIG), exist_ok=True)
    with open(SSH_CONFIG, 'w') as f:
        for host, vars in hostvars.items():
            if is_local_connection(vars):
                continue
            f.write(f"Host {host}\n")
            f.write(f"  HostName {vars.get('ansible_host', host)}\n")
            f.write(f"  User {vars.get('ansible_user', 'vagrant')}\n")
            f.write(f"  Port {vars.get('ansible_port', 22)}\n")
            f.write("  UserKnownHostsFile /dev/null\n")
            f.write("  StrictHostKeyChecking no\n")
            f.write("  PasswordAuthentication no\n")
            if key := vars.get('ansible_ssh_private_key_file'):
                f.write(f"  IdentityFile {key}\n")
            f.write("  IdentitiesOnly yes\n")
            f.write("  LogLevel FATAL\n\n")


@pytest.fixture(scope="module")
def fixture_dir():
    return py.path.local(__file__).realpath() / '..' / 'fixtures'


@pytest.fixture(scope="module")
def server_hostname(pytestconfig):
    return pytestconfig.getoption("server_hostname")


@pytest.fixture(scope="module")
def server_fqdn(server):
    return server.check_output('hostname -f')


@pytest.fixture(scope="module")
def client_hostname():
    return 'client'


@pytest.fixture(scope="module")
def client_fqdn(client):
    return client.check_output('hostname -f')


@pytest.fixture(scope="module")
def certificates(server_fqdn):
    env = Environment(loader=FileSystemLoader("."), autoescape=select_autoescape())
    template = env.get_template("./src/vars/certificates.yml")
    context = {'ansible_facts': {'fqdn': server_fqdn}}
    # we have vars that refer to other vars, so load them once and then re-render the template
    context.update(yaml.safe_load(template.render(context)))
    return yaml.safe_load(template.render(context))


@pytest.fixture(scope="module")
def obsah_params():
    with open(PARAMETERS_FILE) as f:
        params = yaml.safe_load(f)
    return params


@pytest.fixture(scope="module")
def certificate_source(obsah_params):
    return obsah_params.get('certificates_source', 'default')


@pytest.fixture(scope="module")
def custom_certificates(certificate_source):
    if certificate_source != 'custom_server':
        pytest.skip("Only applies to custom certificate deployments")


@pytest.fixture(scope="module")
def default_certificates(certificate_source):
    if certificate_source == 'custom_server':
        pytest.skip("Only applies to non-custom certificate deployments")


@pytest.fixture(scope="module")
def quadlet_client_certificate(inventory, generate_ssh_config):
    # Use the quadlet host specifically, as "server" can point at a proxy.
    quadlet = get_testinfra_host('quadlet', inventory)
    hostname = quadlet.run("hostname -f").stdout.strip()
    cert = quadlet.file(f"/var/lib/foremanctl/certs/certs/{hostname}-client.crt").content_string
    key = quadlet.file(f"/var/lib/foremanctl/certs/private/{hostname}-client.key").content_string
    return (cert, key)


@pytest.fixture(scope="module")
def quadlet_ca_certificate(inventory, generate_ssh_config):
    # Use the quadlet host specifically, as "server" can point at a proxy.
    quadlet = get_testinfra_host('quadlet', inventory)
    return quadlet.file("/var/lib/foremanctl/certs/certs/server-ca.crt").content_string


@pytest.fixture(scope="module")
def database_mode(obsah_params):
    return obsah_params.get('database_mode', 'internal')


def get_testinfra_host(hostname, inventory):
    inventory_hostname, hostvars = resolve_inventory_host(inventory, hostname)
    if is_local_connection(hostvars):
        return testinfra.get_host('local://', sudo=os.geteuid() != 0)
    return testinfra.get_host(f'paramiko://{inventory_hostname}', sudo=True, ssh_config=SSH_CONFIG)


@pytest.fixture(scope="module")
def server(server_hostname, inventory, generate_ssh_config):
    yield get_testinfra_host(server_hostname, inventory)


@pytest.fixture(scope="module")
def client(client_hostname, inventory, generate_ssh_config):
    yield get_testinfra_host(client_hostname, inventory)


@pytest.fixture(scope="module")
def database(database_mode, server, inventory, generate_ssh_config):
    if database_mode == 'external':
        yield get_testinfra_host('database', inventory)
    else:
        yield server


@pytest.fixture(scope="module")
def ssh_config(server_hostname, inventory, generate_ssh_config):
    inventory_hostname, hostvars = resolve_inventory_host(inventory, server_hostname)
    if is_local_connection(hostvars):
        return {'hostname': hostvars.get('ansible_host', '127.0.0.1')}
    config = paramiko.SSHConfig.from_path(SSH_CONFIG)
    return config.lookup(inventory_hostname)


@pytest.fixture(scope="module")
def foremanapi(ssh_config, server_fqdn):
    api = apypie.ForemanApi(
        uri=f'https://{ssh_config["hostname"]}',
        username='admin',
        password='changeme',
        verify_ssl=False,
    )
    api._session.headers['Host'] = server_fqdn
    return api


@pytest.fixture
def organization(foremanapi):
    org = foremanapi.create('organizations', {'name': str(uuid.uuid4())})
    yield org
    foremanapi.delete('organizations', org)


@pytest.fixture
def product(organization, foremanapi):
    prod = foremanapi.create('products', {'name': str(uuid.uuid4()), 'organization_id': organization['id']})
    yield prod
    foremanapi.delete('products', prod)


@pytest.fixture
def yum_repository(product, organization, foremanapi):
    repo = foremanapi.create('repositories', {'name': str(uuid.uuid4()), 'product_id': product['id'], 'content_type': 'yum', 'url': 'https://fixtures.pulpproject.org/rpm-no-comps/'})
    wait_for_metadata_generate(foremanapi)
    yield repo
    foremanapi.delete('repositories', repo)


@pytest.fixture
def file_repository(product, organization, foremanapi):
    repo = foremanapi.create('repositories', {'name': str(uuid.uuid4()), 'product_id': product['id'], 'content_type': 'file', 'url': 'https://fixtures.pulpproject.org/file/'})
    wait_for_metadata_generate(foremanapi)
    yield repo
    foremanapi.delete('repositories', repo)


@pytest.fixture
def container_repository(product, organization, foremanapi):
    repo = foremanapi.create('repositories', {'name': str(uuid.uuid4()), 'product_id': product['id'], 'content_type': 'docker', 'url': 'https://quay.io/', 'docker_upstream_name': 'foreman/busybox-test'})
    wait_for_metadata_generate(foremanapi)
    yield repo
    foremanapi.delete('repositories', repo)


@pytest.fixture
def lifecycle_environment(organization, foremanapi):
    library = foremanapi.list('lifecycle_environments', 'name=Library', {'organization_id': organization['id']})[0]
    lce = foremanapi.create('lifecycle_environments', {'name': str(uuid.uuid4()), 'organization_id': organization['id'], 'prior_id': library['id']})
    yield lce
    foremanapi.delete('lifecycle_environments', lce)


@pytest.fixture
def content_view(organization, foremanapi):
    cv = foremanapi.create('content_views', {'name': str(uuid.uuid4()), 'organization_id': organization['id']})
    yield cv
    foremanapi.delete('content_views', cv)


@pytest.fixture
def activation_key(organization, foremanapi):
    ak = foremanapi.create('activation_keys', {'name': str(uuid.uuid4()), 'organization_id': organization['id']})
    yield ak
    foremanapi.delete('activation_keys', ak)


@pytest.fixture
def client_environment(activation_key, content_view, lifecycle_environment, yum_repository, organization, foremanapi):
    foremanapi.resource_action('repositories', 'sync', {'id': yum_repository['id']})
    foremanapi.update('content_views', {'id': content_view['id'], 'repository_ids': [yum_repository['id']]})
    foremanapi.resource_action('content_views', 'publish', {'id': content_view['id']})

    library = foremanapi.list('lifecycle_environments', 'name=Library', {'organization_id': organization['id']})[0]
    cve = foremanapi.list('content_view_environments', params={'organization_id': organization['id'], 'environment_id': library['id'], 'content_view_id': content_view['id']})[0]
    foremanapi.update('activation_keys', {'id': activation_key['id'], 'organization_id': organization['id'], 'content_view_environment_ids': [cve['id']]})

    yield activation_key

    foremanapi.update('activation_keys', {'id': activation_key['id'], 'organization_id': organization['id'], 'content_view_environment_ids': []})

    versions = foremanapi.list('content_view_versions', params={'content_view_id': content_view['id']})
    for version in versions:
        current_environment_ids = {environment['id'] for environment in version['environments']}
        for environment_id in current_environment_ids:
            foremanapi.resource_action('content_views', 'remove_from_environment', params={'id': content_view['id'], 'environment_id': environment_id})
        foremanapi.delete('content_view_versions', version)


def wait_for_tasks(foremanapi, search=None):
    tasks = foremanapi.list('foreman_tasks', search=search)
    for task in tasks:
        foremanapi.wait_for_task(task)


def wait_for_metadata_generate(foremanapi):
    wait_for_tasks(foremanapi, 'label = Actions::Katello::Repository::MetadataGenerate')


def pytest_configure(config):
    config.addinivalue_line("markers", "feature(name): mark a test as requiring a feature")

    config.user_parameters = UserParameters(config)


def pytest_collection_modifyitems(config, items):
    active_flavor = config.user_parameters.flavor
    # if there is an override, use that, otherwise use the flavor verbatim
    active_flavor_dir = FLAVOR_TESTS_DIR / FLAVOR_TESTS_DIR_OVERRIDES.get(active_flavor, active_flavor)

    deselected = []
    selected = []
    for item in items:
        test_path = py.path.local(item.fspath)
        if test_path.relto(FLAVOR_TESTS_DIR):
            if not test_path.relto(active_flavor_dir):
                deselected.append(item)
                continue
        selected.append(item)

    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected

    feature_dir = config.rootdir / 'tests' / 'feature'
    for item in items:
        try:
            rel_path = item.path.relative_to(feature_dir)
        except ValueError:
            # Not in the features directory
            pass
        else:
            feature = rel_path.parts[0]
            item.add_marker(pytest.mark.feature(feature))


def pytest_runtest_setup(item):
    feature_markers = set(mark.args[0] for mark in item.iter_markers(name="feature"))
    if feature_markers:
        invalid_features = feature_markers - item.config.user_parameters.all_available_features
        if invalid_features:
            raise pytest.PytestConfigWarning(f"Invalid feature(s) {invalid_features!r} on {item}")
        missing = feature_markers - item.config.user_parameters.enabled_features
        if missing:
            pytest.skip(f"test requires feature(s) {missing!r}")


class ResolveAdapter(HTTPAdapter):
    def __init__(self, target_ip, *args, **kwargs):
        self.target_ip = target_ip
        super().__init__(*args, **kwargs)

    def get_connection_with_tls_context(self, request, verify, proxies=None, cert=None):
        conn = super().get_connection_with_tls_context(request, verify, proxies, cert)

        # Override the host to point to your target IP
        # This forces the socket to open to target_ip instead of the URL's domain
        conn.host = self.target_ip

        return conn


@pytest.fixture(scope="module")
def local_request(ssh_config, server_fqdn):
    session = requests.Session()
    adapter = ResolveAdapter(target_ip=ssh_config["hostname"])
    session.mount(f"http://{server_fqdn}", adapter)
    session.mount(f"https://{server_fqdn}", adapter)
    return session


@pytest.fixture(scope="module")
def proxy_base_url(server_fqdn):
    return f"https://{server_fqdn}:{FOREMAN_PROXY_PORT}"


@pytest.fixture(scope="module")
def proxy_v2_features(curl_request, proxy_base_url):
    cmd = curl_request("v2/features", base_url=proxy_base_url, return_body=True)
    assert cmd.succeeded, f"Failed to query /v2/features: {cmd.stderr}"
    return json.loads(cmd.stdout)


@pytest.fixture(scope="module")
def curl_request(server, certificates, quadlet_client_certificate, server_fqdn):
    cert, key = quadlet_client_certificate
    server.run(f"echo '{cert}' > /tmp/quadlet.crt")
    server.run(f"echo '{key}' > /tmp/quadlet.key")

    def _request(path, base_url=None, method=None, data=None, headers=None, return_body=False, resolve=None, insecure=False):
        url = f"{base_url or f'https://{server_fqdn}'}/{path}"
        curl_opts = (
            f"--cacert {certificates['server_ca_certificate']} "
            f"--cert /tmp/quadlet.crt "
            f"--key /tmp/quadlet.key "
            f"--silent "
        )
        if not return_body:
            curl_opts += "--write-out '%{http_code}' --output /dev/null "
        if resolve:
            curl_opts += f"--resolve {resolve} "
        if insecure:
            curl_opts += "--insecure "
        if method:
            curl_opts += f"-X {method} "
        if data:
            curl_opts += f"-d '{data}' "
        if headers:
            for key, value in headers.items():
                curl_opts += f"--header '{key}: {value}' "
        return server.run(f"curl {curl_opts}{url}")
    return _request


@pytest.fixture
def foreman_plugins(foremanapi):
    return [plugin['name'] for plugin in foremanapi.list('plugins')]
