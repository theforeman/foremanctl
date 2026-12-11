# Pulp

## Content checksums

The checksum options configure Pulp's `ALLOWED_CONTENT_CHECKSUMS` setting and are available on both `foremanctl deploy` and `foremanctl deploy-proxy`.

The user-configurable algorithms default to `sha1`, `sha224`, `sha384`, and `sha512`. Pulp's mandatory `sha256` is always added by the role and is not accepted by the add or remove options. The other supported algorithm, `md5`, is disabled by default and should only be enabled when required for legacy content.

The user-configurable list is saved in `pulp-allowed-content-checksums.yaml` in foremanctl's state directory, alongside `parameters.yaml`, after Pulp configuration succeeds. SHA256 is not stored in this list; it is merged in when rendering the Pulp configuration. An empty user-configurable list therefore enables only SHA256. Later deployments without checksum options reuse the saved list. The add, remove, and reset requests themselves are not persisted or replayed.

> [!WARNING]
> Changing the checksum policy on an installation that already contains content can require artifact rehashing and preparation of on-demand repositories. Review [Pulp's checksum configuration guidance](https://pulpproject.org/pulpcore/docs/admin/reference/settings/#allowed_content_checksums) before changing the policy. Foremanctl does not run `pulpcore-manager handle-artifact-checksums` or synchronize repositories automatically. Pulp can fail to start if existing artifact checksums do not satisfy the new policy.

For example:

```bash
# Enable MD5 for legacy content on a server.
foremanctl deploy --pulp-content-checksum-add md5

# Disable SHA1 on a content proxy.
foremanctl deploy-proxy --pulp-content-checksum-remove sha1

# Restore the server's default checksum algorithms, disabling MD5 again.
foremanctl deploy --pulp-content-checksum-reset
```

Repeat the add and remove options to change multiple algorithms in one deployment. Adding an already allowed optional algorithm or removing an already disallowed algorithm has no effect. When reset is combined with additions or removals, reset is applied first, then additions, then removals, regardless of flag order. If the same algorithm is both added and removed, removal wins. Reset also ignores malformed saved checksum YAML, allowing the defaults to be restored.
