# Verification steps for local capability cards

The optional inspector in `bin/validate-capabilities.sh` reads the schema in
[`_format.md`](_format.md). Cards describe evidence. The job file and
[`shared/protocol.md`](../protocol.md) govern dispatch, approval and review.

| Step | Purpose |
|---|---|
| **S0** | Chrono checks the scope, work type, approval requirements and verification contract. |
| **S1** | Establish requirements and relevant context. Preserve the blind-work rules. |
| **S2** | Plan the work and obtain any required independent plan review. |
| **S3** | Produce the requested change or artifact. |
| **S4** | Check the result against the contract and bind the evidence to the artifact. |
| **S5** | Obtain required independent review. Hold unresolved gates and irreversible actions. |
| **S6** | Hand back the local result. External delivery needs separate approval. |
| **S7** | Record the result and any limits on verification. |

The step table includes S0 and S7. List each applicable step once in order.
Use the work type `light`, `build`, `media` or `security` for delegated work.
A card never selects a model. The lane and approval rules still apply at admission.

A rejected plan goes back to S2. An artifact correction goes back to S3.
A changed plan or artifact invalidates evidence bound to the previous version.
Verify the new version before accepting its reviews or delivery record.

## Controls

- Follow the review triggers and author-family exclusions in the protocol.
- Check factual claims, rights, accessibility, privacy and impact where applicable.
- Keep tool state, lane and cost evidence with each step. A configured machine
  can support more than a fresh checkout. State any missing setup explicitly.
- Require a budget or rate limit for metered tools. A charge still needs the
  owner's approval. Report missing capability when the limit is reached.
- The supervisor rejects held action declarations at worker admission.
  The presence of a tool in an adapter does not authorize its use.
