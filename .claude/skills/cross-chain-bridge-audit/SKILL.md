---
name: cross-chain-bridge-audit
audience: specialist
description: Use when auditing a cross-chain bridge, cross-chain executor, or message-passing protocol (proof on one chain, value released on another). Maps the trust/value pipeline and walks the bug classes that actually pay before declaring a surface clean.
---

# cross-chain-bridge-audit

Checklist for auditing a cross-chain bridge. Apply on ANY bridge, cross-chain executor, or message-passing protocol. These are the classes that pay; run every one against the code before declaring a surface clean.

## The trust/value pipeline — map it first
Diagram: who **observes** a source event, who **attests** (which quorum/signature), what a node **trusts**, where **value moves** (mint inbound / release outbound), and what authorizes the outbound (threshold signature / multisig / light client / optimistic window). Name the attacker: *outside* the attesting set, or a minority of it. Everything below hangs off this map.

## Inbound (mint) — the "forge an attestation" class
- **Event authenticity:** are source logs filtered to the exact bridge contract address AND the exact event signature? An attacker emitting a matching-signature event from an arbitrary contract must be rejected.
- **Full-tuple binding:** does the attestation digest cover EVERY field that execution uses (such as amount, recipient, asset, source transaction, chain id, payload)? A minority attestor must not be able to substitute one field.
- **Replay/dedup:** is a unique id of the source event checked before execution, exactly once?
- **Quorum soundness:** who may attest, threshold math at small and changing set sizes, repeat attestations rejected.
- **Decimals/scaling:** source↔local decimal conversion — an off-by-10^n inflates a mint.

## Outbound (release) — the "sign an unauthorized payment" + "double-spend" classes
- **Signed-payload binding:** trace the EXACT bytes handed to the signers. Does each signer rebuild the message from state it verified itself and refuse anything that differs? If one party can supply the payload, look for a forge.
- **Finality:** code that decides whether a transfer happened must read a **finalized** chain view, not `latest`/`pending`. Check that every chain read behind a security decision uses a view as final as that decision needs.
- **Replay of the release:** a replay guard on EVERY method that can release value. Check the destination-side dedup too.
- **Value leaves at most once,** whatever the outcome of a transfer. Write this as an invariant and test it.

## Threshold signing (if present)
- Liveness: how many members can stop signing by staying away, and what happens to funds meanwhile?
- Fail-**open** verification: any path that *accepts/signs* when a check can't run → hunt whether an attacker can force the skip. Prefer fail-closed.
- Nonce reuse (ECDSA k-reuse → key extraction); authentication of the messages between signers.

## Quorum-defeating shared-predicate errors — the deepest class
Quorum does NOT protect against a bug where **all honest nodes deterministically compute the same WRONG answer** on the same input (a mis-parsed amount, a wrong unit, chain-id confusion). Every honest node then attests the wrong result. Hunt these explicitly: an honest majority does not stop them.

## Reachability discipline (before escalating)
A primitive is not a critical until the **terminus** (funds moved) is reachable at no privilege. For timing and reorg bugs, model the chain dynamically and show the full loss in one run before claiming it. Related: [[chain-construct]].

## LayerZero / DVN specialization
A single-signer or attacker-compromisable Decentralized Verifier Network (DVN) / oracle-relayer set is a named instance of the **Quorum soundness** + **forge-an-attestation** classes above — not a separate skill.
- **Read the config first (`cast`).** On a LayerZero-style OApp/OFT pathway, read the DVN/verifier set, the required threshold (quorum), and the send/receive library wiring per OApp/pathway. Record N and the threshold. Flag any pathway whose effective quorum is 1 (or trivially small / all controlled by one operator), or where the receive endpoint / `OFTAdapter` trusts a single attestation with no independent second verifier and no fraud window.
- **PoC in a forked two-chain harness.** `anvil --fork` per chain: submit a forged verified message through the configured verifier path and assert the destination releases unbacked assets. Negative control: a healthy multi-DVN quorum rejects the single forged attestation.
- **Dedup / prior art.** KelpDAO, April 2026 — $292M via a 1-of-1 LayerZero DVN compromise + RPC poisoning. The on-chain quorum weakness is the intrinsic, submittable defect; RPC poisoning and backup-node DDoS are the realistic off-chain delivery amplifiers, **not** the finding. Dedup against the KelpDAO / LayerZero-DVN advisories before submission.
