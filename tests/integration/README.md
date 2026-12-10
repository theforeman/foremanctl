# PostgreSQL bpchar repair integration tests

These tests run on the controller through the existing `forge test` command.
They use the normal `server` testinfra fixture to manage an isolated PostgreSQL
container on the disposable VM. Controller-side Ansible invokes the unmodified
production `postgresql_bpchar_reindex` role against the same inventory. No source,
collections, Ansible installation, or pytest environment is copied to the VM.

Run only against a disposable development deployment: tests stop `foreman.target`
and exercise failures that intentionally leave it stopped. Fixture cleanup
restores the target, while assertions check successful product recovery before
cleanup. SQL and data directories belong to the isolated test server, never the
application database. The VM needs Podman, PostgreSQL clients, and the normal
PostgreSQL role's Python dependencies, already provided by deployment.

```sh
FOREMANCTL_REINDEX_INTEGRATION=1 ./forge test \
  --pytest-args='tests/integration/postgresql_reindex_test.py -vv'
```

CI runs that command in the existing CentOS Stream 10 internal-database VM job.
The suite uses published official `postgres:16.15-bookworm` and
`postgres:16.16-bookworm` images pinned by digest in the test module. Both use
UID 999 and the same data layout, enabling an actual old-to-fixed transition
without compiling PostgreSQL. PostgreSQL remains the production SCLorg image in
deployments; the fixture images exercise PostgreSQL's retained index metadata
and the production repair tasks independently of image packaging.

Coverage includes zero candidates without an outage, older-release gating,
database-only maintenance, constrained CHAR(n)/expression/multicolumn/partition
indexes across 16.15 to 16.16, INCLUDE/integer/hash/invalid-index exclusions,
partial cross-database failure, startup failure, retry, successful application
recovery, completed reruns, cluster replacement with an existing marker, and real
external connectivity checks with index checks deferred.
The shared installer marker is tested with and without a trailing newline, before
and after moving the cluster into `userdata`, along with an explicit marker override.

JUnit output and controller-side Ansible logs are uploaded as
`postgresql-reindex-*` artifacts. CI rejects empty or skipped integration runs.
The ordinary deployment, proxy, development, and upgrade VM jobs exercise the
callers; this focused suite exercises the repair and service-recovery boundary.
