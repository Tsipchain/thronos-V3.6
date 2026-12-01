# BTC node-agent recovery v2

This procedure applies to the existing node-agent recovery PR. It does not
enable deposits, credits, withdrawals or signing.

## Production boundary

The local process is read-only against Bitcoin Core. It may call only the
allowlisted chain RPCs and the following watch-only wallet RPCs:

- `getwalletinfo`
- `listdescriptors`
- `getaddressinfo`
- `listtransactions`
- `gettransaction`

It cannot unlock a wallet, derive keys, sign, create or broadcast a Bitcoin
transaction. The Railway adapter receives authenticated tip/heartbeat
diagnostics only. Keep these values in effect:

```text
BTC_DEPOSIT_DELIVERY_ENABLED=0
credit_enabled=false
financial_settlement_ready=false
```

## What changed

- Startup mempool recovery accepts up to 100,000 transaction ids by default.
- Reads use bounded batches (`250` by default) and a bounded worker pool (`8`
  by default), never one unbounded future per mempool entry.
- A SHA-256 snapshot fingerprint, cursor, processed count and coverage state
  are stored in `btc_observer_recovery_progress` after each batch.
- A second mempool snapshot detects transactions entering or leaving while
  recovery is running.
- Recovery sends an authenticated heartbeat between batches and reports
  `recovery_phase`, cursor, total and coverage flags.
- `ThronosBridgeWatch` can accelerate current watched-wallet recovery, but a
  descriptor imported with `timestamp="now"` is not historical authority.
- The adapter accepts both `X-Node-Agent-Token` and
  `Authorization: Bearer ...`, plus the authenticated `/api/node-agent/heartbeat`
  alias. Missing/invalid credentials remain rejected.

## Required local variables

Set these only in the local node-agent process. Do not copy Bitcoin RPC
cookies, RPC passwords, descriptors or private keys into Railway variables.

```powershell
$env:BITCOIN_RPC_URL = 'http://127.0.0.1:8332'
$env:BTC_ADAPTER_URL = 'https://btc-api.thronoschain.org'
$env:BTC_OBSERVER_DB = 'C:\thronos\thronos-V3.6\data\btc_observer.db'
$env:BTC_WATCH_REGISTRY = 'C:\thronos\thronos-V3.6\data\btc_watch_registry.json'
$env:BTC_WATCH_WALLET = 'ThronosBridgeWatch'
$env:BTC_STARTUP_MEMPOOL_MAX_TXS = '100000'
$env:BTC_MEMPOOL_RPC_BATCH_SIZE = '250'
$env:BTC_MEMPOOL_RPC_CONCURRENCY = '8'
$env:BTC_WATCH_WALLET_PAGE_SIZE = '500'
$env:BTC_WATCH_WALLET_MAX_PAGES = '10000'
$env:BTC_RECONCILIATION_HEARTBEAT_SECONDS = '15'
$env:BTC_DEPOSIT_DELIVERY_ENABLED = '0'
```

`BTC_ADAPTER_NODE_AGENT_TOKEN` must be set in the local environment and must
match Railway's `NODE_AGENT_TOKEN`. Never paste the value into a command shown
in a ticket, chat, screenshot or commit.

## Safe Windows PowerShell update and restart

Run the following from the local checkout. The `--once` result is intentional:
exit `0` means read-only recovery is healthy; exit `2` means a heartbeat was
published but reconciliation/degraded mode remains and must not be treated as
production-ready.

```powershell
$ErrorActionPreference = 'Stop'
$Root = 'C:\thronos\thronos-V3.6'
$Cli = 'C:\Users\ProfessorS\Downloads\bitcoin-31.0-win64\bitcoin-31.0\bin\bitcoin-cli.exe'
$Db = Join-Path $Root 'data\btc_observer.db'
$Registry = Join-Path $Root 'data\btc_watch_registry.json'

Set-Location $Root
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'data\backups') | Out-Null
$Stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
if (Test-Path $Db) {
    Copy-Item $Db (Join-Path $Root "data\backups\btc_observer-$Stamp.db")
}

& $Cli -rpcwait getblockchaininfo
& $Cli -rpcwait getzmqnotifications

py -3 -m services.btc_node_agent --probe-zmq 10
py -3 -m services.btc_node_agent --once --db $Db --watch-registry $Registry
$OnceExit = $LASTEXITCODE
Write-Host "node-agent --once exit code: $OnceExit"
if ($OnceExit -ne 0 -and $OnceExit -ne 2) {
    throw "Read-only recovery failed before publishing a valid degraded/healthy status."
}

# Inspect status before replacing a running process.
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'services\.btc_node_agent' } |
    Select-Object ProcessId,Name,CommandLine
```

If the one-shot result is reviewed and the long-running agent is approved for
read-only operation, restart only that Python process. Do not stop
`bitcoin-qt`/Bitcoin Core:

```powershell
$agents = @(Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'services\.btc_node_agent' })
foreach ($agent in $agents) {
    Stop-Process -Id $agent.ProcessId -Force
}

New-Item -ItemType Directory -Force -Path (Join-Path $Root 'logs') | Out-Null
$OutLog = Join-Path $Root 'logs\btc-node-agent.out.log'
$ErrLog = Join-Path $Root 'logs\btc-node-agent.err.log'
Start-Process -FilePath 'py.exe' `
    -ArgumentList @('-3','-m','services.btc_node_agent','--db',$Db,'--watch-registry',$Registry) `
    -WorkingDirectory $Root `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog `
    -WindowStyle Hidden
```

Verify that only the node-agent Python process was restarted:

```powershell
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -match 'services\.btc_node_agent' } |
    Select-Object ProcessId,Name,CommandLine
Get-NetTCPConnection -LocalPort 8332,28332,28333,28334 -State Listen |
    Format-Table LocalAddress,LocalPort,State,OwningProcess
Get-Content $OutLog -Tail 80
Get-Content $ErrLog -Tail 80
```

## Operator review gate

Do not clear `observer_reconciliation_required`, `zmq_gap_detected` or
`outbox_blocked` merely because the deposit table and watch-only wallet show
zero transactions. Review:

1. canonical checkpoint and block hashes;
2. `pruneheight` versus every required checkpoint height;
3. descriptor timestamps and explicit watched-address ownership;
4. wallet tip synchronization and all `listtransactions` pages;
5. mempool snapshot fingerprint, second snapshot and durable cursor;
6. conflicts, spent outputs and reorg evidence;
7. existing deposits and every outbox row;
8. adapter heartbeat sequence and reported coverage.

Only after that review may an operator clear the two reconciliation flags in a
SQLite transaction as described in `BTC_OBSERVER_RECONCILIATION.md`. Keep
delivery and credits disabled during the review.

## Rollback

Rollback is code-and-database conservative:

1. Stop only the node-agent Python process.
2. Preserve the current SQLite file and logs; do not delete the database.
3. Restore the reviewed backup to a new path first, for example
   `data\backups\btc_observer-<timestamp>.db` to
   `data\btc_observer-rollback.db`.
4. Point `BTC_OBSERVER_DB` or `--db` to that restored copy and run `--once`.
5. Require exit `0` or an explicitly reviewed exit `2` before starting the
   long-running read-only process.

Never reset sequence metadata, manually edit checkpoint hashes, expose port
8332, or enable deposit delivery as part of rollback. A rollback restores
observation evidence only; it does not authorize financial settlement.
