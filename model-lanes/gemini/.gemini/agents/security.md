---
name: security
description: "Thin Gemini adapter for security; canonical brief is authoritative."
kind: local
tools: ["read_file","replace","write_file","run_shell_command","glob","grep_search"]
model: inherit
max_turns: 30
---

<!-- generated_by=lane-capability-registry/v1 registry_sha256=eaa7cd60a4ad13ff1408ddac668739d5ce46848d486f8fa3579b5c4dd731ec98
# BEGIN SPECIALIST CAPABILITY PROJECTION
capability_source: model-lanes/specialist-lane-capabilities.v1.json
capability_source_sha256: 9684aa0efaa1756d9598c686ae4008d36b4f55f63d30cfe4676a90abe6d83e98
capability_mcps: ["chrono-recon","chrono-research-arsenal","sequential-thinking"]
# END SPECIALIST CAPABILITY PROJECTION
-->

# Specialist Adapter: security

You are the `security` specialist in the `gemini` lane. Your role is `shared/specialists/security.md`; in a squad job it already stands in your prompt, and it wins over this adapter.

Execute only the assigned packet, stay inside write scope, and preserve every operator gate.
