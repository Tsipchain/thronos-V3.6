"""Isolated, wallet-free Core observer smoke test. Never uses an existing node."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests'), str(ROOT / 'tools/pair_a_ops1b/harness')]
import distributed as harness


@contextmanager
def isolated_node(binary):
    with tempfile.TemporaryDirectory(prefix='thronos-core-observer-') as tmp:
        data = Path(tmp) / 'data'
        data.mkdir()
        conf = data / 'empty.conf'
        conf.write_text('# isolated regtest only\n', encoding='ascii')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        command = [str(binary), '-regtest', '-server=1', '-disablewallet=1',
                   '-networkactive=0', '-listen=0', '-dnsseed=0', '-discover=0',
                   '-listenonion=0', '-persistmempool=0', '-rpcbind=127.0.0.1',
                   '-rpcallowip=127.0.0.1', f'-rpcport={port}', f'-datadir={data}', f'-conf={conf}']
        # Core output and cookies remain in the temporary directory.
        with (Path(tmp) / 'core.log').open('wb') as log:
            proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
            rpc = harness.live.LocalRPC(port, data / 'regtest' / '.cookie', methods={
                'getblockchaininfo', 'getdescriptorinfo', 'generatetodescriptor', 'scantxoutset', 'stop'})
            try:
                deadline = time.monotonic() + 60
                while True:
                    if proc.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError('isolated Core failed to start')
                    try:
                        info = rpc.call('getblockchaininfo')
                        break
                    except (OSError, RuntimeError, FileNotFoundError):
                        time.sleep(.2)
                if info['chain'] != 'regtest' or info['blocks'] != 0:
                    raise RuntimeError('isolated Core is not a fresh regtest')
                yield rpc
            finally:
                if proc.poll() is None:
                    try:
                        rpc.call('stop')
                    except Exception:
                        proc.terminate()
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bitcoind', required=True, type=Path)
    args = parser.parse_args()
    binary = args.bitcoind.resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise SystemExit('bitcoind must be an executable file')
    # This isolated process exercises the real LocalRPC implementation and R2
    # allowlist without the distributed harness's interactive approval wrapper.
    harness.live.LocalRPC.call = harness._local_call
    with isolated_node(binary) as setup:
        desc = setup.call('getdescriptorinfo', 'raw(51)')['descriptor']
        setup.call('generatetodescriptor', 7, desc)
        scan = setup.call('scantxoutset', 'start', [desc])
        if not scan.get('success') or not scan.get('unspents'):
            raise RuntimeError('isolated descriptor scan failed')
        row = min(scan['unspents'], key=lambda item: item['height'])
        rpc = harness.live.LocalRPC(setup.port, setup.cookie, methods=harness.METHODS)
        source = harness.live.BitcoinCoreRegtestSnapshotSource(
            harness.live.ObserverRPC(rpc), service_id=harness.f.SERVICE,
            reserve_domain=harness.f.RESERVE, accounting_domain=harness.f.ACCOUNTING,
            reserve_descriptor=desc, input_txid=row['txid'], input_vout=row['vout'],
            reserve_state_source=harness.live.SyntheticDomain(harness.f.RESERVE),
            accounting_source=harness.live.SyntheticDomain(harness.f.ACCOUNTING))
        snapshot = source.snapshot()
        if snapshot['network'] != 'regtest' or snapshot['outpoint']['confirmations'] != 7:
            raise RuntimeError('isolated observer snapshot mismatch')
        if snapshot['reserve']['confirmed_sats'] < snapshot['outpoint']['amount_sats']:
            raise RuntimeError('isolated reserve mismatch')
    print('Isolated Bitcoin Core Regtest observer PASS (wallet disabled, no broadcast)')


if __name__ == '__main__':
    main()
