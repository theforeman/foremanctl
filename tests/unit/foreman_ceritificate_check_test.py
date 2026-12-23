import builtins
import os
import runpy
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
FIXTURE_DIR = os.path.abspath(os.path.join(TEST_DIR, '..', 'fixtures', 'foreman-certificate-check'))
SCRIPT_PATH = os.path.abspath(os.path.join(TEST_DIR, '..', '..', 'src', 'roles', 'certificate_checks', 'files', 'foreman-certificate-check'))

SCRIPT_PATH = os.path.abspath(SCRIPT_PATH)
if not os.path.exists(SCRIPT_PATH):
    pytest.fail(f"Test script not found at: {SCRIPT_PATH}")


@pytest.fixture
def command():
    return SCRIPT_PATH


@pytest.fixture
def certs_directory():
    return os.path.join(FIXTURE_DIR, 'certs')


@pytest.fixture
def ca_bundle(certs_directory):
    return os.path.join(certs_directory, 'ca-bundle.crt')


@pytest.fixture
def password_protected_key():
    return os.path.join(FIXTURE_DIR, 'key_pass.key')


def run_script(command, args=None, input=None):
    cmd = [command]
    if args:
        cmd.extend(args)

    result = subprocess.run(
        cmd,
        text=True,
        capture_output=True,
    )
    return result


def test_missing_parameters(command):
    result = run_script(command)
    assert result.returncode == 1
    assert "usage:" in result.stderr
    assert "-c CERT_FILE" in result.stderr
    assert "-k KEY_FILE" in result.stderr
    assert "-b CA_BUNDLE_FILE" in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize("cert_type", ["rsa", "ecc"])
def test_completes_correctly_with_valid_certs(command, certs_directory, ca_bundle, cert_type):
    if cert_type == "rsa":
        key = os.path.join(certs_directory, 'foreman.example.com.key')
        cert = os.path.join(certs_directory, 'foreman.example.com.crt')
        expected_names = 'foreman.example.com'
    elif cert_type == "ecc":
        key = os.path.join(certs_directory, 'foreman-ecc384.example.com.key')
        cert = os.path.join(certs_directory, 'foreman-ecc384.example.com.crt')
        expected_names = 'foreman-ecc384.example.com'
    else:
        pytest.fail(f"Unknown cert_type: {cert_type}")

    args = ['-b', ca_bundle, '-k', key, '-c', cert, '--expected-names', expected_names]
    result = run_script(command, args)

    assert result.returncode == 0
    assert result.stderr == ""
    assert "[OK] Certificate covers every expected server name" in result.stdout
    assert "Validation succeeded" in result.stdout


def test_with_password_on_key(command, ca_bundle, password_protected_key, certs_directory):
    cert = os.path.join(certs_directory, 'foreman.example.com.crt')
    args = ['-b', ca_bundle, '-k', password_protected_key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 2
    expected_error_part = f"The {password_protected_key} contains a passphrase"
    assert expected_error_part in result.stdout


def test_fails_if_purpose_not_sslserver(command, ca_bundle, certs_directory):
    key = os.path.join(certs_directory, 'invalid.key')
    cert = os.path.join(certs_directory, 'invalid.crt')
    args = ['-b', ca_bundle, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode != 0
    assert 'does not verify' in result.stdout


def test_fails_with_invalid_san(command, ca_bundle, certs_directory):
    key = os.path.join(certs_directory, 'foreman-bad-san.example.com.key')
    cert = os.path.join(certs_directory, 'foreman-bad-san.example.com.crt')
    args = ['-b', ca_bundle, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 11
    expected_error_part = 'which is not present in its DNS names'
    assert expected_error_part in result.stdout


def test_wildcard_certificate(command, certs_directory, ca_bundle):
    key = os.path.join(certs_directory, 'wildcard.key')
    cert = os.path.join(certs_directory, 'wildcard.crt')
    args = ['-b', ca_bundle, '-k', key, '-c', cert, '--expected-names', 'foreman.example.com,proxy.example.com']
    result = run_script(command, args)

    assert result.returncode == 0
    assert result.stderr == ""
    assert "Validation succeeded" in result.stdout
    assert "[OK] CA bundle size is supported" in result.stdout
    assert "[OK] Certificate covers every expected server name" in result.stdout


def test_fails_if_expected_name_is_missing(command, certs_directory, ca_bundle):
    key = os.path.join(certs_directory, 'foreman.example.com.key')
    cert = os.path.join(certs_directory, 'foreman.example.com.crt')
    args = ['-b', ca_bundle, '-k', key, '-c', cert, '--expected-names', 'missing.example.com']
    result = run_script(command, args)

    assert result.returncode == 11
    assert "[FAIL] Certificate covers every expected server name" in result.stdout
    assert "missing: missing.example.com" in result.stdout


def test_fails_on_shortname(command, ca_bundle, certs_directory):
    key = os.path.join(certs_directory, 'shortname.key')
    cert = os.path.join(certs_directory, 'shortname.crt')
    args = ['-b', ca_bundle, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 1
    assert f"{os.path.basename(cert)} is using a shortname for Common Name" in result.stdout
    assert f"{os.path.basename(cert)} is using only shortnames for Subject Alternative Name" in result.stdout


def test_fails_with_bundle_containing_trust_rules(command, certs_directory):
    key = os.path.join(certs_directory, 'foreman.example.com.key')
    cert = os.path.join(certs_directory, 'foreman.example.com.crt')
    ca_bundle_with_trust = os.path.join(certs_directory, 'ca-bundle-with-trust-rules.crt')
    args = ['-b', ca_bundle_with_trust, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 10
    expected_error_part = 'contains 1 certificate(s) with trust rules'
    assert expected_error_part in result.stdout


@pytest.mark.parametrize("ca_bundle_file", ["ca-sha1.crt", "ca-sha1-bundle.crt"])
def test_fails_with_sha1_ca_certificate(command, certs_directory, ca_bundle_file):
    key = os.path.join(certs_directory, 'foreman-sha1.example.com.key')
    cert = os.path.join(certs_directory, 'foreman-sha1.example.com.crt')
    ca_sha1 = os.path.join(certs_directory, ca_bundle_file)
    args = ['-b', ca_sha1, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 4
    expected_error_part = f"{ca_sha1} contains 1 certificate(s) signed with SHA-1"
    assert expected_error_part in result.stdout


def test_fails_when_rsa_certificate_lacks_key_encipherment(command, ca_bundle, certs_directory):
    key = os.path.join(certs_directory, 'foreman-nokeyenc.example.com.key')
    cert = os.path.join(certs_directory, 'foreman-nokeyenc.example.com.crt')
    args = ['-b', ca_bundle, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 4
    assert f"{cert} does not allow the 'Key Encipherment' key usage" in result.stdout


def test_completes_correctly_with_ec_ca_certificates(command, certs_directory):
    key = os.path.join(certs_directory, 'foreman-ecc-ca.example.com.key')
    cert = os.path.join(certs_directory, 'foreman-ecc-ca.example.com.crt')
    ca_ec = os.path.join(certs_directory, 'ca-ecc.crt')
    args = ['-b', ca_ec, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 0, result.stderr
    assert "Validation succeeded" in result.stdout


def test_fails_with_sha1_ec_ca_certificate(command, certs_directory):
    key = os.path.join(certs_directory, 'foreman-ecc-sha1.example.com.key')
    cert = os.path.join(certs_directory, 'foreman-ecc-sha1.example.com.crt')
    ca_ec_sha1 = os.path.join(certs_directory, 'ca-ecc-sha1-bundle.crt')
    args = ['-b', ca_ec_sha1, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 4
    assert f"{ca_ec_sha1} contains 1 certificate(s) signed with SHA-1" in result.stdout


def openssl_supports_ml_dsa():
    result = subprocess.run(['openssl', 'list', '-signature-algorithms'], text=True, capture_output=True)
    return 'ML-DSA-87' in result.stdout


@pytest.mark.skipif(not openssl_supports_ml_dsa(), reason='OpenSSL does not support ML-DSA')
def test_completes_correctly_with_ml_dsa_certificates(command, certs_directory):
    key = os.path.join(certs_directory, 'foreman-mldsa87.example.com.key')
    cert = os.path.join(certs_directory, 'foreman-mldsa87.example.com.crt')
    ca_mldsa = os.path.join(certs_directory, 'ca-mldsa87.crt')
    args = ['-b', ca_mldsa, '-k', key, '-c', cert]
    result = run_script(command, args)

    assert result.returncode == 0, result.stderr
    assert "Validation succeeded" in result.stdout


def _fixture_pair(certs_directory):
    return [os.path.join(certs_directory, 'foreman.example.com.' + ext) for ext in ('crt', 'key')]


def _invoke(command, cert, key, bundle):
    return run_script(command, ['-c', str(cert), '-k', str(key), '-b', str(bundle)])


def _run_openssl(*args):
    subprocess.run(['openssl', *map(str, args)], check=True, capture_output=True)


def _issue_leaf(tmp_path, certs_directory, subject, extensions):
    key, csr, cert, config = (tmp_path / name for name in ('leaf.key', 'leaf.csr', 'leaf.crt', 'extensions'))
    config.write_text(extensions)
    _run_openssl('req', '-new', '-newkey', 'rsa:2048', '-nodes', '-subj', subject, '-keyout', key, '-out', csr)
    _run_openssl('x509', '-req', '-in', csr, '-CA', Path(certs_directory) / 'ca.crt',
                 '-CAkey', Path(certs_directory) / 'ca.key', '-set_serial', '42',
                 '-days', '1', '-sha256', '-extfile', config, '-out', cert)
    return cert, key


def test_pem_marker_in_description(command, certs_directory, ca_bundle, tmp_path):
    cert, key = _fixture_pair(certs_directory)
    bundle = tmp_path / 'bundle.pem'
    bundle.write_bytes(b'Description -----BEGIN CERTIFICATE-----\n' + Path(ca_bundle).read_bytes())
    result = _invoke(command, cert, key, bundle)
    assert result.returncode == 0, result.stdout
    assert '[OK] CA certificates use supported signing algorithms' in result.stdout


@pytest.mark.parametrize('which', ['key', 'bundle'])
def test_unreadable_input_has_controlled_diagnostic(command, certs_directory, ca_bundle, monkeypatch, capsys, which):
    cert, key = _fixture_pair(certs_directory)
    inaccessible = key if which == 'key' else ca_bundle
    actual_open = builtins.open

    def selective_open(path, *args, **kwargs):
        if str(path) == inaccessible:
            raise PermissionError('synthetic read failure')
        return actual_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, 'open', selective_open)
    monkeypatch.setattr(sys, 'argv', [command, '-c', cert, '-k', key, '-b', ca_bundle])
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_path(command, run_name='__main__')
    captured = capsys.readouterr()
    assert exc_info.value.code == (2 if which == 'key' else 4)
    assert inaccessible in captured.out
    assert 'synthetic read failure' in captured.out
    assert 'Validation failed' in captured.out
    assert 'Traceback' not in captured.err
    if which == 'key':
        assert 'Private key matches' not in captured.out
    else:
        assert 'CA bundle verifies' not in captured.out
        assert 'CA bundle size' not in captured.out


def test_missing_san_still_reports_short_common_name(command, certs_directory, ca_bundle, tmp_path):
    cert, key = _issue_leaf(tmp_path, certs_directory, '/CN=localhost',
                            'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n')
    result = _invoke(command, cert, key, ca_bundle)
    assert result.returncode != 0
    assert '[FAIL] Server certificate contains DNS Subject Alternative Names' in result.stdout
    assert '[FAIL] Certificate Common Name is fully qualified' in result.stdout


def test_encrypted_key_takes_precedence(command, certs_directory, password_protected_key):
    cert, _ = _fixture_pair(certs_directory)
    result = _invoke(command, cert, password_protected_key, Path(certs_directory) / 'ca-thirdparty.crt')
    assert result.returncode == 2, result.stdout
    assert 'contains a passphrase' in result.stdout
    assert 'CA bundle verifies' not in result.stdout


def test_key_usage_report_precedes_shortname(command, certs_directory, ca_bundle, tmp_path):
    cert, key = _issue_leaf(tmp_path, certs_directory, '/CN=localhost',
                           'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n')
    result = _invoke(command, cert, key, ca_bundle)
    assert result.returncode != 0
    assert result.stdout.index('[FAIL] Server certificate permits Key Encipherment') < result.stdout.index('[FAIL] Certificate Common Name is fully qualified')


def test_der_with_unrelated_key_and_quoted_conversion(command, certs_directory, ca_bundle, tmp_path):
    cert, _ = _fixture_pair(certs_directory)
    der = tmp_path / 'leaf with space.der'
    _run_openssl('x509', '-in', cert, '-outform', 'DER', '-out', der)
    key = Path(certs_directory) / 'invalid.key'
    result = _invoke(command, der, key, ca_bundle)
    assert result.returncode == 10, result.stdout
    assert '[FAIL] Private key matches the server certificate' in result.stdout
    text = next(line for line in result.stdout.splitlines() if 'convert it with' in line)
    args = shlex.split(text.split('convert it with ', 1)[1])
    assert args == ['openssl', 'x509', '-in', str(der), '-inform', 'DER', '-outform', 'PEM', '-out', str(der) + '.pem']
    subprocess.run(args, cwd=tmp_path.parent, check=True, capture_output=True)
    assert Path(str(der) + '.pem').exists()


def test_symlink_before_parent_path(command, certs_directory, ca_bundle, tmp_path):
    cert, key = map(Path, _fixture_pair(certs_directory))
    target = tmp_path / 'target'
    target.mkdir()
    (target / 'subdir').mkdir()
    for source in (cert, key, Path(ca_bundle)):
        (target / source.name).write_bytes(source.read_bytes())
    outer = tmp_path / 'outer'
    outer.mkdir()
    (outer / 'link').symlink_to(target / 'subdir', target_is_directory=True)
    base = outer / 'link' / '..'
    result = _invoke(command, base / cert.name, base / key.name, base / Path(ca_bundle).name)
    assert result.returncode == 0, result.stdout


def test_ca_flag_not_subject_text(command, certs_directory, ca_bundle, tmp_path):
    cert, key = _issue_leaf(tmp_path, certs_directory, '/CN=example.com/O=ca: true',
                           'basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:example.com\n')
    result = _invoke(command, cert, key, ca_bundle)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize('digest,expected', [('sha1', 4), ('sha256', 0)])
def test_rsa_pss_ca_digest(command, certs_directory, ca_bundle, tmp_path, digest, expected):
    cert, key = _fixture_pair(certs_directory)
    root, root_key = tmp_path / 'pss.crt', tmp_path / 'pss.key'
    _run_openssl('req', '-new', '-x509', '-newkey', 'rsa:2048', '-nodes',
                 '-subj', '/CN=Independent PSS root', '-days', '1', '-' + digest,
                 '-sigopt', 'rsa_padding_mode:pss', '-sigopt', 'rsa_pss_saltlen:digest',
                 '-addext', 'basicConstraints=critical,CA:TRUE',
                 '-keyout', root_key, '-out', root)
    bundle = tmp_path / 'bundle.pem'
    bundle.write_bytes(Path(ca_bundle).read_bytes() + b'\n' + root.read_bytes())
    result = _invoke(command, cert, key, bundle)
    assert result.returncode == expected, result.stdout
    if expected:
        assert 'contains 1 certificate(s) signed with SHA-1' in result.stdout
