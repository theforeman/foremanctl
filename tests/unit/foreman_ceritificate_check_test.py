import os
import subprocess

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
