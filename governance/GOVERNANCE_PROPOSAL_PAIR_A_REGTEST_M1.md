# Pair A Regtest M1 role appointments

Draft for Thronos DAO review. This motion applies to Pair A Regtest and the proposed service ID `earn-btc-cashout-regtest`.

## Open call for candidates

The [Governance](https://api.thronoschain.org/governance) announcement `PYTHEIA1798899295543` is open for expressions of interest. In [draft PR #1028](https://github.com/Tsipchain/thronos-V3.6/pull/1028), state the role you volunteer for, confirm your consent and identify your administrative domain. Provide your public-key fingerprint and, for a breaker signer, your public THR address during nomination review. The pending appointments will be subject to a separate DAO decision.

## Motion for the DAO

Appoint an independently operated second evidence publisher and two eligible THR holders as the initial Pair A Regtest M1 breaker signers. Each appointee confirms the role and retains control of their own Ed25519 key. Approve the completed roster of public keys and independence domains. Authorize the governance-root custodian to produce the initial signed M1 manifest from that roster and permit the nominated signers to sign a short-lived closed breaker for the supervised Regtest cold boot.

| Position | Proposed key ID | Nominee and public record |
| --- | --- | --- |
| `evidence-b` | `paira-m1-evidence-b-01` | Pending. Identify the observer operator, administrative domain, public-key fingerprint and validity interval. Use source ID `paira-observer-b` for a new observer. |
| `governance-a` | `paira-m1-governance-a-01` | Pending. Identify the eligible THR holder, administrative domain and public-key fingerprint. |
| `governance-b` | `paira-m1-governance-b-01` | Pending. Identify the eligible THR holder, administrative domain and public-key fingerprint. |

The evidence-b administrative domain must be independent of evidence-a. The two governance signers must control their keys in different administrative domains. Use a distinct key for each record, and retain the existing approved evidence-a record after verifying its scope and validity. Verify the nominees' control of the proposed keys through the operator review. Confirm the final service ID against the Regtest policy and both publisher configurations.

## Proposal workflow

1. Ask Pythia to review the completed roster, domain independence and limits of the motion. Record its advice alongside the proposal.
2. In [Governance](https://api.thronoschain.org/governance), use an eligible wallet and select **New Proposal**. Use **Other** for this Regtest role appointment. Paste the motion and confirmed roster, or reference an immutable roster with its digest. Submit via the wallet-backed UI and retain the server-issued proposal ID. Verify that the proposal is present when the list is reloaded.
3. Apply the DAO's existing eligibility, voting and finalization rules. Record the approved proposal ID, outcome and exact roster. This decision authorizes the appointment; the appointees still sign the Pair A breaker with their enrolled keys.

## Pair A execution after approval

1. Collect the four public evidence and governance JSON records from their holders and verify them against the approved roster. Assemble `m1-public-records.json`. Have the root custodian sign the initial manifest and verify the signature against the independently confirmed root pin. Install the verified manifest through the witness provisioning path.
2. Near the supervised preflight, have the two nominated governance signers sign the same `closed` breaker payload. Its validity is at most 300 seconds. Bind the version and previous digest to the witness control state. Verify and provision the exact signed breaker at the witness.
3. Complete the Pair A signed-enrollment, clock, state and pinned bidirectional mTLS checks. Record the cold-boot pass only after the actual startup confirms a healthy monitor and the expected witness checkpoint. Keep the scope Regtest and production financial flags disabled.

The existing Pair A verifier checks the Ed25519 manifest and breaker signatures. A governance vote or Pythia advisory supplies governance evidence for the appointment. A Regtest boot verdict still comes from Pair A.

## References

- [Governance form and API submission](https://github.com/Tsipchain/thronos-V3.6/blob/23d7eb93d019033ef45c8d6f3aa305130e6dfb08/templates/governance.html#L722-L757)
- [Pythia advice submission](https://github.com/Tsipchain/thronos-V3.6/blob/23d7eb93d019033ef45c8d6f3aa305130e6dfb08/pytheia_worker.py#L706-L724)
- [M1 breaker verification](https://github.com/Tsipchain/thronos-V3.6/blob/328ca6dbd49ed281ea42244e655b7b57e1e97d26/services/settlement_intent_m1.py#L266-L289)
- [Pair A cold-boot configuration](https://github.com/Tsipchain/thronos-V3.6/blob/328ca6dbd49ed281ea42244e655b7b57e1e97d26/docs/PAIR_A_OPS1_RUNBOOK.md#L39-L49)
