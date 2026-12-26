# Work type and lane capabilities

The routing map in `shared/specialist-runtime-map.tsv` selects a work type and
ranks the lanes. The `specialist` field in that map and in
`specialist-lane-capabilities/v1` names one of `light`, `build`, `media` or
`security`. Each type has a brief in `shared/specialists/` and a native
adapter on each of the four lanes.

## Sources

| File under `model-lanes/` | Responsibility |
|---|---|
| `specialist-lane-capabilities.v1.json` | Assigns capabilities to each work type and lane. |
| `lane-capabilities.tsv` | Declares the lane's tools, MCP inventory, CLI and authentication policy. |
| `adapter-capability-policy.json` | Defines the approval paragraph required in every brief and records the private comparison baseline. |
| `generated-specialist-capabilities.json` | Lists the derived assignments, unavailable capabilities, primary plans and digests. |

The runtime map's `required_tools` and `preferred_tools` are generated from
the primary lane's server assignments. Operations contribute their provider,
`lead:` aliases collapse to the server name and required wins over preferred.
Standalone executables stay in the source and adapters.

## Assignments

Each source entry has a unique `specialist` and `lane` pair. The primary lane
requires `full` coverage. A `partial` assignment records its limitations.
Every `skills`, `tools` or `mcps` item declares an `id`, a `requirement`
(`required` or `preferred`), an `availability` and supporting `evidence`.

The complete availability vocabulary lives in
`scripts/python/specialist_capability_source.py`. Only `available` and, for
skills, `installed-skill-root` flow to executable arrays. An operation with
`provided_by` must appear in its provider's `provides` list and have a usable
provider on that same lane. An `mcp-operation` travels through the server.
The catalogue can include operations that no work type requests.

The native adapter carries the source path and digest even when its arrays
are empty. The Gemini adapter keeps its native tool allowlist in frontmatter
and puts the work type's `capability_*` fields in the adjacent generated
comment. Grok uses a YAML adapter and companion Markdown prompt. The Codex
TOML leaves reasoning effort to the chosen profile at launch.

A declaration alone cannot prove a tool works or authorize its use.
The worker must respect the packet's write scope and approval requirements
and verify its actual tool list. The `gemini` lane uses the `agy` CLI.
Subscription workers drop provider keys. The rules for a direct or
brokered `chrono-vault` service live in `plugins/chrono-vault/vaultroot.py`.

## Regenerate and verify

After editing assignments, regenerate from the root of the checkout.

```bash
python3 -B scripts/python/gen_runtime_tool_summary.py --write
python3 -B scripts/python/lane_adapter_registry.py
```

Run the checks without changing generated files.

```bash
python3 -B scripts/python/gen_runtime_tool_summary.py --check
python3 -B scripts/python/lane_adapter_registry.py --check
python3 -B model-lanes/generate-specialist-adapters.py light build media security
bash bin/validate-specialists.sh
```

The registry checks every generated adapter and prompt byte for byte. The
per-type command also checks the Grok profile and registration. The shell
wrapper validates the routes, brief boundaries, assignments, provider
requirements and derived index. Private checkouts also compare against the
history pinned by `baseline_ref` and check local availability. The
host-independent CI subset skips checks that depend on the local installation.

## Public projection

The exporter calls `model-lanes/project_public_capabilities.py` on a
disposable candidate. It changes withheld assignments to
`needs-operator-install`, removes their provider links, filters the lane
inventories and regenerates adapters, prompts, the index and runtime
summaries. It keeps the operation catalogue so
`model-lanes/check_public_plugin_capabilities.py` can detect a promise of a
withheld provider even when only its operation is named.

The public checkout omits the private skill and tool registry and its
migration history. Validation reports those omissions and continues with
the checks supported by the published files.
