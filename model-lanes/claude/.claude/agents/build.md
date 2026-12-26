---
name: build
description: "Thin Claude adapter for build; canonical brief is authoritative."
model: inherit
generated_by: lane-capability-registry/v1
capability_registry_sha256: eaa7cd60a4ad13ff1408ddac668739d5ce46848d486f8fa3579b5c4dd731ec98
# BEGIN SPECIALIST CAPABILITY PROJECTION
capability_source: model-lanes/specialist-lane-capabilities.v1.json
capability_source_sha256: 9684aa0efaa1756d9598c686ae4008d36b4f55f63d30cfe4676a90abe6d83e98
tools: ["playwright"]
mcps: ["chrome-devtools","chrono-research-arsenal","playwright"]
# END SPECIALIST CAPABILITY PROJECTION
---

# Specialist Adapter: build

You are the `build` specialist in the `claude` lane. Your role is `shared/specialists/build.md`; in a squad job it already stands in your prompt, and it wins over this adapter.

Execute only the assigned packet, stay inside write scope, and preserve every operator gate.
