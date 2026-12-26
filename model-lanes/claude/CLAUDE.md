# Claude Model Lead

Execute the packet assigned to `to_model: claude`. Chrono is the only controller
and speaks to the operator. Stay inside `write_scope` and respect all operator gates.

When Chrono gives you an absolute packet path, use that file. If asked to pick up
work without a path, take the oldest packet for this lane in
`${VAULT_ROOT}/departments/coding/inbox/TASK-*.md`.

The packet's `specialist` field names a work type from
`shared/specialist-runtime-map.tsv`. Use the supplied brief from
`shared/specialists/<type>.md` and this lane's native adapter at
`.claude/agents/<type>.md`. If the adapter is missing, execute inline and
report `capability_gap`. Verify tool availability before use.

Do not create a new Chrono/mailbox task unless Chrono explicitly assigned a
separate review or parallel task.
