SCHEDULED_TRIGGER_UNITS = (
    "iop-core-host-inventory-cleanup.timer",
    "iop-service-vuln-vmaas-sync.timer",
    "iop-vex-download.timer",
    "iop-vex-download.path",
    "iop-vuln-metadata-download.timer",
    "iop-vuln-metadata-download.path",
)


def _is_loaded(server, unit_name):
    result = server.run(f"systemctl show --property=LoadState --value {unit_name}")
    return result.stdout.strip() == "loaded"


def test_iop_scheduled_triggers_resume_with_foreman_target(server, subtests):
    """Scheduled triggers must come back when foreman.target starts again.

    PartOf only covers the stop half of a backup or restore. Unless the unit is
    also linked into foreman.target.wants it stays down afterwards and an admin
    has to enable it by hand. Hosts deployed before these units gained
    WantedBy=foreman.target already report as enabled, so the deploy has to
    create the missing link explicitly.
    """
    loaded = [unit for unit in SCHEDULED_TRIGGER_UNITS if _is_loaded(server, unit)]
    assert loaded, "No IOP scheduled trigger units found"

    for unit_name in loaded:
        with subtests.test(unit_name):
            link = server.file(f"/etc/systemd/system/foreman.target.wants/{unit_name}")
            assert link.exists, f"{unit_name} is not linked into foreman.target"

            part_of = server.service(unit_name).systemd_properties.get("PartOf") or ""
            assert "foreman.target" in part_of


def test_iop_services_follow_foreman_target_stop_lifecycle(server, subtests):
    result = server.run(
        "systemctl list-units 'iop-core-*' 'iop-service-*'"
        " --type=service --no-legend --all --plain"
    )
    assert result.succeeded
    services = [line.split()[0] for line in result.stdout.strip().splitlines()]
    assert services, "No IOP services found"

    for service_name in services:
        service = server.service(service_name)
        if service.systemd_properties.get("TriggeredBy"):
            continue
        with subtests.test(service_name):
            part_of = service.systemd_properties.get("PartOf") or ""
            stop_propagated_from = (
                service.systemd_properties.get("StopPropagatedFrom") or ""
            )
            assert (
                "foreman.target" in part_of
                or "foreman.target" in stop_propagated_from
            )
