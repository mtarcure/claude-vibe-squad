# Model runtime map

Chrono chooses a work type and a model lane for each job. The board starts a
fresh worker in its own Git worktree (not a sandbox). The work type sets the safety and tool
requirements. The lane selects the program that runs the brief.

## Read a route

For a local code change with no money or live system involved, the routing
fields in a task could look like this.

```yaml
specialist: build
source_namespace: shared
to_model: gpt-codex
speed: normal
risk: []
```

The packet field `specialist` takes one of four values.

| Value | Work |
|---|---|
| `light` | Looking up information, writing, planning and reviews |
| `build` | Editing code, compiling or running tests |
| `media` | Making pictures, video or sound and preparing posts that use them |
| `security` | Security audits and examining untrusted code |

All four types use `source_namespace: shared`. Their briefs live in
[`shared/specialists/`](../shared/specialists/). The board uses
`departments/coding` for every job's mailbox.

## Find the executable

Each type has an adapter for each lane. Read `to_model` in the packet to see
which lane Chrono selected. Two identifiers differ between the packet and
the program you run.

| Packet `to_model` | Runtime map lane | CLI |
|---|---|---|
| `gpt-codex` | `codex` | `codex` |
| `claude` | `claude` | `claude` |
| `gemini` | `gemini` | `agy` |
| `grok` | `grok` | `grok` |

## Trace a selection

1. Find the work type in [the runtime map](../shared/specialist-runtime-map.tsv).
   Its paired `*_lane` and `*_profile` columns describe the primary, backup,
   escalation and review choices. Read the safety level, approval requirements
   and required tools on the same row.
2. Look up the selected profile in [the profile registry](../shared/registries/profiles.tsv)
   for the model ID, effort and flags. An explicit `model_name` selects a
   model within the lane. The optional `speed` setting (`quick`, `normal`
   or `thorough`) selects an available effort for that model.
3. Check the task's write scope, risk and review requirements. A required
   independent review goes to a different provider family. Reviewers are told
   to change nothing and are normally given no write area; that limits what is
   merged, not what the process can do. Actions that need the owner's approval
   still require it.

[Routing](../shared/routing.md) describes selection rules.
[The dispatch protocol](../shared/protocol.md) defines the full packet,
approval boundaries and review requirements.

## Check the configuration

Run these checks from the repository root after editing routes or adapters.

```sh
bash bin/validate-specialists.sh
python3 scripts/python/lane_adapter_registry.py --check
```

The checks compare the local definitions and generated files. A successful
dispatch is how to verify that a provider actually exposes a required tool.
