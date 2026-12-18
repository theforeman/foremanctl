def assert_secret_content(server, secret_name, secret_value):
    secret = server.run(f'podman secret inspect --format {"{{.SecretData}}"} --showsecret {secret_name}')
    assert secret.succeeded
    assert secret.stdout.strip() == secret_value


def test_candlepin_service(server):
    candlepin = server.service("candlepin")
    assert candlepin.is_running


def test_candlepin_runs_as_tomcat(server):
    assert server.run("podman exec candlepin id -un").stdout.strip() == 'tomcat'
    assert server.run("podman exec candlepin id -u").stdout.strip() != '0'

    groups = server.run("podman exec candlepin id -Gn").stdout.split()
    assert 'tomcat' in groups
    assert 'root' not in groups

    assert server.run("podman exec candlepin test -r /etc/candlepin/certs/tomcat.key").succeeded
    assert server.run("podman exec candlepin test -r /etc/tomcat/tomcat.conf").succeeded

    secret_ownership = server.run(
        "podman exec candlepin stat -c '%U:%G %a' /etc/candlepin/certs/tomcat.key"
    ).stdout.strip()
    assert secret_ownership == 'root:tomcat 440'


def test_candlepin_port(server):
    ports = server.run("podman port candlepin")
    assert '127.0.0.1:23443' not in ports.stdout
    assert '0.0.0.0:23443' not in ports.stdout


def test_candlepin_certificate_san(server, certificates):
    san = server.run(
        f"openssl x509 -in {certificates['candlepin_tomcat_certificate']} -noout -ext subjectAltName"
    )
    assert san.succeeded
    assert 'DNS:candlepin' in san.stdout


def test_candlepin_status(server):
    status = server.run(
        "podman exec foreman curl --cacert /etc/foreman/katello-default-ca.crt "
        "--silent --output /dev/null --write-out '%{http_code}' "
        "https://candlepin:23443/candlepin/status"
    )
    assert status.succeeded
    assert status.stdout == '200'


def test_candlepin_logs_in_journal(server):
    server.run(
        "podman exec foreman curl --cacert /etc/foreman/katello-default-ca.crt "
        "--silent --output /dev/null https://candlepin:23443/candlepin/status"
    )

    journal = server.run("journalctl -u candlepin --since '2 min ago' --no-pager").stdout
    assert 'candlepin/status' in journal
    assert 'LoggingFilter' in journal


def test_candlepin_tomcat_logs_in_journal(server):
    server.run(
        "podman exec foreman curl --cacert /etc/foreman/katello-default-ca.crt "
        "--silent --output /dev/null https://candlepin:23443/candlepin/status"
    )

    journal = server.run("journalctl -u candlepin --no-pager").stdout
    assert '"GET /candlepin/status HTTP/1.1"' in journal
    assert 'org.apache.catalina' in journal


def test_tls(server, certificates, obsah_params):
    result = server.run('podman inspect -f \'{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}\' candlepin')

    assert result.succeeded, result.stderr
    candlepin_ip = result.stdout.strip()
    algorithm = (obsah_params.get('certificates_algorithms') or ['RSA'])[0]

    if algorithm == 'ML-DSA-87':
        # Nmap 7.92 cannot negotiate ML-DSA authentication.
        # These probes check the handshake and protocols, without cipher grading.
        command = (
            "timeout 15 openssl s_client -connect %s:23443 "
            "-servername candlepin -verify_hostname candlepin "
            "-CAfile %s -verify_return_error -brief "
        )
        ca_certificate = certificates['ca_certificate']
        result = server.run(
            command + "-tls1_3 </dev/null",
            candlepin_ip, ca_certificate,
        )
        output = result.stdout + result.stderr
        assert result.succeeded, output
        assert "Protocol version: TLSv1.3" in output, output
        assert "Signature type: mldsa87" in output, output
        assert "Verification: OK" in output, output

        # Permit older protocols in the client so that rejection must
        # come from the server, rather than the client's security policy.
        for protocol in ('tls1', 'tls1_1', 'tls1_2'):
            result = server.run(
                command
                + f"-{protocol} -cipher 'ALL:@SECLEVEL=0' </dev/null",
                candlepin_ip, ca_certificate,
            )
            output = result.stdout + result.stderr
            assert result.failed, output
            assert "alert protocol version" in output, output
        return

    result = server.run(f'nmap -sT --script +ssl-enum-ciphers -p 23443 {candlepin_ip}')
    result = result.stdout
    assert "TLSv1.3" in result
    assert "TLSv1.2" in result

    # Test that older TLS versions are disabled
    assert "TLSv1.1" not in result
    assert "TLSv1.0" not in result

    # Test that the least cipher strength is "strong" or "A"
    assert "least strength: A" in result
