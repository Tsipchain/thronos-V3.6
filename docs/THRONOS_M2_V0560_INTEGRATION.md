# M2 v0.5.6.0 integration review

## Base and integrity

The base is #1007 at `d512b3210f4fd2de098b8512f0ce03b3f1e3349b`.
GitHub comparison confirmed the heads of #998, #1001, #1002, #1003 and
#1004 are ancestors of this base. #1007 is the base itself. The source ZIP
SHA256 is `76f592eaf0e229a3c8b080d17f86bebf615f4c936a0040bb557cf2d968ac8987`.
The supplied verifier checked all 35 source hashes and passed 14 tests.

The exact base comparison found 10 identical, 9 modified and 16 absent
paths. The per-path hashes and classifications are in
[m2-v0560-source-audit.json](m2-v0560-source-audit.json). The four-path patch
targets the intermediate B3.6-A baseline; its preimages do not match this
base. Integration used the complete candidate and reviewed the nine
overlapping paths instead of applying that patch. Other base files remain
unchanged. The #1007 reserve binding implementation and test are identical.

## Review boundaries

- M1 remains proposal only. The coordinator and observer retain their
  separate namespaces; M2 uses the existing signed evidence, registry,
  breaker, grant and witness checks.
- M2 is Regtest only. Signing and broadcast require explicit local
  permissions, exact handoff, current independent checks and existing journal
  and witness fencing. Production financial flags must remain off.
- Witness control writes require signed manifests. Tests now assert rejection
  of unsigned remote writes. The RPC test mocks the bounded, non-proxy opener
  used by the adapter.
- The private link mapping is pinned by its canonical SHA256 rather than
  publishing host addresses. Its role mapping remains exact. Formatting was
  normalized in two files; integrated hashes are recorded separately.
- SQLite initialization adds tables and triggers when the relevant objects
  are constructed. No live database migration was run. Before any separately
  approved rollout, rehearse schema compatibility, backups and recovery with
  disposable copies. Do not downgrade against a database with new records
  without a reviewed recovery procedure.

## Validation and release gates

Local Linux: supplied 14-test verifier passed. The assembled integration
subset passed 483 pytest tests and 27 subtests across M2, M1-S1, Earn, P1 and
settlement. The run emitted 60 multiprocessing resource-tracker warnings;
the concurrency assertions passed. The hosted workflow additionally verifies
clean checkout and pinned ancestry on Windows and Ubuntu.

The supplied handoff reports disposable Pair A Regtest acceptance, including
crash recovery and reorg/reconfirmation. Its archived evidence was not
uploaded or independently replayed here. This integration differs from the
accepted source in the documented adaptations; repeat disposable operator
acceptance on the final commit before any operational use. The handoff lacks
independently retained root and full chain evidence, so it is not proof of
current authorization or production readiness.

No live host, wallet, credential, service or database was accessed for
execution. No signing or broadcast was performed against a live node. No
production flags were enabled. Keep the draft unmerged pending independent
security review, hosted CI and operator acceptance.
