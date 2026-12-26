# Board-spawned MCP surface

Status: canonical architecture guide and reproducible canary contract

For Claude and Codex workers, the board narrows the effective MCP surface to the work-type projection selected for that worker (`light`, `build`, `media`, or `security`), rather than the lane's capability declaration or a separately started CLI's full server list. That narrowing does not apply to Gemini (`agy`) or Grok workers: on both lanes, `scripts/python/lane_capability_enforcement.py` authorizes every MCP server configured on the host and disables none.

This distinction was established with an in-process live-manifest probe. This public guide keeps the finding and the exact method to reproduce it, without publishing any host result, namespace total, installed-server inventory, connector list, linked-account call, or dated machine snapshot. Run the probe in your own worker and keep its result in local run evidence.

## Three surfaces, three questions

| Surface | Question it answers | Authority |
|---|---|---|
| Lane declaration | What is the maximum capability set this lane may support? | The lane capability registry |
| Work-type projection | Which capabilities should this work type receive on this lane? | The work-type/lane capability source and generated adapter |
| Live worker manifest | Which tools can this running worker actually invoke? | The running worker's own tool manifest plus bounded liveness probes |

Comparing a number from a work-type projection against a number from a lane declaration is a category error. Neither number proves the live surface. A standalone CLI's configured-server list is a third kind of answer and does not prove what a running board worker received.

Configuration sets the expected result; it does not prove the observed result. Capability is proven only when the worker enumerates its own bound manifest and completes an authorized, bounded call through each reported namespace.

## Canary contract

For a correctly projected worker, the expected runtime namespace prefixes are the prefixes matching that worker's work-type projection. Build the expected set from the projection selected by the dispatcher, not from the lane ceiling or a standalone process's config.

The controller compares two independently obtained values:

1. **Expected:** the work-type projection resolved for the dispatched work type and lane before launch.
2. **Observed:** the MCP namespace prefixes enumerated from the running worker's live tool manifest.

Do not place the expected prefix list in the probe packet. A worker that echoes an expected answer without reading its manifest is not a valid canary.

Classify the result as follows:

- `PASS` only when the observed prefixes equal the expected projection prefixes and every observed namespace passes one bounded, read-only liveness probe.
- `FAIL` when a projected namespace is missing, an unprojected namespace is present, or an observed namespace fails its bounded probe.
- `NOT_MEASURED` when the live manifest is unavailable, the worker identity or projection cannot be bound to the result, or the evidence is malformed.

An empty result is not a pass. The positive control is a known-good fixture or worker whose manifest contains a synthetic namespace and whose bounded probe succeeds. Run the same parser and comparison against that fixture; the control must report `PASS` before an empty or missing real result can support a conclusion.

## Reproduce the measurement

Supply the expected set as local configuration, never as a committed host answer. Set `CANARY_MCP_EXPECTED_JSON` to a sorted, unique, non-empty JSON array, or write that array to `_state/canary-mcp-expected.json` (override the path with `CANARY_MCP_EXPECTED_FILE`). Run `bin/canary.sh --emit-mcp-expectation-example` for a placeholder, then derive the real set from `model-lanes/specialist-lane-capabilities.v1.json`, bounded by `model-lanes/lane-capabilities.tsv`. Missing or invalid configuration reports `NOT_MEASURED`, never a pass.

Run the inventory expression inside the board-spawned worker being measured. Do not read TOML, TSV, JSON, an adapter, or a child process's settings as a substitute for the live manifest.

Where the runtime exposes `ALL_TOOLS`, this expression enumerates its MCP server prefixes without embedding an expected answer:

```javascript
const runtimeMcpPrefixes = [...new Set(
  ALL_TOOLS
    .map(tool => tool.name)
    .filter(name => name.startsWith("mcp__"))
    .map(name => name.split("__")[1])
)].sort();
text(JSON.stringify(runtimeMcpPrefixes));
```

If the runtime uses another manifest API, apply the same operation to that live manifest: select MCP tools, extract the server prefix, deduplicate, and sort. Record the literal expression or command with its literal output in the local measurement artifact. If no live-manifest operation exists, report `NOT_MEASURED`; do not fall back to configuration and call it runtime evidence.

After enumeration, pick one non-mutating liveness operation for each observed namespace. Prefer a health, version, schema, or public metadata call that does not touch a linked account. If a namespace has no account-independent read call, record it as visible but unverified; do not make an authenticated account call just to make the canary pass.

The worker returns one machine-readable `MCP_SURFACE_JSON:` line with the exact four keys accepted by `bin/canary.sh`:

```json
{
  "inventory_command": "<literal command or expression>",
  "server_prefixes": ["<sorted runtime prefix>"],
  "successful_probes": ["<sorted runtime prefix>"],
  "tool_names": ["mcp__<prefix>__<tool>"]
}
```

The controller checks worker binding from the persisted dispatch context rather than from a field inside the JSON record. It rejects extra or missing keys, duplicate or unsorted arrays, mismatched bindings, missing request evidence, and results inferred from the response instead of the persisted dispatch context. Store actual prefix values and probe details in local run evidence rather than this public guide.

## How to interpret drift

- **Expected but absent:** the work-type projection was not delivered, the launch override failed, or the namespace failed to initialize.
- **Observed but not expected:** the runtime or host added capability outside the projection. Treat it as a boundary violation until an explicit projection and policy authorize it.
- **Visible but not callable:** discovery alone did not prove capability. Check authorization and initialization, then rerun a safe bounded probe.
- **Present only in a standalone process:** the result describes that process's configuration, not the board worker.

When investigating drift, trace the path from capability source to generated adapter to launch allowlist to the bound worker manifest. The first three explain what should happen; only the last establishes what did happen.

## Publication boundary

This document is a transferable measurement protocol, not a map of any operator's machine. Public documentation states the architecture, the canary contract, and the reproduction method. Host-specific namespace values, counts, server lists, connector inventories, authenticated call evidence, and dated snapshots belong in local run evidence.
