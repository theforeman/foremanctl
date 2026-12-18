# foreman-installer scenario defaults

`foremanctl migrate` drops every answer that still has its scenario default
before translating the answers file to foremanctl parameters.

Defaults are looked up in `<scenario>.yaml` in this directory, where
`<scenario>` is the name of the scenario `last_scenario.yaml` points to
(e.g. `katello.yaml`, `foreman-proxy-content.yaml`). The files use the same
structure as a foreman-installer answers file. If no file exists for a
scenario, all answers are migrated.
