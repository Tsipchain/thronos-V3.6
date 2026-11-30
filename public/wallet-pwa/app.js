// ─── Crypto helpers ───────────────────────────────────────────────────────────

function hexToBytes(hex) {
  const b = new Uint8Array(hex.length / 2);
  for (let i = 0; i < b.length; i++) b[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return b;
}
function bytesToHex(b) {
  return Array.from(b).map(x => x.toString(16).padStart(2, '0')).join('');
}

async function pbkdfKey(pin, saltBytes) {
  const km = await crypto.subtle.importKey('raw', new TextEncoder().encode(pin), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', salt: saltBytes, iterations: 250000, hash: 'SHA-256' },
    km, { name: 'AES-GCM', length: 256 }, true, ['encrypt', 'decrypt']
  );
}

async function decryptBlob(blob, pin) {
  const p = typeof blob === 'string' ? JSON.parse(blob) : blob;
  const key = await pbkdfKey(pin, hexToBytes(p.salt));
  const plain = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: hexToBytes(p.iv) }, key, hexToBytes(p.ct)
  );
  return bytesToHex(new Uint8Array(plain));
}

async function encryptBlob(dataHex, pin) {
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await pbkdfKey(pin, salt);
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, hexToBytes(dataHex));
  return { v: 1, salt: bytesToHex(salt), iv: bytesToHex(iv), ct: bytesToHex(new Uint8Array(ct)) };
}

// Generates a fresh secp256k1 keypair and derives a THR address using the
// same scheme as the mobile app (thrAddressFromPubKey in wallet.ts):
// THR + uppercase-hex(ripemd160(sha256(compressed_pubkey))).slice(0,40)
let _nobleLibs = null;
async function _loadNobleLibs() {
  if (_nobleLibs) return _nobleLibs;
  const [{ secp256k1 }, { sha256 }, { ripemd160 }, sha3Mod] = await Promise.all([
    import('https://esm.sh/@noble/curves@1.4.0/secp256k1'),
    import('https://esm.sh/@noble/hashes@1.4.0/sha256'),
    import('https://esm.sh/@noble/hashes@1.4.0/ripemd160'),
    import('https://esm.sh/@noble/hashes@1.4.0/sha3'),
  ]);
  const keccak_256 = sha3Mod.keccak_256 || sha3Mod.keccak256;
  _nobleLibs = { secp256k1, sha256, ripemd160, keccak_256 };
  return _nobleLibs;
}

async function generateThrKeypair() {
  const { secp256k1, sha256, ripemd160 } = await _loadNobleLibs();
  const privBytes = secp256k1.utils.randomPrivateKey();
  const pubBytes = secp256k1.getPublicKey(privBytes, true); // compressed
  const h1 = sha256(pubBytes);
  const h2 = ripemd160(h1);
  const address = 'THR' + bytesToHex(h2).substring(0, 40).toUpperCase();
  return { privHex: bytesToHex(privBytes), pubHex: bytesToHex(pubBytes), address };
}

async function encryptWithKey(rawKey32, dataHex) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const aesKey = await crypto.subtle.importKey('raw', rawKey32, 'AES-GCM', false, ['encrypt']);
  const ct = await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, aesKey, hexToBytes(dataHex));
  return { iv: bytesToHex(iv), ct: bytesToHex(new Uint8Array(ct)) };
}

async function decryptWithKey(rawKey32, envelope) {
  const aesKey = await crypto.subtle.importKey('raw', rawKey32, 'AES-GCM', false, ['decrypt']);
  const plain = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: hexToBytes(envelope.iv) }, aesKey, hexToBytes(envelope.ct)
  );
  return bytesToHex(new Uint8Array(plain));
}

async function wrapForSession(address, privHex) {
  const sk = crypto.getRandomValues(new Uint8Array(32));
  const envelope = await encryptWithKey(sk, privHex);
  sessionStorage.setItem(`thr_sk_${address}`, bytesToHex(sk));
  return envelope;
}
async function unwrapFromSession(address, envelope) {
  const skHex = sessionStorage.getItem(`thr_sk_${address}`);
  if (!skHex) throw new Error('session_expired');
  return decryptWithKey(hexToBytes(skHex), envelope);
}

// ─── WebAuthn ─────────────────────────────────────────────────────────────────

const RP_ID = ['localhost', '127.0.0.1'].includes(location.hostname)
  ? 'localhost'
  : location.hostname.endsWith('thronoschain.org') ? 'thronoschain.org' : location.hostname;

const PRF_LABEL = new TextEncoder().encode('thronos-wallet-v1');

async function webauthnAvailable() {
  return !!(window.PublicKeyCredential &&
    await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable().catch(() => false));
}

async function registerWebAuthn(address) {
  const cred = await navigator.credentials.create({
    publicKey: {
      challenge: crypto.getRandomValues(new Uint8Array(32)),
      rp: { name: 'Thronos Wallet', id: RP_ID },
      user: { id: new TextEncoder().encode(address.slice(-32)), name: address, displayName: 'THR Wallet' },
      pubKeyCredParams: [{ alg: -7, type: 'public-key' }, { alg: -257, type: 'public-key' }],
      authenticatorSelection: { authenticatorAttachment: 'platform', userVerification: 'required', residentKey: 'preferred' },
      extensions: { prf: { eval: { first: PRF_LABEL } } },
      timeout: 60000
    }
  });
  return cred;
}

async function assertWebAuthn(credIdHex) {
  return navigator.credentials.get({
    publicKey: {
      challenge: crypto.getRandomValues(new Uint8Array(32)),
      rpId: RP_ID,
      allowCredentials: [{ type: 'public-key', id: hexToBytes(credIdHex) }],
      userVerification: 'required',
      extensions: { prf: { eval: { first: PRF_LABEL } } },
      timeout: 60000
    }
  });
}

// ─── Unified Transaction Approval Gate ────────────────────────────────────────
// Every wallet action that touches funds (send, swap, NFT, connect, token
// creation, pool deposit, withdraw) MUST pass through this gate.
// Biometric / passkey is REQUIRED — no PIN fallback, no confirm() fallback.
// If no passkey is registered the action is blocked until the user sets one up.

async function requireTxApproval({ action, lines, address }) {
  const addr = address || getActiveAddr();
  const fid = addr ? LS.getObj(`thr_fid_${addr}`) : null;
  const hasFid = !!(fid?.credId);

  return new Promise((resolve) => {
    const overlay = document.createElement('div');
    overlay.className = 'thr-tx-approval-overlay';
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.88);z-index:10001;display:flex;align-items:center;justify-content:center;padding:16px;';

    const detailRows = (lines || []).map(
      l => `<div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid #1a1535">
        <span style="color:var(--muted);font-size:.78rem">${escHtml(l.label)}</span>
        <span style="color:#fff;font-size:.85rem;font-weight:600;text-align:right;max-width:60%;word-break:break-all">${escHtml(String(l.value))}</span>
      </div>`
    ).join('');

    overlay.innerHTML = `
    <div style="background:#13112a;border:1px solid #2a2050;border-radius:12px;padding:20px;width:100%;max-width:400px;">
      <div style="font-weight:700;color:#b08cf8;margin-bottom:16px;font-size:15px;text-align:center;">
        🔐 ${escHtml(action || 'Transaction')} Approval
      </div>
      <div style="background:#0d0a1a;border:1px solid #2a2050;border-radius:8px;padding:14px;margin-bottom:16px;">
        ${detailRows}
      </div>
      ${hasFid ? `
        <button id="txApproveFidBtn" class="btn btn--faceid" style="width:100%;margin-bottom:8px">${fidSvg()} Confirm with Biometric</button>
        <div style="margin:6px 0;color:var(--muted);font-size:.72rem;text-align:center">Biometric verification required for all transactions</div>
      ` : `
        <div style="background:#1a1020;border:1px solid #f8446c44;border-radius:8px;padding:14px;margin-bottom:12px;text-align:center">
          <div style="color:#f8446c;font-weight:600;margin-bottom:6px">Biometric Not Set Up</div>
          <div style="color:var(--muted);font-size:.78rem">You must register Face ID / Touch ID / passkey before approving transactions.</div>
          <button id="txApproveSetupBtn" class="btn btn--primary" style="margin-top:10px;padding:8px 20px;font-size:.82rem">Set Up Biometric Now</button>
        </div>
      `}
      <button id="txApproveCancelBtn" style="width:100%;padding:8px;background:none;border:1px solid #333;border-radius:6px;color:#666;font-size:.82rem;cursor:pointer;">Cancel</button>
      <div id="txApproveErr" style="color:#ff6b6b;font-size:.82rem;margin-top:8px;text-align:center;min-height:16px"></div>
    </div>`;

    document.body.appendChild(overlay);
    const cleanup = (result) => { overlay.remove(); resolve(result); };

    overlay.querySelector('#txApproveCancelBtn').addEventListener('click', () => cleanup(false));
    overlay.addEventListener('click', (e) => { if (e.target === overlay) cleanup(false); });

    if (hasFid) {
      overlay.querySelector('#txApproveFidBtn').addEventListener('click', async () => {
        try {
          await assertWebAuthn(fid.credId);
          cleanup(true);
        } catch {
          const errEl = overlay.querySelector('#txApproveErr');
          if (errEl) errEl.textContent = 'Biometric verification failed or cancelled';
        }
      });
    } else {
      const setupBtn = overlay.querySelector('#txApproveSetupBtn');
      if (setupBtn) {
        setupBtn.addEventListener('click', async () => {
          cleanup(false);
          if (typeof showFaceIdSetup === 'function') showFaceIdSetup(addr);
        });
      }
    }
  });
}

// ─── Multi-account storage ────────────────────────────────────────────────────
// Schema:
//   thr_accounts  → JSON: [{ address, kit: string, label?: string }]
//   thr_active    → string: active address
//   thr_fid_<addr>→ JSON: { credId, mode }   (Face ID per account)
//   thr_env_<addr>→ JSON: { iv, ct }         (encrypted private key for FID)
//   sessionStorage thr_sk_<addr> → hex       (session key, cleared on tab close)

const LS = {
  get: k => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
  del: k => { try { localStorage.removeItem(k); } catch {} },
  getObj: k => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } },
  setObj: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} }
};

function getAccounts() { return LS.getObj('thr_accounts') || []; }
function saveAccounts(accs) { LS.setObj('thr_accounts', accs); }
function getActiveAddr() { return LS.get('thr_active') || null; }
function setActiveAddr(addr) { LS.set('thr_active', addr); }

function getAccount(address) {
  return getAccounts().find(a => a.address === address) || null;
}

function upsertAccount(address, kit, label, pledge_send_secret) {
  const accs = getAccounts();
  const idx = accs.findIndex(a => a.address === address);
  const entry = { address, kit: typeof kit === 'string' ? kit : JSON.stringify(kit), label: label || shortAddr(address) };
  if (pledge_send_secret) entry.pledge_send_secret = pledge_send_secret;
  if (idx >= 0) accs[idx] = entry; else accs.push(entry);
  saveAccounts(accs);
}

function removeAccount(address) {
  saveAccounts(getAccounts().filter(a => a.address !== address));
  LS.del(`thr_fid_${address}`);
  LS.del(`thr_env_${address}`);
  sessionStorage.removeItem(`thr_sk_${address}`);
  // A removed wallet must not leave encrypted music blobs behind on this device.
  if (typeof _musicCacheClear === 'function') _musicCacheClear(address).catch(() => {});
  if (getActiveAddr() === address) {
    const remaining = getAccounts();
    setActiveAddr(remaining.length ? remaining[0].address : null);
  }
}

function shortAddr(addr) { return addr ? `${addr.slice(0, 6)}…${addr.slice(-4)}` : ''; }

// ─── In-memory unlocked wallets ───────────────────────────────────────────────
// Map<address → { privHex }>  — only populated after successful unlock
const unlocked = new Map();

// ─── API ──────────────────────────────────────────────────────────────────────

// When running inside the Capacitor native shell, use absolute URL set by index.html
const _NATIVE_API = (window.__THRONOS_NATIVE__ && window.__THRONOS_API__) ? window.__THRONOS_API__ : null;
const API_BASE  = _NATIVE_API || (location.hostname === 'localhost' || location.hostname.startsWith('192.') ? '' : '');
const API_READ  = _NATIVE_API || 'https://api.thronoschain.org';
const API_WRITE = _NATIVE_API || 'https://api.thronoschain.org';

async function fetchBalances(address) {
  // Use the same endpoint as the web wallet: /api/balances?show_zero=true
  try {
    const r = await fetch(`${API_WRITE}/api/balances?address=${encodeURIComponent(address)}&show_zero=true`);
    if (r.ok) {
      const d = await r.json();
      const tokens = Array.isArray(d.tokens) ? d.tokens : [];
      const thr = tokens.find(t => t.symbol === 'THR')?.balance ?? d.thr_balance ?? 0;
      if (Number(thr) > 0 || tokens.length) return d;
    }
  } catch {}
  // If address has no balance, try legacy_address from Recovery Kit
  try {
    const acc = getAccount(address);
    const kitRaw = acc?.kit;
    const kit = kitRaw ? (typeof kitRaw === 'string' ? JSON.parse(kitRaw) : kitRaw) : null;
    const legacy = kit?.legacy_address;
    if (legacy && legacy !== address) {
      const r2 = await fetch(`${API_WRITE}/api/balances?address=${encodeURIComponent(legacy)}&show_zero=true`);
      if (r2.ok) return await r2.json();
    }
  } catch {}
  return null;
}


// ─── Cross-chain portfolio helpers ────────────────────────────────────────────

let _ethers = null;
async function _loadEthers() {
  if (_ethers) return _ethers;
  if (window.ethers) { _ethers = window.ethers; return _ethers; }
  await new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/ethers@5.7.2/dist/ethers.umd.min.js';
    s.onload = () => { _ethers = window.ethers; resolve(); };
    s.onerror = () => resolve(); // proceed even if CDN fails
    document.head.appendChild(s);
  });
  return _ethers;
}

async function _deriveEvmAddress(privHex) {
  try {
    const { secp256k1, keccak_256 } = await _loadNobleLibs();
    if (!secp256k1 || !keccak_256) return null;
    const privBytes = hexToBytes(privHex.replace(/^0x/, ''));
    // getPublicKey(false) → 65-byte uncompressed point (04 || x || y)
    const pubUncompressed = secp256k1.getPublicKey(privBytes, false);
    const pubKeyBytes = pubUncompressed.slice(1); // strip 0x04 prefix → 64 bytes
    const hash = keccak_256(pubKeyBytes);          // keccak256 of x‖y
    return '0x' + bytesToHex(hash.slice(12));      // last 20 bytes = EVM address
  } catch { return null; }
}

async function _fetchBtcAddress(privHex, address) {
  if (!privHex) return '';
  const cacheKey = `thr_btc_address_${address}`;
  const cached = localStorage.getItem(cacheKey);
  if (cached) return cached;
  try {
    const r = await fetch(`${API_WRITE}/api/wallet/v1/btc-address-from-key`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ private_key_hex: privHex }),
    });
    const d = await r.json();
    if (d.ok && d.btc_address) {
      localStorage.setItem(cacheKey, d.btc_address);
      return d.btc_address;
    }
  } catch {}
  return '';
}

async function _fetchBtcBalance(btcAddr) {
  if (!btcAddr) return null;
  try {
    const r = await fetch(`https://blockstream.info/api/address/${encodeURIComponent(btcAddr)}`, { signal: AbortSignal.timeout(8000) });
    if (!r.ok) return null;
    const d = await r.json();
    const sats = (d.chain_stats?.funded_txo_sum || 0) - (d.chain_stats?.spent_txo_sum || 0);
    return sats / 1e8;
  } catch { return null; }
}

async function _fetchBtcTxHistory(btcAddr) {
  if (!btcAddr) return [];
  try {
    const r = await fetch(`https://blockstream.info/api/address/${encodeURIComponent(btcAddr)}/txs`, { signal: AbortSignal.timeout(10000) });
    if (!r.ok) return [];
    const txs = await r.json();
    if (!Array.isArray(txs)) return [];
    return txs.map(tx => {
      const inputSats = (tx.vin || []).reduce((s, v) => s + (v.prevout?.scriptpubkey_address === btcAddr ? (v.prevout.value || 0) : 0), 0);
      const outputSats = (tx.vout || []).reduce((s, v) => s + (v.scriptpubkey_address === btcAddr ? (v.value || 0) : 0), 0);
      const dir = inputSats > 0 ? 'out' : 'in';
      const amtSats = dir === 'in' ? outputSats : (inputSats - outputSats);
      return {
        event_type: 'transfer',
        kind: 'transfer',
        chain: 'btc',
        asset_symbol: 'BTC',
        asset: 'BTC',
        direction: dir,
        amount: Math.abs(amtSats) / 1e8,
        fee_burned: (tx.fee || 0) / 1e8,
        tx_hash: tx.txid || '',
        external_txid: tx.txid || '',
        timestamp: tx.status?.block_time || null,
        status: tx.status?.confirmed ? 'confirmed' : 'pending',
        from: dir === 'in' ? (tx.vin?.[0]?.prevout?.scriptpubkey_address || '') : btcAddr,
        to: dir === 'out' ? ((tx.vout || []).find(v => v.scriptpubkey_address !== btcAddr)?.scriptpubkey_address || '') : btcAddr,
      };
    });
  } catch { return []; }
}

async function _fetchEvmNative(evmAddr, rpcUrl) {
  if (!evmAddr || !rpcUrl) return null;
  try {
    const r = await fetch(rpcUrl, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc:'2.0', method:'eth_getBalance', params:[evmAddr,'latest'], id:1 }),
      signal: AbortSignal.timeout(8000),
    });
    const d = await r.json();
    if (d.error || !d.result) return null;
    return parseInt(d.result, 16) / 1e18;
  } catch { return null; }
}

async function _fetchErc20(evmAddr, tokenContract, rpcUrl, decimals) {
  if (!evmAddr || !tokenContract || !rpcUrl) return null;
  try {
    const data = '0x70a08231' + evmAddr.replace(/^0x/, '').padStart(64, '0');
    const r = await fetch(rpcUrl, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc:'2.0', method:'eth_call', params:[{to:tokenContract, data},'latest'], id:1 }),
      signal: AbortSignal.timeout(8000),
    });
    const d = await r.json();
    if (d.error || !d.result || d.result === '0x' || d.result === '0x' + '0'.repeat(64)) return null;
    // Use BigInt to avoid precision loss on 256-bit ERC20 balances
    const raw = BigInt(d.result);
    if (raw === 0n) return 0;
    const divisor = BigInt(10 ** decimals);
    const whole = Number(raw / divisor);
    const frac  = Number(raw % divisor) / (10 ** decimals);
    return whole + frac;
  } catch { return null; }
}

const _CC_RPC = {
  eth:  'https://eth.llamarpc.com',
  bnb:  'https://bsc-dataseed.binance.org',
  arb:  'https://arb1.arbitrum.io/rpc',
  op:   'https://mainnet.optimism.io',
  base: 'https://mainnet.base.org',
  poly: 'https://polygon-rpc.com',
};
const _USDT_BNB  = '0x55d398326f99059fF775485246999027B3197955'; // 18 dec
const _USDT_ARB  = '0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9'; // 6 dec
const _USDC_BASE = '0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913'; // 6 dec — native Circle USDC
const _USDC_ARB  = '0xaf88d065e77c8cC2239327C5EDb3A432268e5831'; // 6 dec — native Circle USDC

// EVM asset action config
const _EVM_CHAIN_IDS = { ethereum: 1, bnb: 56, arbitrum: 42161, base: 8453, polygon: 137 };
const _USDT_POLY = '0xc2132D05D31c914a87C6611C10748AEb04B58e8F'; // 6 dec
const _USDC_POLY = '0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359'; // 6 dec
const _EVM_TOKENS = {
  bnb:      { USDT: { contract: _USDT_BNB, decimals: 18 } },
  arbitrum: { USDT: { contract: _USDT_ARB, decimals: 6 }, USDC: { contract: _USDC_ARB, decimals: 6 } },
  base:     { USDC: { contract: _USDC_BASE, decimals: 6  } },
  polygon:  { USDT: { contract: _USDT_POLY, decimals: 6  }, USDC: { contract: _USDC_POLY, decimals: 6 } },
};
const _EVM_POOL_IDS = { bnb: 'bsc-usdt', base: 'base-usdc' };

// System addresses that must NEVER be used as a personal wallet sender.
// Includes Pythia pool vault and known fee-collector/treasury addresses.
const _EVM_BLOCKED_SENDERS = new Set([
  '0x76b1926f40c596e10c30ae7a359df8a0b21ac4a2', // Pythia pool vault
  '0x9aa993d1e59e777101443339b934a0605619cc69', // fee collector / treasury
]);

/**
 * Pre-send guard for EVM send. Returns {ok:true} or {ok:false, reason, userMsg}.
 * All checks must pass before any signing attempt is made.
 */
async function _pwaEvmSendGuard(network, evmAddr) {
  // 1. Wallet unlocked
  if (!_pwaSigningCtx?.privHex) {
    return { ok: false, reason: 'wallet_locked',
             userMsg: 'Wallet is locked. Unlock your wallet before sending.' };
  }
  // 2. Chain supported
  if (!_EVM_CHAIN_IDS[network]) {
    return { ok: false, reason: 'unsupported_chain',
             userMsg: `Chain "${network}" is not supported for EVM send.` };
  }
  // 3. Signer library present and has a valid sign method
  let _secp;
  try {
    const libs = await _loadNobleLibs();
    _secp = libs?.secp256k1;
  } catch (e) {
    return { ok: false, reason: 'signer_load_failed',
             userMsg: 'EVM signer unavailable. Wallet build must be updated before sending.' };
  }
  if (typeof _secp?.signAsync !== 'function' && typeof _secp?.sign !== 'function') {
    return { ok: false, reason: 'signer_missing',
             userMsg: 'EVM signer unavailable. Wallet build must be updated before sending.' };
  }
  // 4. Re-derive EVM address from live session key and verify it matches displayed From
  let derivedAddr;
  try {
    derivedAddr = await _deriveEvmAddress(_pwaSigningCtx.privHex);
  } catch (e) {
    return { ok: false, reason: 'derive_failed',
             userMsg: 'Could not derive EVM address for this wallet. EVM Send blocked.' };
  }
  if (!derivedAddr) {
    return { ok: false, reason: 'derive_empty',
             userMsg: 'Could not derive EVM address for this wallet. EVM Send blocked.' };
  }
  if (derivedAddr.toLowerCase() !== (evmAddr || '').toLowerCase()) {
    return {
      ok: false, reason: 'address_mismatch',
      userMsg: 'Sender address mismatch. Refusing to sign.\n\n' +
               'Displayed: ' + evmAddr + '\n' +
               'Derived:   ' + derivedAddr + '\n\n' +
               'This may indicate a fee collector or vault address was shown instead of your wallet address.',
    };
  }
  // 5. Block known system / vault / fee-collector addresses
  if (_EVM_BLOCKED_SENDERS.has((evmAddr || '').toLowerCase())) {
    return {
      ok: false, reason: 'blocked_sender',
      userMsg: 'Sender address mismatch. Refusing to sign.\n\n' +
               evmAddr + ' is a system or vault address and cannot be used as a personal wallet sender.',
    };
  }
  return { ok: true, derivedAddr, secp: _secp };
}

// Signing context set when wallet is unlocked in showWallet(); cleared on lock
let _pwaSigningCtx = null;

async function _fetchAllChainBalances(privHex, btcAddr) {
  const evmAddr = privHex ? await _deriveEvmAddress(privHex) : null;
  const [btc, eth, bnb, arb, op, base, poly, usdtBnb, usdtArb, usdcBase, usdcArb] = await Promise.allSettled([
    _fetchBtcBalance(btcAddr),
    _fetchEvmNative(evmAddr, _CC_RPC.eth),
    _fetchEvmNative(evmAddr, _CC_RPC.bnb),
    _fetchEvmNative(evmAddr, _CC_RPC.arb),
    _fetchEvmNative(evmAddr, _CC_RPC.op),
    _fetchEvmNative(evmAddr, _CC_RPC.base),
    _fetchEvmNative(evmAddr, _CC_RPC.poly),
    _fetchErc20(evmAddr, _USDT_BNB, _CC_RPC.bnb, 18),
    _fetchErc20(evmAddr, _USDT_ARB, _CC_RPC.arb, 6),
    _fetchErc20(evmAddr, _USDC_BASE, _CC_RPC.base, 6),
    _fetchErc20(evmAddr, _USDC_ARB, _CC_RPC.arb, 6),
  ]);
  const v = r => r.status === 'fulfilled' ? r.value : null;
  return { evmAddr, btc: v(btc), eth: v(eth), bnb: v(bnb), arb: v(arb), op: v(op), base: v(base), poly: v(poly), usdtBnb: v(usdtBnb), usdtArb: v(usdtArb), usdcBase: v(usdcBase), usdcArb: v(usdcArb) };
}

async function fetchHistory(address) {
  try {
    const r = await fetch(`${API_WRITE}/wallet_data/${encodeURIComponent(address)}`);
    if (!r.ok) return [];
    const d = await r.json();
    return Array.isArray(d.transactions) ? d.transactions : [];
  } catch { return []; }
}

async function sendToken(from, to, amount, token, privKeyOverride) {
  const ws = window.walletSession;
  const tok = (token || 'THR').toUpperCase();

  if (ws && ws.buildWalletActionIntent && ws.signWalletActionIntent && !(ws.isLocked && ws.isLocked())) {
    const payload = { to: to.trim(), token: tok, amount: String(amount) };
    const intent = await ws.buildWalletActionIntent(
      'internal_transfer',
      { from_thr: from, wallet_id: from, chain: 'thronos', asset: tok, amount: String(amount), recipient: to.trim() },
      payload
    );
    const { signature, public_key } = await ws.signWalletActionIntent(intent);
    const r = await fetch(`${API_WRITE}/api/wallet/v1/transfer`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ intent, signature, public_key, payload }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok && !d.error) return d;
    throw new Error(d.error || d.message || 'send_failed');
  }

  if (privKeyOverride && !_pwaSigningCtx?.privHex) {
    _pwaSigningCtx = { address: from, privHex: privKeyOverride };
  }
  if (!_pwaSigningCtx?.privHex) {
    throw new Error('Wallet is locked — unlock with biometric/passkey first.');
  }
  return _pwaSendSignedIntent(from, to.trim(), amount, tok);
}

async function _pwaSendSignedIntent(from, recipient, amount, asset) {
  const { secp256k1, sha256 } = await _loadNobleLibs();
  const privBytes = hexToBytes(_pwaSigningCtx.privHex.replace(/^0x/, ''));
  const pubBytes = secp256k1.getPublicKey(privBytes, true);

  const intent = {
    amount: String(amount),
    asset: asset,
    asset_origin_chain: 'thronos',
    created_at: new Date().toISOString(),
    fee_asset: 'THR',
    from_thr: from,
    nonce: bytesToHex(crypto.getRandomValues(new Uint8Array(16))),
    recipient: recipient,
    type: 'thronos_internal_transfer',
    version: '1',
  };

  const fields = ['amount','asset','asset_origin_chain','created_at',
                  'fee_asset','from_thr','nonce','recipient','type','version'];
  const canonical = '{' + fields.map(k => `"${k}":${JSON.stringify(String(intent[k]))}`).join(',') + '}';
  const msgBytes = new TextEncoder().encode(canonical);
  const hash = sha256(msgBytes);

  let sig;
  if (typeof secp256k1.sign === 'function') {
    sig = secp256k1.sign(hash, privBytes, { lowS: true });
  } else {
    sig = await secp256k1.signAsync(hash, privBytes, { lowS: true });
  }

  const r = await fetch(`${API_WRITE}/api/wallet/internal-transfer`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      intent,
      signature: sig.toDERHex(),
      public_key: bytesToHex(pubBytes),
    }),
  });
  const d = await r.json().catch(() => ({}));
  if (r.ok && d.ok !== false) return d;
  throw new Error(d.error || d.detail || d.message || 'send_failed');
}

// ─── DOM helpers ──────────────────────────────────────────────────────────────

const root = document.getElementById('root');
function render(html) { root.innerHTML = html; }
function setError(msg) { const e = document.getElementById('err'); if (e) { e.textContent = msg || ''; e.classList.toggle('hidden', !msg); } }
function setSuccess(msg) { const e = document.getElementById('ok'); if (e) { e.textContent = msg || ''; e.classList.toggle('hidden', !msg); } }
function readFile(file) {
  return new Promise((res, rej) => { const r = new FileReader(); r.onload = e => res(e.target.result); r.onerror = rej; r.readAsText(file); });
}

// ─── Token display helpers ────────────────────────────────────────────────────

const TOKEN_ICONS = { THR: '⬡', BTC: '₿', ETH: 'Ξ', WBTC: '₿', WETH: 'Ξ', USDT: '₮', USDC: '○', TZM: 'T' };

// Existing ThronosCoin artwork; visual only. No wallet or signing code changes.
const THR_COIN_LOGO_URL = '/static/img/thronos-coin.png';
const THR_COIN_MARK = '<img class="thr-coin-mark" src="' + THR_COIN_LOGO_URL + '" alt="" aria-hidden="true" loading="lazy">';
function tokenIcon(symbol) { return (symbol || '').toUpperCase() === 'THR' ? THR_COIN_MARK : (TOKEN_ICONS[(symbol || '').toUpperCase()] || '◆'); }


function renderBalances(data) {
  if (!data) return '<p style="color:var(--muted);font-size:.88rem">Could not load balances.</p>';
  // data may be an object { THR: "100", BTC: "0.001", ... } or { thr_balance: "100", balances: {...} }
  let tokens = {};
  if (data.thr_balance !== undefined) tokens.THR = data.thr_balance;
  if (data.balance !== undefined && !tokens.THR) tokens.THR = data.balance;
  if (data.balances && typeof data.balances === 'object') Object.assign(tokens, data.balances);
  // Also check top-level keys that look like token amounts
  for (const [k, v] of Object.entries(data)) {
    if (typeof v === 'string' || typeof v === 'number') {
      const sym = k.toUpperCase();
      if (!['ADDRESS', 'STATUS', 'NONCE', 'ERROR', 'MESSAGE'].includes(sym) && !tokens[sym]) tokens[sym] = v;
    }
  }
  const entries = Object.entries(tokens).filter(([, v]) => v !== undefined && v !== null && v !== '');
  if (!entries.length) return '<p style="color:var(--muted);font-size:.88rem">No balance data.</p>';
  return entries.map(([sym, val]) => `
    <div class="token-row">
      <span class="token-icon">${tokenIcon(sym)}</span>
      <span class="token-sym">${sym}</span>
      <span class="token-bal">${Number(val).toLocaleString(undefined, { maximumFractionDigits: 8 })}</span>
    </div>
  `).join('');
}

// ─── Import screen ────────────────────────────────────────────────────────────

async function showImport(addingExtra = false) {
  const title = addingExtra ? 'Add Account' : 'Import Wallet';
  const sub = addingExtra ? 'Import an additional Recovery Kit (.json) to add a new account.' : 'Open your Recovery Kit (.json) file and enter your PIN.';

  render(`
    <div class="screen">
      <div class="logo thr-brand thr-brand--large">${THR_COIN_MARK}<span>THR</span></div>
      <p class="tagline">Thronos Chain Wallet</p>

      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">
        <button class="btn btn--ghost" id="tabCreate" style="flex:1;min-width:80px;padding:8px;font-size:.8rem;border-radius:10px;display:none">✨ New Wallet</button>
        <button class="btn" id="tabKit" style="flex:1;min-width:80px;padding:8px;font-size:.8rem;background:var(--accent);color:#fff;border-radius:10px">Recovery Kit</button>
        <button class="btn btn--ghost" id="tabBtcPledge" style="flex:1;min-width:80px;padding:8px;font-size:.8rem;border-radius:10px">₿ BTC Pledge</button>
        <button class="btn btn--ghost" id="tabUsdtPledge" style="flex:1;min-width:80px;padding:8px;font-size:.8rem;border-radius:10px">💵 USDT Pledge</button>
      </div>

      <!-- Create New Wallet tab -->
      <div id="paneCreate" class="card" style="display:none">
        <h2 style="font-size:1.1rem">Create New Wallet</h2>
        <p style="color:var(--muted);font-size:.85rem">Generate a brand-new Thronos address on this device. Your private key never leaves the browser.</p>
        <div id="createStep1">
          <button class="btn btn--primary" id="generateWalletBtn">⚡ Generate New Wallet</button>
        </div>
        <div id="createStep2" style="display:none;margin-top:12px">
          <div id="createAddrBox" style="background:#0d0a1a;border:1px solid var(--accent);border-radius:8px;padding:10px;font-size:.82rem;color:var(--accent);word-break:break-all;margin-bottom:10px"></div>
          <p style="color:#ff6b6b;font-size:.78rem;margin-bottom:8px">⚠️ Set a PIN to protect this wallet. There is no recovery if you lose both your PIN and the Recovery Kit file you'll download next.</p>
          <input type="text" id="createLabel" class="input" placeholder="Account label (optional)">
          <input type="password" id="createPin" class="input mt8" placeholder="New PIN (4-8 digits)" autocomplete="new-password">
          <input type="password" id="createPinConfirm" class="input mt8" placeholder="Confirm PIN" autocomplete="new-password">
          <button class="btn btn--primary mt8" id="createConfirmBtn">✅ Create Wallet</button>
        </div>
        <div id="createErr" class="banner banner--error hidden"></div>
      </div>

      <!-- Recovery Kit tab -->
      <div id="paneKit" class="card">
        <h2 style="font-size:1.1rem">${title}</h2>
        <p style="color:var(--muted);font-size:.85rem">${sub}</p>
        <button class="btn btn--primary" id="pickFile">Select Recovery Kit</button>
        <div id="filePill" class="file-pill hidden"></div>
        <div id="labelRow" class="hidden" style="display:flex;flex-direction:column;gap:8px">
          <input type="text" id="label" class="input" placeholder="Account label (optional)">
        </div>
        <div id="pinSection" class="hidden" style="display:flex;flex-direction:column;gap:12px">
          <input type="password" id="pin" class="input" placeholder="Enter PIN" autocomplete="current-password">
          <button class="btn btn--primary" id="importBtn">Unlock</button>
        </div>
        <div id="err" class="banner banner--error hidden"></div>
        <p style="margin-top:14px;font-size:.78rem;color:var(--muted);text-align:center">Migrating from old pledge system? <button class="btn--link" id="showPledgeSecretBtn" style="color:var(--accent);background:none;border:none;cursor:pointer;font-size:.78rem;padding:0;text-decoration:underline">Use your Pledge Secret →</button></p>
      </div>

      <!-- BTC Pledge tab (new wallet via direct BTC payment) -->
      <div id="paneBtcPledge" class="card" style="display:none">
        <h2 style="font-size:1.1rem">₿ BTC Pledge</h2>
        <p style="color:var(--muted);font-size:.85rem">Send a small BTC fee to the pledge address below, then submit your sending BTC address to claim a THR wallet.</p>
        <div id="btcPledgeStep1">
          <div style="background:#0d0a1a;border:1px solid #F7931A;border-radius:8px;padding:10px;font-size:.82rem;color:#F7931A;word-break:break-all;margin-bottom:10px" id="btcPledgeVaultBox">Loading vault address…</div>
          <input type="text" id="btcPledgeAddr" class="input" placeholder="Your BTC address (sender)" autocomplete="off">
          <input type="text" id="btcPledgeText" class="input mt8" placeholder="Pledge message (optional)">
          <button class="btn btn--primary mt8" id="btcPledgeSubmitBtn">📤 Submit Pledge</button>
        </div>
        <div id="btcPledgeStep2" style="display:none;margin-top:12px">
          <div id="btcPledgeInfo" style="background:#0d0a1a;border:1px solid var(--accent);border-radius:8px;padding:10px;font-size:.82rem;color:var(--accent);word-break:break-all;margin-bottom:10px"></div>
          <div id="btcPledgeSecretBox" style="background:#1a0a0a;border:1px solid #ff6b6b;border-radius:8px;padding:10px;font-size:.8rem;color:#ff6b6b;word-break:break-all;margin-bottom:10px"></div>
          <button class="btn btn--ghost" id="btcPledgeCheckBtn">🔄 Check Confirmation</button>
        </div>
        <div id="btcPledgeDone" style="display:none;margin-top:12px">
          <p style="color:var(--muted);font-size:.85rem">✅ BTC confirmed! Set a PIN to create your V1 wallet — we'll generate your Recovery Kit and encrypted PDF contract with LSB steganography.</p>
          <input type="password" id="btcPledgePin" class="input mt8" placeholder="New PIN (4-8 digits)" autocomplete="new-password">
          <input type="password" id="btcPledgePinConfirm" class="input mt8" placeholder="Confirm PIN" autocomplete="new-password">
          <button class="btn btn--primary mt8" id="btcPledgeCreateV1Btn">🔑 Create V1 Wallet</button>
        </div>
        <div id="btcPledgeErr" class="banner banner--error hidden"></div>
      </div>

      <!-- USDT/BNB Pledge tab (new wallet via USDT on BSC) -->
      <div id="paneUsdtPledge" class="card" style="display:none">
        <h2 style="font-size:1.1rem">💵 USDT Pledge (BNB Chain)</h2>
        <p style="color:var(--muted);font-size:.85rem">Register your BNB sending address, send USDT (BEP20) to the vault, then check payment. Once confirmed you'll get a V1 wallet, Recovery Kit, and PDF contract.</p>
        <div id="usdtPledgeStep1">
          <div style="background:#0d0a1a;border:1px solid #26A17B;border-radius:8px;padding:10px;font-size:.82rem;color:#26A17B;word-break:break-all;margin-bottom:10px" id="usdtPledgeVaultBox">Loading vault address…</div>
          <input type="text" id="usdtPledgeBnbAddr" class="input" placeholder="Your BNB sending address (0x...)" autocomplete="off">
          <button class="btn btn--primary mt8" id="usdtPledgeRegisterBtn">📋 Register Address</button>
        </div>
        <div id="usdtPledgePending" style="display:none;margin-top:12px">
          <div id="usdtPledgePendingInfo" style="background:#0d0a1a;border:1px solid #26A17B;border-radius:8px;padding:10px;font-size:.82rem;color:#26A17B;word-break:break-all;margin-bottom:10px"></div>
          <button class="btn btn--ghost" id="usdtPledgeCheckBtn">🔄 Check Payment</button>
        </div>
        <div id="usdtPledgeSetupV1" style="display:none;margin-top:12px">
          <p style="color:var(--muted);font-size:.85rem">✅ Payment confirmed! Set a PIN to create your V1 wallet — your Recovery Kit and PDF contract with LSB-embedded secret will be generated.</p>
          <input type="password" id="usdtPledgePin" class="input mt8" placeholder="New PIN (4-8 digits)" autocomplete="new-password">
          <input type="password" id="usdtPledgePinConfirm" class="input mt8" placeholder="Confirm PIN" autocomplete="new-password">
          <button class="btn btn--primary mt8" id="usdtPledgeCreateV1Btn">🔑 Create V1 Wallet</button>
        </div>
        <div id="usdtPledgeErr" class="banner banner--error hidden"></div>
      </div>

      <!-- Pledge Secret tab (HMAC/v0 wallet migration) -->
      <div id="panePledge" class="card" style="display:none">
        <h2 style="font-size:1.1rem">Pledge Wallet Migration</h2>
        <p style="color:var(--muted);font-size:.85rem">Enter the <strong>send secret</strong> from your original pledge. The system will find your address and create a V1 wallet.</p>
        <div id="pledgeStep1">
          <input type="password" id="pledgeSecret" class="input" placeholder="Pledge send secret / auth token" autocomplete="off">
          <button class="btn btn--primary mt8" id="pledgeLookupBtn">🔍 Find My Wallet</button>
        </div>
        <div id="pledgeStep2" style="display:none;margin-top:12px">
          <div id="pledgeInfo" style="background:#0d0a1a;border:1px solid var(--accent);border-radius:8px;padding:10px;font-size:.82rem;color:var(--accent);word-break:break-all;margin-bottom:10px"></div>
          <input type="password" id="pledgeMigratePin" class="input" placeholder="New PIN (4-8 digits)" autocomplete="new-password">
          <div style="display:flex;gap:8px;margin-top:8px">
            <button class="btn btn--primary" id="pledgeMigrateBtn" style="flex:2">✅ Migrate to V1</button>
            <button class="btn btn--ghost" id="pledgeBackBtn" style="flex:1">Back</button>
          </div>
        </div>
        <div id="pledgeErr" class="banner banner--error hidden"></div>
      </div>

      ${addingExtra ? '<button class="btn btn--ghost mt16" id="cancelBtn">Cancel</button>' : '<p class="mt24" style="color:var(--muted);font-size:.8rem;text-align:center">Your keys never leave this device.</p>'}
    </div>
  `);

  // Tab switching (Create / Kit / Pledge)
  function activateTab(name) {
    const panes = { create: 'paneCreate', kit: 'paneKit', btcpledge: 'paneBtcPledge', usdtpledge: 'paneUsdtPledge', pledge: 'panePledge' };
    const tabs  = { create: 'tabCreate',  kit: 'tabKit',  btcpledge: 'tabBtcPledge',  usdtpledge: 'tabUsdtPledge' };
    for (const k of Object.keys(panes)) {
      document.getElementById(panes[k]).style.display = (k === name) ? '' : 'none';
    }
    for (const k of Object.keys(tabs)) {
      document.getElementById(tabs[k]).style.background = (k === name) ? 'var(--accent)' : '';
      document.getElementById(tabs[k]).style.color = (k === name) ? '#fff' : '';
    }
  }
  document.getElementById('tabCreate').addEventListener('click', () => activateTab('create'));
  document.getElementById('tabKit').addEventListener('click', () => activateTab('kit'));
  document.getElementById('tabBtcPledge').addEventListener('click', () => { activateTab('btcpledge'); loadBtcPledgeVault(); });
  document.getElementById('tabUsdtPledge').addEventListener('click', () => { activateTab('usdtpledge'); loadUsdtPledgeVault(); });
  document.getElementById('showPledgeSecretBtn').addEventListener('click', () => activateTab('pledge'));

  // ── Create New Wallet ──
  let generatedKeypair = null;
  document.getElementById('generateWalletBtn').addEventListener('click', async () => {
    const btn = document.getElementById('generateWalletBtn');
    const errEl = document.getElementById('createErr');
    errEl.classList.add('hidden');
    btn.disabled = true; btn.textContent = 'Generating…';
    try {
      generatedKeypair = await generateThrKeypair();
      document.getElementById('createAddrBox').innerHTML =
        '✅ New address:<br><b>' + generatedKeypair.address + '</b>';
      document.getElementById('createStep1').style.display = 'none';
      document.getElementById('createStep2').style.display = '';
    } catch (e) {
      errEl.textContent = 'Could not generate wallet: ' + e.message;
      errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false; btn.textContent = '⚡ Generate New Wallet';
    }
  });

  document.getElementById('createConfirmBtn').addEventListener('click', async () => {
    const errEl = document.getElementById('createErr');
    errEl.classList.add('hidden');
    if (!generatedKeypair) { errEl.textContent = 'Generate a wallet first'; errEl.classList.remove('hidden'); return; }
    const pin = document.getElementById('createPin')?.value?.trim();
    const pinConfirm = document.getElementById('createPinConfirm')?.value?.trim();
    const label = document.getElementById('createLabel')?.value?.trim();
    if (!pin || pin.length < 4) { errEl.textContent = 'PIN must be 4-8 digits'; errEl.classList.remove('hidden'); return; }
    if (pin !== pinConfirm) { errEl.textContent = 'PINs do not match'; errEl.classList.remove('hidden'); return; }

    const btn = document.getElementById('createConfirmBtn');
    btn.disabled = true; btn.textContent = 'Creating…';
    try {
      const { address, privHex, pubHex } = generatedKeypair;
      const encrypted_private_key_backup = await encryptBlob(privHex, pin);
      const kit = {
        version: 'wallet-v1-recovery-kit',
        canonical_v1_address: address,
        public_key: pubHex,
        encrypted_private_key_backup,
        created_at: new Date().toISOString(),
      };

      upsertAccount(address, kit, label || shortAddr(address));
      setActiveAddr(address);
      unlocked.set(address, { privHex });

      // Auto-download Recovery Kit so the user has an offline backup immediately
      const blob = new Blob([JSON.stringify(kit, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `thr-recovery-kit-${address.slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(a.href);

      // Offer Face ID / passkey setup now that the wallet is unlocked in-memory
      await promptFaceID(address, privHex);
    } catch (e) {
      btn.disabled = false; btn.textContent = '✅ Create Wallet';
      errEl.textContent = 'Could not create wallet: ' + e.message;
      errEl.classList.remove('hidden');
    }
  });

  // ── BTC Pledge ──
  let btcPledgeSecret = null;
  let btcPledgeBtcAddr = null;
  async function loadBtcPledgeVault() {
    const box = document.getElementById('btcPledgeVaultBox');
    if (!box || box.dataset.loaded) return;
    try {
      const r = await fetch(`${API_WRITE}/api/pledge/quote`);
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok !== false) {
        box.innerHTML = `Send <b>${d.required_btc ?? '0.00001'} BTC</b> to:<br>${d.vault_address || '—'}`;
        box.dataset.loaded = '1';
      } else {
        box.textContent = 'Could not load vault address.';
      }
    } catch (e) {
      box.textContent = 'Network error loading vault address.';
    }
  }

  document.getElementById('btcPledgeSubmitBtn').addEventListener('click', async () => {
    const btcAddr = document.getElementById('btcPledgeAddr')?.value?.trim();
    const pledgeText = document.getElementById('btcPledgeText')?.value?.trim();
    const errEl = document.getElementById('btcPledgeErr');
    errEl.classList.add('hidden');
    if (!btcAddr) { errEl.textContent = 'Enter your sending BTC address'; errEl.classList.remove('hidden'); return; }
    const btn = document.getElementById('btcPledgeSubmitBtn');
    btn.disabled = true; btn.textContent = 'Submitting…';
    try {
      const r = await fetch(`${API_WRITE}/api/pledge`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ btc_address: btcAddr, pledge_text: pledgeText || 'I pledge to the Thronos Network' })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        errEl.textContent = 'Pledge failed: ' + (d.error || 'make sure you already sent BTC to the vault address above');
        errEl.classList.remove('hidden'); return;
      }
      btcPledgeBtcAddr = btcAddr;
      document.getElementById('btcPledgeInfo').innerHTML = '⏳ THR Address (awaiting BTC confirmation):<br><b>' + (d.thr_address || '—') + '</b>';
      document.getElementById('btcPledgeStep1').style.display = 'none';
      document.getElementById('btcPledgeStep2').style.display = '';
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false; btn.textContent = '📤 Submit Pledge';
    }
  });

  document.getElementById('btcPledgeCheckBtn').addEventListener('click', async () => {
    const errEl = document.getElementById('btcPledgeErr');
    errEl.classList.add('hidden');
    if (!btcPledgeBtcAddr) return;
    const btn = document.getElementById('btcPledgeCheckBtn');
    btn.disabled = true; btn.textContent = 'Checking…';
    try {
      const r = await fetch(`${API_WRITE}/api/pledge/status?btc=${encodeURIComponent(btcPledgeBtcAddr)}`);
      const d = await r.json().catch(() => ({}));
      if (d.ok && d.status === 'verified' && d.send_secret) {
        btcPledgeSecret = d.send_secret;
        document.getElementById('btcPledgeInfo').innerHTML = '✅ BTC Confirmed! THR Address:<br><b>' + (d.thr_address || '—') + '</b>';
        document.getElementById('btcPledgeStep2').style.display = 'none';
        document.getElementById('btcPledgeDone').style.display = '';
      } else if (d.ok && d.status === 'verified' && !d.send_secret) {
        errEl.textContent = 'Payment verified but secret not available — contact support';
        errEl.classList.remove('hidden');
      } else {
        errEl.textContent = 'BTC payment not confirmed yet. The watcher checks every few minutes.';
        errEl.classList.remove('hidden');
      }
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false; btn.textContent = '🔄 Check Confirmation';
    }
  });

  document.getElementById('btcPledgeCreateV1Btn').addEventListener('click', async () => {
    const pin = document.getElementById('btcPledgePin')?.value?.trim();
    const pin2 = document.getElementById('btcPledgePinConfirm')?.value?.trim();
    const errEl = document.getElementById('btcPledgeErr');
    errEl.classList.add('hidden');
    if (!pin || pin.length < 4) { errEl.textContent = 'PIN must be 4-8 digits'; errEl.classList.remove('hidden'); return; }
    if (pin !== pin2) { errEl.textContent = 'PINs do not match'; errEl.classList.remove('hidden'); return; }
    if (!btcPledgeSecret) { errEl.textContent = 'No pledge secret — submit your pledge first'; errEl.classList.remove('hidden'); return; }
    const btn = document.getElementById('btcPledgeCreateV1Btn');
    btn.disabled = true; btn.textContent = 'Creating…';
    try {
      const r = await fetch(`${API_WRITE}/api/wallet/v1/pledge-migrate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ send_secret: btcPledgeSecret, pin })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        errEl.textContent = 'V1 creation failed: ' + (d.error || d.detail || 'unknown');
        errEl.classList.remove('hidden'); return;
      }
      const canonical = d.canonical_v1_address;
      const kitObj = d.recovery_kit ? (() => { try { return JSON.parse(d.recovery_kit); } catch { return { canonical_v1_address: canonical }; } })() : { canonical_v1_address: canonical };
      upsertAccount(canonical, kitObj, shortAddr(canonical), btcPledgeSecret);
      setActiveAddr(canonical);
      let migratedPrivHex = null;
      try {
        const encBlob = kitObj.encrypted_private_key_backup ?? kitObj.wallet_v1_encrypted_priv ?? kitObj.encrypted_private_key ?? kitObj.enc_key;
        if (encBlob) migratedPrivHex = await decryptBlob(encBlob, pin);
      } catch {}
      if (migratedPrivHex) unlocked.set(canonical, { privHex: migratedPrivHex });
      if (d.recovery_kit) {
        const blob = new Blob([d.recovery_kit], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `thr-recovery-kit-${canonical.slice(0, 10)}.json`;
        a.click();
        URL.revokeObjectURL(a.href);
      }
      if (d.pdf_url) {
        const pdfMsg = document.createElement('div');
        pdfMsg.style.cssText = 'margin:8px 0;padding:8px;background:#0d0a1a;border:1px solid var(--accent);border-radius:6px;font-size:.82rem;text-align:center';
        pdfMsg.innerHTML = `📄 <a href="${API_WRITE}${d.pdf_url}" target="_blank" style="color:var(--accent)">Download PDF Contract (LSB steganography)</a>`;
        document.getElementById('btcPledgeErr')?.parentNode?.insertBefore(pdfMsg, document.getElementById('btcPledgeErr'));
      }
      await promptFaceID(canonical, migratedPrivHex);
      showWallet();
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally { btn.disabled = false; btn.textContent = '🔑 Create V1 Wallet'; }
  });

  // ── USDT / BNB Pledge (new wallet via USDT on BSC) ──
  let usdtPledgeSecret = null;
  let usdtPledgeBnbAddr = null;
  async function loadUsdtPledgeVault() {
    const box = document.getElementById('usdtPledgeVaultBox');
    if (!box || box.dataset.loaded) return;
    try {
      const r = await fetch(`${API_WRITE}/api/pledge/bnb/quote`);
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok !== false) {
        box.innerHTML = `Send <b>min ${d.min_usdt ?? 10} USDT</b> (BEP20) to:<br><span style="word-break:break-all">${d.vault_address || '—'}</span><br><small style="color:var(--muted)">Rate: 1 USDT ≈ ${d.usdt_thr_rate ?? 100} THR</small>`;
        box.dataset.loaded = '1';
      } else {
        box.textContent = 'Vault not configured yet.';
      }
    } catch (e) {
      box.textContent = 'Network error loading vault.';
    }
  }

  document.getElementById('usdtPledgeRegisterBtn').addEventListener('click', async () => {
    const bnbAddr = document.getElementById('usdtPledgeBnbAddr')?.value?.trim();
    const errEl = document.getElementById('usdtPledgeErr');
    errEl.classList.add('hidden');
    if (!bnbAddr || !/^0x[a-fA-F0-9]{40}$/.test(bnbAddr)) {
      errEl.textContent = 'Enter a valid BNB address (0x...)'; errEl.classList.remove('hidden'); return;
    }
    const btn = document.getElementById('usdtPledgeRegisterBtn');
    btn.disabled = true; btn.textContent = 'Registering…';
    try {
      const r = await fetch(`${API_WRITE}/api/pledge/bnb/register`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ bnb_address: bnbAddr })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        errEl.textContent = 'Registration failed: ' + (d.error || 'unknown');
        errEl.classList.remove('hidden'); return;
      }
      usdtPledgeBnbAddr = bnbAddr;
      document.getElementById('usdtPledgePendingInfo').innerHTML =
        '⏳ THR Address (awaiting USDT payment):<br><b>' + (d.thr_address || '—') + '</b><br>' +
        '<small style="color:var(--muted)">Send USDT from <b>' + bnbAddr.slice(0,10) + '…</b> to the vault above, then click Check Payment.</small>';
      document.getElementById('usdtPledgeStep1').style.display = 'none';
      document.getElementById('usdtPledgePending').style.display = '';
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally { btn.disabled = false; btn.textContent = '📋 Register Address'; }
  });

  document.getElementById('usdtPledgeCheckBtn').addEventListener('click', async () => {
    const errEl = document.getElementById('usdtPledgeErr');
    errEl.classList.add('hidden');
    if (!usdtPledgeBnbAddr) return;
    const btn = document.getElementById('usdtPledgeCheckBtn');
    btn.disabled = true; btn.textContent = 'Checking…';
    try {
      const r = await fetch(`${API_WRITE}/api/pledge/bnb/status?bnb=${encodeURIComponent(usdtPledgeBnbAddr)}`);
      const d = await r.json().catch(() => ({}));
      if (d.ok && d.status === 'verified' && d.send_secret) {
        usdtPledgeSecret = d.send_secret;
        document.getElementById('usdtPledgePending').style.display = 'none';
        document.getElementById('usdtPledgeSetupV1').style.display = '';
      } else if (d.ok && d.status === 'verified' && !d.send_secret) {
        errEl.textContent = 'Payment verified but secret not available — contact support';
        errEl.classList.remove('hidden');
      } else {
        errEl.textContent = 'USDT payment not confirmed yet. Send USDT from your registered address, then try again in a few minutes.';
        errEl.classList.remove('hidden');
      }
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally { btn.disabled = false; btn.textContent = '🔄 Check Payment'; }
  });

  document.getElementById('usdtPledgeCreateV1Btn').addEventListener('click', async () => {
    const pin = document.getElementById('usdtPledgePin')?.value?.trim();
    const pin2 = document.getElementById('usdtPledgePinConfirm')?.value?.trim();
    const errEl = document.getElementById('usdtPledgeErr');
    errEl.classList.add('hidden');
    if (!pin || pin.length < 4) { errEl.textContent = 'PIN must be 4-8 digits'; errEl.classList.remove('hidden'); return; }
    if (pin !== pin2) { errEl.textContent = 'PINs do not match'; errEl.classList.remove('hidden'); return; }
    if (!usdtPledgeSecret) { errEl.textContent = 'No pledge secret — check payment status first'; errEl.classList.remove('hidden'); return; }
    const btn = document.getElementById('usdtPledgeCreateV1Btn');
    btn.disabled = true; btn.textContent = 'Creating…';
    try {
      const r = await fetch(`${API_WRITE}/api/wallet/v1/pledge-migrate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ send_secret: usdtPledgeSecret, pin })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        errEl.textContent = 'V1 creation failed: ' + (d.error || d.detail || 'unknown');
        errEl.classList.remove('hidden'); return;
      }
      const canonical = d.canonical_v1_address;
      const kitObj = d.recovery_kit ? (() => { try { return JSON.parse(d.recovery_kit); } catch { return { canonical_v1_address: canonical }; } })() : { canonical_v1_address: canonical };
      upsertAccount(canonical, kitObj, shortAddr(canonical), usdtPledgeSecret);
      setActiveAddr(canonical);
      let migratedPrivHex = null;
      try {
        const encBlob = kitObj.encrypted_private_key_backup ?? kitObj.wallet_v1_encrypted_priv ?? kitObj.encrypted_private_key ?? kitObj.enc_key;
        if (encBlob) migratedPrivHex = await decryptBlob(encBlob, pin);
      } catch {}
      if (migratedPrivHex) unlocked.set(canonical, { privHex: migratedPrivHex });
      if (d.recovery_kit) {
        const blob = new Blob([d.recovery_kit], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `thr-recovery-kit-${canonical.slice(0, 10)}.json`;
        a.click();
        URL.revokeObjectURL(a.href);
      }
      if (d.pdf_url) {
        const pdfMsg = document.createElement('div');
        pdfMsg.style.cssText = 'margin:8px 0;padding:8px;background:#0d0a1a;border:1px solid var(--accent);border-radius:6px;font-size:.82rem;text-align:center';
        pdfMsg.innerHTML = `📄 <a href="${API_WRITE}${d.pdf_url}" target="_blank" style="color:var(--accent)">Download PDF Contract (LSB steganography)</a>`;
        document.getElementById('usdtPledgeErr')?.parentNode?.insertBefore(pdfMsg, document.getElementById('usdtPledgeErr'));
      }
      await promptFaceID(canonical, migratedPrivHex);
      showWallet();
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally { btn.disabled = false; btn.textContent = '🔑 Create V1 Wallet'; }
  });

  // Pledge lookup
  let pledgeFoundAddr = null;
  document.getElementById('pledgeLookupBtn').addEventListener('click', async () => {
    const secret = document.getElementById('pledgeSecret')?.value?.trim();
    const errEl = document.getElementById('pledgeErr');
    errEl.classList.add('hidden');
    if (!secret) { errEl.textContent = 'Enter your send secret first'; errEl.classList.remove('hidden'); return; }
    const btn = document.getElementById('pledgeLookupBtn');
    btn.disabled = true; btn.textContent = 'Searching…';
    try {
      const r = await fetch(`${API_WRITE}/api/wallet/v1/pledge-lookup`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ send_secret: secret })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        errEl.textContent = d.error === 'pledge_not_found' ? 'No pledge found. Check your send secret.' : ('Error: ' + (d.error || 'lookup failed'));
        errEl.classList.remove('hidden'); return;
      }
      pledgeFoundAddr = d.thr_address;
      document.getElementById('pledgeInfo').innerHTML =
        '✅ Found:<br><b>' + (d.thr_address || '—') + '</b>' +
        (d.btc_address ? '<br><small style="color:var(--muted)">BTC: ' + d.btc_address + '</small>' : '');
      document.getElementById('pledgeStep1').style.display = 'none';
      document.getElementById('pledgeStep2').style.display = '';
    } catch(e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally { btn.disabled = false; btn.textContent = '🔍 Find My Wallet'; }
  });

  document.getElementById('pledgeBackBtn')?.addEventListener('click', () => {
    pledgeFoundAddr = null;
    document.getElementById('pledgeStep1').style.display = '';
    document.getElementById('pledgeStep2').style.display = 'none';
    document.getElementById('pledgeErr').classList.add('hidden');
  });

  document.getElementById('pledgeMigrateBtn').addEventListener('click', async () => {
    const secret = document.getElementById('pledgeSecret')?.value?.trim();
    const pin = document.getElementById('pledgeMigratePin')?.value?.trim();
    const errEl = document.getElementById('pledgeErr');
    errEl.classList.add('hidden');
    if (!pin || pin.length < 4) { errEl.textContent = 'PIN must be 4-8 digits'; errEl.classList.remove('hidden'); return; }
    const btn = document.getElementById('pledgeMigrateBtn');
    btn.disabled = true; btn.textContent = 'Migrating…';
    try {
      const r = await fetch(`${API_WRITE}/api/wallet/v1/pledge-migrate`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ send_secret: secret, pin })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        errEl.textContent = 'Migration failed: ' + (d.error || d.detail || 'unknown');
        errEl.classList.remove('hidden'); return;
      }
      const canonical = d.canonical_v1_address;

      // Store account — save send_secret so old/migration users can use cross-chain pools
      const kitObj = d.recovery_kit ? (() => { try { return JSON.parse(d.recovery_kit); } catch { return { canonical_v1_address: canonical }; } })() : { canonical_v1_address: canonical };
      upsertAccount(canonical, kitObj, shortAddr(canonical), secret);
      setActiveAddr(canonical);

      // Decrypt with the PIN just set so Face ID enrollment below has the real key
      let migratedPrivHex = null;
      try {
        const encBlob = kitObj.encrypted_private_key_backup ?? kitObj.wallet_v1_encrypted_priv ?? kitObj.encrypted_private_key ?? kitObj.enc_key;
        if (encBlob) migratedPrivHex = await decryptBlob(encBlob, pin);
      } catch {}
      if (migratedPrivHex) unlocked.set(canonical, { privHex: migratedPrivHex });

      // Auto-download Recovery Kit if server generated it
      if (d.recovery_kit) {
        const blob = new Blob([d.recovery_kit], { type: 'application/json' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = `thr-recovery-kit-${canonical.slice(0,10)}.json`;
        a.click();
        URL.revokeObjectURL(a.href);
      }

      // Show PDF link if available
      if (d.pdf_url) {
        const pdfMsg = document.createElement('div');
        pdfMsg.style.cssText = 'margin:8px 0;padding:8px;background:#0d0a1a;border:1px solid var(--accent);border-radius:6px;font-size:.82rem;text-align:center';
        pdfMsg.innerHTML = `📄 <a href="${API_WRITE}${d.pdf_url}" target="_blank" style="color:var(--accent)">Download Pledge Contract PDF (LSB)</a>`;
        document.getElementById('pledgeErr')?.parentNode?.insertBefore(pdfMsg, document.getElementById('pledgeErr'));
      }

      // Offer Face ID / fingerprint
      await promptFaceID(canonical, migratedPrivHex);
      showWallet();
    } catch(e) {
      errEl.textContent = 'Network error: ' + e.message; errEl.classList.remove('hidden');
    } finally { btn.disabled = false; btn.textContent = '✅ Migrate to V1'; }
  });

  document.getElementById('cancelBtn')?.addEventListener('click', () => {
    const addr = getActiveAddr();
    if (addr && unlocked.has(addr)) showWallet(); else showUnlock();
  });

  let kitData = null;

  document.getElementById('pickFile').addEventListener('click', () => {
    const inp = document.createElement('input');
    inp.type = 'file'; inp.accept = '.json,application/json,text/json';
    inp.addEventListener('change', async e => {
      const file = e.target.files[0]; if (!file) return;
      try {
        kitData = JSON.parse(await readFile(file));
        document.getElementById('filePill').textContent = `✓  ${file.name}`;
        document.getElementById('filePill').classList.remove('hidden');
        document.getElementById('labelRow').classList.remove('hidden');
        document.getElementById('labelRow').style.display = 'flex';
        document.getElementById('pinSection').classList.remove('hidden');
        document.getElementById('pinSection').style.display = 'flex';
        setError(null);
      } catch { setError('Invalid JSON file — make sure it is a valid Recovery Kit'); }
    });
    inp.click();
  });

  root.addEventListener('click', async e => {
    if (e.target.id !== 'importBtn') return;
    if (!kitData) { setError('Select a Recovery Kit file first'); return; }
    const pin = document.getElementById('pin')?.value?.trim();
    if (!pin) { setError('Enter your PIN'); return; }
    const label = document.getElementById('label')?.value?.trim();

    const btn = e.target; btn.disabled = true; btn.textContent = 'Unlocking…';

    try {
      const encBlob = kitData.encrypted_private_key_backup ?? kitData.wallet_v1_encrypted_priv ?? kitData.encrypted_private_key ?? kitData.enc_key;
      if (!encBlob) throw new Error('No encrypted key found in this Recovery Kit');

      let privHex;
      try { privHex = await decryptBlob(encBlob, pin); }
      catch { throw new Error('Wrong PIN — check your PIN and try again'); }

      const address = (kitData.canonical_v1_address ?? kitData.address ?? '').trim().toUpperCase();
      if (!address || !/^THR[A-F0-9]{40}$/.test(address)) throw new Error('Invalid THR address in Recovery Kit');

      upsertAccount(address, kitData, label || shortAddr(address));
      setActiveAddr(address);
      unlocked.set(address, { privHex });

      await promptFaceID(address, privHex);
    } catch (err) {
      btn.disabled = false; btn.textContent = 'Unlock';
      setError(err.message || 'Import failed');
    }
  });
}

// ─── Face ID enrollment ───────────────────────────────────────────────────────

async function promptFaceID(address, privHex) {
  if (!(await webauthnAvailable())) { await showWallet(); return; }

  render(`
    <div class="screen screen--center">
      <div class="faceid-hero">⬡</div>
      <h2 style="font-size:1.3rem">Enable Face ID?</h2>
      <p style="color:var(--muted);max-width:300px">Unlock this account instantly without entering your PIN.</p>
      <button class="btn btn--faceid" id="enableFID">
        ${fidSvg()} Enable Face ID
      </button>
      <button class="btn btn--ghost" id="skipFID">Skip for now</button>
      <div id="err" class="banner banner--error hidden"></div>
    </div>
  `);

  document.getElementById('enableFID').addEventListener('click', async () => {
    const btn = document.getElementById('enableFID');
    btn.disabled = true; btn.textContent = 'Registering…';
    try {
      const cred = await registerWebAuthn(address);
      const credIdHex = bytesToHex(new Uint8Array(cred.rawId));
      const prfFirst = cred.getClientExtensionResults()?.prf?.results?.first;

      if (prfFirst) {
        const envelope = await encryptWithKey(new Uint8Array(prfFirst), privHex);
        LS.setObj(`thr_fid_${address}`, { credId: credIdHex, mode: 'prf' });
        LS.setObj(`thr_env_${address}`, envelope);
      } else {
        const envelope = await wrapForSession(address, privHex);
        LS.setObj(`thr_fid_${address}`, { credId: credIdHex, mode: 'session' });
        LS.setObj(`thr_env_${address}`, envelope);
      }
    } catch (err) {
      if (err.name !== 'NotAllowedError') console.warn('WebAuthn registration:', err);
    }
    await showWallet();
  });

  document.getElementById('skipFID').addEventListener('click', () => showWallet());
}

function showFaceIdSetup(addr) {
  const { privHex } = unlocked.get(addr) || {};
  if (privHex) { promptFaceID(addr, privHex); return; }
  showUnlock();
}

function fidSvg() {
  return `<svg class="faceid-symbol" viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="1.8">
    <rect x="1" y="1" width="8" height="8" rx="2"/><rect x="19" y="1" width="8" height="8" rx="2"/>
    <rect x="1" y="19" width="8" height="8" rx="2"/><rect x="19" y="19" width="8" height="8" rx="2"/>
    <circle cx="14" cy="11" r="2"/><path d="M10 17c0-2.2 1.8-4 4-4s4 1.8 4 4"/>
  </svg>`;
}

// ─── Unlock screen ────────────────────────────────────────────────────────────

async function showUnlock() {
  const address = getActiveAddr();
  if (!address) { showImport(); return; }

  // Auto-unlock via session key
  const fid = LS.getObj(`thr_fid_${address}`);
  const env = LS.getObj(`thr_env_${address}`);
  if (fid?.mode === 'session' && env) {
    try {
      const privHex = await unwrapFromSession(address, env);
      unlocked.set(address, { privHex });
      await showWallet(); return;
    } catch {}
  }

  const hasFid = !!(fid?.credId);
  const short = shortAddr(address);
  const accs = getAccounts();

  render(`
    <div class="screen screen--center">
      <div class="logo thr-brand thr-brand--unlock" style="margin-top:0">${THR_COIN_MARK}</div>
      <p style="color:var(--muted);font-size:.88rem">${short}</p>
      ${accs.length > 1 ? `<button class="btn btn--ghost" id="switchAccBtn" style="font-size:.82rem;padding:8px 16px">Switch account ↓</button>` : ''}
      ${hasFid ? `<button class="btn btn--faceid" id="fidBtn">${fidSvg()} Unlock with Face ID</button><div class="divider">or</div>` : ''}
      <div style="width:100%;display:flex;flex-direction:column;gap:12px">
        <input type="password" id="pinInput" class="input" placeholder="Enter PIN" autocomplete="current-password">
        <button class="btn btn--primary" id="pinBtn">Unlock with PIN</button>
      </div>
      <button class="btn btn--ghost mt8" id="resetBtn" style="font-size:.82rem">Import a different wallet</button>
      <div id="err" class="banner banner--error hidden"></div>
    </div>
  `);

  document.getElementById('fidBtn')?.addEventListener('click', () => unlockFaceID(address));
  document.getElementById('pinBtn').addEventListener('click', () => {
    const pin = document.getElementById('pinInput')?.value?.trim();
    if (pin) unlockPin(address, pin); else setError('Enter your PIN');
  });
  document.getElementById('pinInput').addEventListener('keydown', e => { if (e.key === 'Enter') document.getElementById('pinBtn').click(); });
  document.getElementById('switchAccBtn')?.addEventListener('click', showAccountPicker);
  document.getElementById('resetBtn').addEventListener('click', () => {
    if (confirm('Remove this wallet from this device?')) { removeAccount(address); boot(); }
  });

  if (hasFid && fid.mode === 'prf') setTimeout(() => unlockFaceID(address), 400);
}

async function unlockFaceID(address) {
  const fid = LS.getObj(`thr_fid_${address}`);
  const env = LS.getObj(`thr_env_${address}`);
  const btn = document.getElementById('fidBtn');
  if (btn) btn.disabled = true;
  try {
    const assertion = await assertWebAuthn(fid.credId);
    if (fid.mode === 'prf') {
      const prf = assertion.getClientExtensionResults()?.prf?.results?.first;
      if (!prf) throw new Error('Face ID key derivation unavailable — use PIN');
      const privHex = await decryptWithKey(new Uint8Array(prf), env);
      unlocked.set(address, { privHex });
    } else {
      const privHex = await unwrapFromSession(address, env);
      unlocked.set(address, { privHex });
    }
    await showWallet();
  } catch (err) {
    if (btn) btn.disabled = false;
    setError(err.name === 'NotAllowedError' ? 'Face ID cancelled' : err.message || 'Face ID failed — use PIN');
  }
}

async function unlockPin(address, pin) {
  const acc = getAccount(address);
  if (!acc) { setError('Account not found'); return; }
  const btn = document.getElementById('pinBtn');
  if (btn) { btn.disabled = true; btn.textContent = 'Unlocking…'; }
  try {
    const kit = typeof acc.kit === 'string' ? JSON.parse(acc.kit) : acc.kit;
    const encBlob = kit.encrypted_private_key_backup ?? kit.wallet_v1_encrypted_priv ?? kit.encrypted_private_key ?? kit.enc_key;
    let privHex;
    try { privHex = await decryptBlob(encBlob, pin); }
    catch { throw new Error('Wrong PIN — check your PIN and try again'); }
    unlocked.set(address, { privHex });
    // Refresh session key if in session mode
    const fid = LS.getObj(`thr_fid_${address}`);
    if (fid?.mode === 'session' && fid.credId) {
      const envelope = await wrapForSession(address, privHex);
      LS.setObj(`thr_env_${address}`, envelope);
    }
    // Offer Face ID on first PIN unlock if not yet enrolled
    if (!fid?.credId && await webauthnAvailable()) {
      await promptFaceID(address, privHex);
    } else {
      await showWallet();
    }
  } catch (err) {
    if (btn) { btn.disabled = false; btn.textContent = 'Unlock with PIN'; }
    setError(err.message);
  }
}

// ─── Account picker ───────────────────────────────────────────────────────────

function showAccountPicker() {
  const accs = getAccounts();
  const active = getActiveAddr();

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">Accounts</span>
        <button class="btn--icon" id="addBtn" title="Add account">＋</button>
      </div>
      <div id="accList" style="margin-top:8px;display:flex;flex-direction:column;gap:10px">
        ${accs.map(acc => `
          <div class="acc-card ${acc.address === active ? 'acc-card--active' : ''}" data-addr="${acc.address}">
            <div class="acc-card__info">
              <div class="acc-card__label">${acc.label || shortAddr(acc.address)}</div>
              <div class="acc-card__addr">${shortAddr(acc.address)}</div>
              ${unlocked.has(acc.address) ? '<span class="acc-badge">Unlocked</span>' : ''}
            </div>
            <button class="btn--icon acc-card__del" data-addr="${acc.address}" title="Remove">✕</button>
          </div>
        `).join('')}
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', () => {
    const addr = getActiveAddr();
    if (addr && unlocked.has(addr)) showWallet(); else showUnlock();
  });

  document.getElementById('addBtn').addEventListener('click', () => showImport(true));

  document.getElementById('accList').addEventListener('click', async e => {
    if (e.target.classList.contains('acc-card__del')) {
      const addr = e.target.dataset.addr;
      if (confirm(`Remove account ${shortAddr(addr)} from this device?`)) {
        removeAccount(addr);
        unlocked.delete(addr);
        showAccountPicker();
      }
      return;
    }
    const card = e.target.closest('.acc-card');
    if (!card) return;
    const addr = card.dataset.addr;
    setActiveAddr(addr);
    if (unlocked.has(addr)) { await showWallet(); }
    else { await showUnlock(); }
  });
}

// ─── Main wallet screen ───────────────────────────────────────────────────────

const HOME_NETWORKS = [
  { id: 'thronos',  icon: '⬡',  label: 'Thronos' },
  { id: 'bitcoin',  icon: '₿',  label: 'Bitcoin' },
  { id: 'ethereum', icon: 'Ξ',  label: 'Ethereum' },
  { id: 'bnb',      icon: '🔶', label: 'BNB Chain' },
  { id: 'arbitrum', icon: '🔵', label: 'Arbitrum' },
  { id: 'base',     icon: '⬛', label: 'Base' },
];

// Wallet-local token marks with a small network badge; no third-party image requests.
function _renderCrossChainAssetMark(sym, color, network) {
  const token = String(sym || '?').toUpperCase();
  let mark = '';
  if (token === 'USDC') {
    mark = '<circle cx="20" cy="20" r="17" fill="#2775ca"/><circle cx="20" cy="20" r="12" fill="none" stroke="#fff" stroke-width="2"/><text x="20" y="26" text-anchor="middle" font-size="17" font-weight="700" fill="#fff">$</text>';
  } else if (token === 'USDT') {
    mark = '<circle cx="20" cy="20" r="17" fill="#26a17b"/><path d="M8 10H32M20 10V31M12 16C14 19 26 19 28 16" fill="none" stroke="#fff" stroke-width="2.5" stroke-linecap="round"/>';
  } else if (token === 'BNB') {
    mark = '<circle cx="20" cy="20" r="17" fill="#f3ba2f"/><path d="M20 5L25 10L20 15L15 10ZM10 15L15 20L10 25L5 20ZM30 15L35 20L30 25L25 20ZM20 25L25 30L20 35L15 30ZM20 16L24 20L20 24L16 20Z" fill="#fff"/>';
  } else if (token === 'ETH') {
    mark = '<circle cx="20" cy="20" r="17" fill="#627eea"/><path d="M20 4L10 21L20 26L30 21ZM20 28L10 23L20 36L30 23Z" fill="#fff" fill-opacity=".95"/>';
  } else if (token === 'BTC') {
    mark = '<circle cx="20" cy="20" r="17" fill="#f7931a"/><text x="20" y="26" text-anchor="middle" font-size="18" font-weight="700" fill="#fff">₿</text>';
  } else {
    mark = '<circle cx="20" cy="20" r="17" fill="' + color + '"/><text x="20" y="25" text-anchor="middle" font-size="14" font-weight="700" fill="#fff">' + escHtml(token.slice(0, 1)) + '</text>';
  }
  const net = ({ bnb: 'BNB', arbitrum: 'ARB', base: 'BASE', ethereum: 'ETH', bitcoin: 'BTC' })[String(network || '').toLowerCase()] || '';
  const badgeColor = net === 'ARB' ? '#28a0f0' : net === 'BASE' ? '#0052ff' : net === 'BNB' ? '#f3ba2f' : '#64748b';
  const badge = net ? '<span style="position:absolute;right:-5px;bottom:-3px;min-width:20px;height:14px;padding:0 2px;border-radius:5px;background:' + badgeColor + ';border:1px solid #0d0b18;display:flex;align-items:center;justify-content:center;color:#fff;font-size:7px;font-weight:800;letter-spacing:-.2px">' + net + '</span>' : '';
  return '<span style="position:relative;width:36px;height:36px;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0;margin-right:1px"><svg width="34" height="34" viewBox="0 0 40 40" aria-hidden="true">' + mark + '</svg>' + badge + '</span>';
}

// evmMeta: { network, sym, addr } — if set the row becomes tappable for EVM actions
function _renderHomeAssetRow(icon, label, sym, val, color, addr, evmMeta) {
  const fmt = v => {
    if (v == null) return '—';
    const n = Number(v);
    if (n === 0) return '0';
    if (n >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 2 });
    if (n >= 1)    return n.toFixed(4);
    if (n >= 0.0001) return n.toFixed(6);
    return n.toFixed(8);
  };
  const tapClass = evmMeta ? ' class="pwa-evm-row"' : '';
  const tapData  = evmMeta
    ? ` data-evm-net="${evmMeta.network}" data-evm-sym="${escHtml(evmMeta.sym)}" data-evm-addr="${escHtml(evmMeta.addr)}"`
    : '';
  const tapStyle = evmMeta ? ';cursor:pointer' : '';
  const rowNetwork = evmMeta?.network || (/BNB/i.test(label) ? 'bnb' : /Arbitrum/i.test(label) ? 'arbitrum' : /Base/i.test(label) ? 'base' : /Bitcoin/i.test(label) ? 'bitcoin' : /Ethereum/i.test(label) ? 'ethereum' : '');
  const assetMark = _renderCrossChainAssetMark(sym, color, rowNetwork);
  return `<div${tapClass}${tapData} style="display:flex;align-items:center;gap:10px;padding:9px 0;border-bottom:1px solid #ffffff10${tapStyle}">
    ${assetMark}
    <div style="flex:1;min-width:0">
      <div style="font-size:.88rem;font-weight:600;color:#fff">${escHtml(label)} <span style="color:var(--muted);font-size:.75rem">${sym}</span></div>
      ${addr ? `<div style="font-size:.7rem;color:var(--muted);font-family:monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${addr.slice(0,10)}…${addr.slice(-5)}</div>` : ''}
      ${evmMeta ? `<div style="font-size:.68rem;color:#56ff9a;margin-top:1px">Tap to send / deposit ›</div>` : ''}
    </div>
    <div style="text-align:right;flex-shrink:0">
      <div style="font-size:.88rem;color:${val ? '#fff' : 'var(--muted)'}">${fmt(val)} ${sym}</div>
    </div>
  </div>`;
}

async function loadWalletReferralPanel() {
  if (_currentSurface !== 'earn-referrals') return;
  const panel = document.getElementById('walletReferralPanel');
  if (!panel) return;
  try {
    const [codeRes, statsRes] = await Promise.all([
      fetch(API_WRITE + '/api/earn/referral/code', { credentials: 'include' }).then(r => r.ok ? r.json() : null),
      fetch(API_WRITE + '/api/earn/referral/stats', { credentials: 'include' }).then(r => r.ok ? r.json() : null),
    ]);
    const code = codeRes?.ref_code;
    if (!code || !statsRes?.ok) throw new Error('referrals_unavailable');
    const inviteUrl = new URL('/earn?ref=' + encodeURIComponent(code), window.location.origin).href;
    const referrals = Array.isArray(statsRes.referrals) ? statsRes.referrals : [];
    panel.innerHTML = `<div style="background:#0d0a1a;border:1px solid #2a2050;border-radius:10px;padding:12px">
      <div style="font-weight:700">Invite friends to Earn</div>
      <div style="display:flex;gap:6px;margin-top:8px"><input id="walletReferralLink" class="input" readonly value="${escHtml(inviteUrl)}" style="flex:1;min-width:0;font-size:.72rem"><button id="walletReferralCopy" class="btn" type="button">Copy link</button></div>
      <p style="font-size:.76rem;color:var(--muted)">Level 1: ${Number(statsRes.referral_count || 0)} · Level 2: ${Number(statsRes.level2_count || 0)}</p>
      <div style="font-size:.78rem;font-weight:700;margin:12px 0">Your referrals</div>
      ${referrals.length ? referrals.map(ref => `<div style="padding:8px 0;border-top:1px solid #2a2050;font-size:.76rem">L${Number(ref.level) === 2 ? 2 : 1} · ${escHtml(ref.email_hint || 'Member')} · ${new Date(ref.created_at * 1000).toLocaleDateString()}</div>`).join('') : '<p style="font-size:.76rem;color:var(--muted)">No invited members yet.</p>'}
      <p style="font-size:.7rem;color:var(--muted)">Earn L1 1%, L2 1%. Eligible active Wallet loyalty L1 3%, L2 1%. Credits require verified cleared rewards and a funded referral ledger. Pool referrals are separate.</p>
    </div>`;
    document.getElementById('walletReferralCopy').addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(inviteUrl); } catch { document.getElementById('walletReferralLink')?.select(); }
    });
  } catch (_) { panel.textContent = 'Referral details are temporarily unavailable.'; }
}

function showEarnReferrals() {
  _currentSurface = 'earn-referrals';
  render(`<div class="screen"><div class="header"><button class="btn--icon" id="earnReferralBack" aria-label="Back to Earn">←</button><span class="logo--sm">Invite friends</span></div><section id="walletReferralPanel" aria-label="Earn referrals" style="margin-top:12px">Loading referrals…</section></div>`);
  document.getElementById('earnReferralBack').addEventListener('click', () => showEarn());
  loadWalletReferralPanel();
}

async function showWallet() {
  _currentSurface = 'wallet';
  const address = getActiveAddr();
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  // Register device for 3FA push notifications (non-blocking)
  if (typeof register3FADevice === 'function') setTimeout(register3FADevice, 1000);

  const accs = getAccounts();
  const acc = getAccount(address);
  const label = acc?.label || shortAddr(address);
  const { privHex } = unlocked.get(address) || {};
  _pwaSigningCtx = privHex ? { address, privHex } : null;
  let homeBtcAddr = '';
  let homeEvmAddr = '';
  let homeChainBalances = null;

  render(`
    <div class="screen">
      <div class="header">
        <span class="logo--sm thr-brand thr-brand--small">${THR_COIN_MARK}<span>THR</span></span>
        <div style="display:flex;gap:8px;align-items:center">
          ${accs.length > 1 ? `<button class="btn--icon" id="accBtn" title="Accounts">👤</button>` : ''}
          <button class="btn--icon" id="addAccBtn" title="Add account">＋</button>
          <button class="btn--icon" id="lockBtn" title="Lock">🔒</button>
        </div>
      </div>

      <!-- Network selector -->
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
        <span style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--muted)">Network</span>
        <select id="homeNetSel" class="input" style="flex:1;margin:0;padding:6px 10px;font-size:.85rem;width:auto;background:#0d0a1a;border:1px solid #2a2050;color:#b08cf8">
          ${HOME_NETWORKS.map(n => `<option value="${n.id}">${n.icon} ${n.label}</option>`).join('')}
        </select>
      </div>

      <!-- Address bar -->
      <div style="display:flex;align-items:center;justify-content:space-between;background:#0d0a1a;border:1px solid #2a2050;border-radius:10px;padding:12px 14px;margin-bottom:10px">
        <span id="addrLine" style="font-family:'Courier New',monospace;font-size:.95rem;color:var(--accent);cursor:pointer;letter-spacing:.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;min-width:0" title="Tap to copy full address">${address}</span>
        <button onclick="document.getElementById('copyAddrBtn').click()" style="background:#1a1040;border:1px solid var(--accent);color:var(--accent);font-size:.78rem;padding:5px 12px;border-radius:6px;cursor:pointer;margin-left:8px;flex-shrink:0;font-weight:600" id="copyAddrBtn">Copy</button>
      </div>

      <!-- Balances + Token list -->
      <div class="card" style="padding:12px;margin-bottom:10px">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:4px">
          <span style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--accent)">Balance</span>
          <button id="refreshBalBtn" title="Refresh balance" style="background:none;border:none;color:var(--muted);font-size:.95rem;cursor:pointer;padding:2px 6px;line-height:1" aria-label="Refresh">🔄</button>
        </div>
        <div id="balancesArea">
          <div class="balance-amount balance-amount--loading">···</div>
        </div>
      </div>

      <!-- LP Positions panel (populated async) -->
      <div id="lpPositionsPanel"></div>

      <!-- Quick actions — matches web wallet -->
      <div class="actions mt8" style="display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:10px">
        <button class="action-btn" id="sendBtn"><span class="action-btn__icon">💸</span>Send</button>
        <button class="action-btn" id="receiveBtn"><span class="action-btn__icon">📥</span>Receive</button>
        <button class="action-btn" id="swapBtn"><span class="action-btn__icon">🔄</span>Swap</button>
        <button class="action-btn" id="poolsBtn"><span class="action-btn__icon">💧</span>Pools</button>
        <button class="action-btn" id="bridgeBtn"><span class="action-btn__icon">⚡</span>Bridge</button>
        <button class="action-btn" id="usdtPledgeBtn"><span class="action-btn__icon">💵</span>USDT Pledge</button>
        <button class="action-btn" id="networksBtn"><span class="action-btn__icon">🌐</span>Networks</button>
        <button class="action-btn" id="tokensBtn"><span class="action-btn__icon">◈</span>Tokens</button>
        <button class="action-btn" id="connectBtn"><span class="action-btn__icon">⬡</span>Connect</button>
        <button class="action-btn" id="musicBtn"><span class="action-btn__icon">🎵</span>Music</button>
        <button class="action-btn" id="earnBtn"><span class="action-btn__icon">✨</span>Earn</button>
        <button class="action-btn" id="historyBtn"><span class="action-btn__icon">📋</span>History</button>
        <button class="action-btn" id="createTokenBtn"><span class="action-btn__icon">🪙</span>Create Token</button>
        <button class="action-btn" id="nftBtn"><span class="action-btn__icon">🖼️</span>NFTs</button>
        <button class="action-btn" id="epochBtn"><span class="action-btn__icon">⏳</span>Epoch</button>
        <button class="action-btn" id="withdrawBtn"><span class="action-btn__icon">💰</span>Withdraw</button>
      </div>
    </div>
  `);

  document.getElementById('lockBtn').addEventListener('click', () => {
    window.ThronosEarnTabs?.reset();
    sessionStorage.removeItem(`thr_sk_${address}`);
    unlocked.delete(address);
    _pwaSigningCtx = null;
    showUnlock();
  });

  // Load LP positions async — show only when Thronos network is active
  async function loadLpPositions() {
    const panel = document.getElementById('lpPositionsPanel');
    if (!panel) return;
    try {
      const r = await fetch(`${API_BASE}/api/v1/pools/positions/${address}`).then(x => x.json()).catch(() => null);
      const positions = r?.positions || [];
      if (!positions.length) { panel.innerHTML = ''; return; }
      const rows = positions.map(p => {
        const pct = p.share_pct != null ? `${Number(p.share_pct).toFixed(4)}%` : '—';
        const valThr = p.value_thr != null ? `≈ ${Number(p.value_thr).toFixed(4)} THR` : '';
        return `<div style="display:flex;justify-content:space-between;align-items:center;padding:7px 0;border-bottom:1px solid #ffffff10;cursor:pointer"
                     onclick="showPools()">
          <div>
            <div style="font-size:.85rem;font-weight:600;color:#fff">${escHtml(p.token_a || '')}/${escHtml(p.token_b || '')}</div>
            <div style="font-size:.72rem;color:var(--muted)">${Number(p.liquidity_share || 0).toFixed(6)} LP shares · ${pct} of pool</div>
          </div>
          <div style="text-align:right">
            <div style="font-size:.82rem;color:#b08cf8">${valThr}</div>
            <div style="font-size:.68rem;color:var(--muted)">${p.pending_rewards > 0 ? `+${Number(p.pending_rewards).toFixed(6)} pending` : ''}</div>
          </div>
        </div>`;
      }).join('');
      panel.innerHTML = `
        <div class="card" style="padding:10px 12px;margin-bottom:10px">
          <div style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:#b08cf8;margin-bottom:6px">Pool Positions</div>
          ${rows}
        </div>`;
    } catch { panel.innerHTML = ''; }
  }

  document.getElementById('accBtn')?.addEventListener('click', showAccountPicker);
  document.getElementById('addAccBtn').addEventListener('click', () => showImport(true));
  document.getElementById('sendBtn').addEventListener('click', showSend);
  document.getElementById('receiveBtn').addEventListener('click', showReceive);
  document.getElementById('swapBtn').addEventListener('click', showSwap);
  document.getElementById('poolsBtn').addEventListener('click', showPools);
  document.getElementById('tokensBtn').addEventListener('click', showTokens);
  document.getElementById('bridgeBtn').addEventListener('click', () => showBridge('BTC', 'WBTC'));
  document.getElementById('usdtPledgeBtn').addEventListener('click', () => showUsdtPledge(address));
  document.getElementById('networksBtn').addEventListener('click', showMultiChain);
  document.getElementById('connectBtn').addEventListener('click', showWalletConnect);
  document.getElementById('musicBtn').addEventListener('click', showMusic);
  document.getElementById('earnBtn').addEventListener('click', showEarn);
  document.getElementById('createTokenBtn').addEventListener('click', showCreateToken);
  document.getElementById('nftBtn').addEventListener('click', showNFTs);
  document.getElementById('epochBtn').addEventListener('click', showEpoch);
  document.getElementById('historyBtn').addEventListener('click', () => showHistory(address));
  document.getElementById('withdrawBtn').addEventListener('click', () => showWithdraw(address));

  const setAddrBarValue = (full) => {
    const lineEl = document.getElementById('addrLine');
    if (lineEl) lineEl.textContent = full || '(unlock wallet to see)';
    const copyBtn = document.getElementById('copyAddrBtn');
    if (copyBtn) copyBtn.dataset.fullAddr = full || '';
  };
  setAddrBarValue(address);

  // Re-bind copy/tap handlers to read the currently-displayed network address
  document.getElementById('addrLine').addEventListener('click', async () => {
    const full = document.getElementById('copyAddrBtn')?.dataset.fullAddr || address;
    try { await navigator.clipboard.writeText(full); } catch {}
    const el = document.getElementById('addrLine');
    if (el) { el.textContent = 'Copied!'; setTimeout(() => setAddrBarValue(full), 1500); }
  });
  document.getElementById('copyAddrBtn').addEventListener('click', async () => {
    const full = document.getElementById('copyAddrBtn')?.dataset.fullAddr || address;
    try { await navigator.clipboard.writeText(full); } catch {}
    const b = document.getElementById('copyAddrBtn');
    if (b) { b.textContent = '✓'; setTimeout(() => { if (b) b.textContent = 'Copy'; }, 1500); }
  });

  const loadThronosAssets = () => fetchBalances(address).then(data => {
    const el = document.getElementById('balancesArea');
    if (!el) return;
    setAddrBarValue(address);
    const tokens = Array.isArray(data?.tokens) ? data.tokens : [];
    const totalTHR = tokens.filter(t => t.value_in_thr != null)
                          .reduce((s, t) => s + Number(t.value_in_thr || 0), 0);
    const totalUSD = tokens.filter(t => t.value_usd != null)
                          .reduce((s, t) => s + Number(t.value_usd || 0), 0);
    const totalBTC = tokens.filter(t => t.value_wbtc != null)
                          .reduce((s, t) => s + Number(t.value_wbtc || 0), 0);

    if (!tokens.length) {
      // Fallback to legacy thr_balance field
      const raw = data?.thr_balance ?? 0;
      el.innerHTML = `<div class="balance-amount">${Number(raw).toLocaleString()} THR</div>`;
      return;
    }

    const tokenRows = tokens.filter(t => Number(t.balance) > 0).map(t => {
      const bal = Number(t.balance || 0);
      const sym = t.symbol || '?';
      const color = t.color || '#00ff66';
      const logo = String(sym).toUpperCase() === 'THR' ? THR_COIN_LOGO_URL : (t.logo_url || t.logo || '');
      const valThr = t.value_in_thr != null ? `≈ ${Number(t.value_in_thr).toFixed(4)} THR` : '';
      const valUsd = t.value_usd != null ? `≈ $${Number(t.value_usd).toFixed(2)}` : '';
      const logoHtml = logo
        ? `<img src="${logo}" alt="${sym}" style="width:28px;height:28px;border-radius:50%;object-fit:cover" onerror="this.style.display='none'">`
        : `<div style="width:28px;height:28px;border-radius:50%;background:${color}33;border:1px solid ${color};display:flex;align-items:center;justify-content:center;font-size:.75rem;font-weight:bold;color:${color}">${sym[0]}</div>`;
      return `<div class="token-tap-row" style="display:flex;align-items:center;gap:10px;padding:9px 0;border-bottom:1px solid #ffffff10;cursor:pointer" data-token="${escHtml(JSON.stringify(t))}">
        ${logoHtml}
        <div style="flex:1;min-width:0">
          <div style="font-size:.88rem;font-weight:600;color:#fff">${escHtml(t.name || sym)} <span style="color:var(--muted);font-size:.75rem">${sym}</span></div>
          ${sym !== 'THR' && valThr ? `<div style="font-size:.72rem;color:var(--muted)">${valThr}</div>` : ''}
        </div>
        <div style="text-align:right">
          <div style="font-size:.88rem;color:#fff">${bal.toFixed(t.decimals ?? 6)} ${sym}</div>
          <div style="font-size:.72rem;color:var(--muted)">${valUsd}</div>
        </div>
      </div>`;
    }).join('');

    el.innerHTML = `
      <div style="text-align:center;padding:8px 0 12px">
        <div class="balance-amount">${tokens.length ? totalTHR.toFixed(4) : '—'} THR</div>
        <div style="color:var(--muted);font-size:.78rem;margin-top:3px">
          ≈ ${totalUSD > 0 ? '$' + totalUSD.toFixed(2) : '—'} · ₿ ${totalBTC > 0 ? totalBTC.toFixed(8) : '—'}
        </div>
      </div>
      <div style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--accent);margin-bottom:4px">Assets</div>
      ${tokenRows || '<div style="color:var(--muted);font-size:.85rem;padding:8px 0">No tokens found</div>'}
    `;

    // Token row tap → detail modal
    el.querySelectorAll('.token-tap-row').forEach(row => {
      row.addEventListener('click', () => {
        try { showTokenDetail(JSON.parse(row.dataset.token)); } catch {}
      });
    });
  });

  // Load assets/address for a non-Thronos network on demand
  const loadOtherNetworkAssets = async (netId) => {
    const el = document.getElementById('balancesArea');
    if (!el) return;
    el.innerHTML = '<div class="balance-amount balance-amount--loading">···</div>';

    // ── Wallet-locked guard ───────────────────────────────────────────────────
    if (!_pwaSigningCtx?.privHex) {
      setAddrBarValue('');
      el.innerHTML = '<div style="color:#ff6b6b;text-align:center;padding:24px 0">Unlock wallet to view this network address</div>';
      return;
    }

    if (netId === 'bitcoin') {
      if (!homeBtcAddr) homeBtcAddr = await _fetchBtcAddress(_pwaSigningCtx.privHex, address).catch(() => '');
      setAddrBarValue(homeBtcAddr);
      if (!homeChainBalances) homeChainBalances = await _fetchAllChainBalances(_pwaSigningCtx.privHex, homeBtcAddr).catch(() => ({}));
      el.innerHTML = `<div style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--accent);margin-bottom:4px">Assets</div>`
        + _renderHomeAssetRow('₿', 'Bitcoin', 'BTC', homeChainBalances.btc, '#f7931a', homeBtcAddr);
      return;
    }

    // ── EVM chains — derive address ONLY from signing context, never from fallback ──
    // Re-derive on each render if not already cached to prevent stale/wrong value.
    if (!_pwaSigningCtx?.privHex) {
      setAddrBarValue('');
      el.innerHTML = '<div style="color:#ff6b6b;text-align:center;padding:24px 0;font-size:.85rem">Unlock wallet to view / send EVM assets.</div>';
      return;
    }
    if (!homeEvmAddr) {
      homeEvmAddr = await _deriveEvmAddress(_pwaSigningCtx.privHex).catch(() => null);
    }

    // Validate: derivation must succeed and must not be a blocked system address
    if (!homeEvmAddr) {
      setAddrBarValue('');
      el.innerHTML = '<div style="color:#ff6b6b;text-align:center;padding:24px 0">Unable to derive wallet EVM address — check wallet crypto library</div>';
      return;
    }
    if (_EVM_BLOCKED_SENDERS.has(homeEvmAddr.toLowerCase())) {
      setAddrBarValue('');
      homeEvmAddr = null; // do not cache the bad value
      el.innerHTML = '<div style="color:#ff6b6b;text-align:center;padding:24px 0">Address error: system address detected. Do not use this address for personal sends.</div>';
      return;
    }

    const derivedUserEvmAddr = homeEvmAddr; // confirmed valid, non-system address

    setAddrBarValue(derivedUserEvmAddr);
    if (!homeChainBalances) homeChainBalances = await _fetchAllChainBalances(_pwaSigningCtx.privHex, homeBtcAddr).catch(() => ({}));
    const bal = homeChainBalances;
    let rows = '';
    if (netId === 'ethereum') {
      rows = _renderHomeAssetRow('Ξ', 'Ethereum', 'ETH', bal.eth, '#627eea', derivedUserEvmAddr);
    } else if (netId === 'bnb') {
      rows = _renderHomeAssetRow('🔶', 'BNB Chain', 'BNB', bal.bnb, '#f3ba2f', derivedUserEvmAddr)
           + _renderHomeAssetRow('₮', 'USDT on BNB', 'USDT', bal.usdtBnb, '#26a17b', derivedUserEvmAddr,
               { network: 'bnb', sym: 'USDT', addr: derivedUserEvmAddr });
    } else if (netId === 'arbitrum') {
      rows = _renderHomeAssetRow('🔵', 'Arbitrum', 'ETH', bal.arb, '#28a0f0', derivedUserEvmAddr)
           + _renderHomeAssetRow('₮', 'USDT on Arbitrum', 'USDT', bal.usdtArb, '#26a17b', derivedUserEvmAddr,
               { network: 'arbitrum', sym: 'USDT', addr: derivedUserEvmAddr })
           + _renderHomeAssetRow('$', 'USDC on Arbitrum', 'USDC', bal.usdcArb, '#2775ca', derivedUserEvmAddr,
               { network: 'arbitrum', sym: 'USDC', addr: derivedUserEvmAddr });
    } else if (netId === 'base') {
      rows = _renderHomeAssetRow('⬛', 'Base', 'ETH', bal.base, '#0052ff', derivedUserEvmAddr)
           + _renderHomeAssetRow('$', 'USDC on Base', 'USDC', bal.usdcBase, '#2775ca', derivedUserEvmAddr,
               { network: 'base', sym: 'USDC', addr: derivedUserEvmAddr });
    }

    // Debug row (temporary) — removed once address display is confirmed correct
    const debugHtml = `<div style="margin-top:6px;padding:6px 8px;background:#0d0a1a;border:1px solid #2a2050;border-radius:6px;font-size:.65rem;color:#888;font-family:monospace;word-break:break-all">
      <div>networkDisplayedAddr: ${escHtml(derivedUserEvmAddr)}</div>
      <div>rowEvmAddr: ${escHtml(derivedUserEvmAddr)}</div>
      <div>guardDerivedAddr: (guard runs at send time)</div>
      <div>guardCode: ok when derivedAddr matches rowEvmAddr</div>
    </div>`;

    el.innerHTML = `<div style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--accent);margin-bottom:4px">Assets</div>${rows}${debugHtml}`;
    el.querySelectorAll('.pwa-evm-row').forEach(row => {
      row.addEventListener('click', () => {
        const net  = row.dataset.evmNet;
        const sym  = row.dataset.evmSym;
        const addr = row.dataset.evmAddr;
        // Safety: only open action modal if address is the derived user address, never a system address
        if (net && sym && addr && !_EVM_BLOCKED_SENDERS.has(addr.toLowerCase())) {
          pwaOpenEvmAssetActions(net, addr, sym);
        }
      });
    });
  };

  const refreshCurrentNet = () => {
    homeChainBalances = null; // force re-fetch
    homeEvmAddr = '';         // force re-derive on refresh (clears any stale value)
    const netId = document.getElementById('homeNetSel')?.value || 'thronos';
    if (netId === 'thronos') { loadThronosAssets(); return; }
    loadOtherNetworkAssets(netId);
  };


  document.getElementById('refreshBalBtn').addEventListener('click', () => {
    const btn = document.getElementById('refreshBalBtn');
    if (btn) { btn.style.opacity = '.4'; setTimeout(() => { if (btn) btn.style.opacity = '1'; }, 800); }
    refreshCurrentNet();
  });

  // Restore persisted network selection
  const _savedNet = LS.get(`thr_network_${address}`);
  if (_savedNet && document.getElementById('homeNetSel')) {
    document.getElementById('homeNetSel').value = _savedNet;
  }

  document.getElementById('homeNetSel').addEventListener('change', (e) => {
    homeChainBalances = null; // always re-fetch on network switch
    const netId = e.target.value;
    LS.set(`thr_network_${address}`, netId); // persist per wallet
    const lpPanel = document.getElementById('lpPositionsPanel');
    if (netId === 'thronos') {
      loadThronosAssets();
      loadLpPositions();
    } else {
      if (lpPanel) lpPanel.innerHTML = ''; // hide LP panel on external networks
      loadOtherNetworkAssets(netId);
    }
  });

  // Load balances — same API as web wallet
  // Load persisted network (or Thronos default)
  const _initNet = document.getElementById('homeNetSel')?.value || 'thronos';
  if (_initNet === 'thronos') { loadThronosAssets(); loadLpPositions(); } else { loadOtherNetworkAssets(_initNet); }

  // Auto-refresh every 30s while wallet is open
  const _autoRefreshId = setInterval(() => {
    if (!document.getElementById('refreshBalBtn')) { clearInterval(_autoRefreshId); return; }
    const netId = document.getElementById('homeNetSel')?.value || 'thronos';
    if (netId === 'thronos') { loadThronosAssets(); return; }
    homeChainBalances = null;
    loadOtherNetworkAssets(netId);
  }, 30000);
}

// ─── Earn (account-first, read-only from the wallet PWA) ──────────────────────
// The Earn Account remains independent from the local wallet.  This screen only
// reads the authenticated Earn session and never creates a wallet link, moves
// THC, or presents a simulated cash-out result.
async function _signEarnWalletChallenge(challenge) {
  const address = getActiveAddr();
  if (!address || !_pwaSigningCtx?.privHex || _pwaSigningCtx.address !== address) {
    throw new Error('wallet_locked');
  }
  if (String(challenge.wallet_address || '').toUpperCase() !== address.toUpperCase()) {
    throw new Error('wallet_address_mismatch');
  }
  const { secp256k1, sha256 } = await _loadNobleLibs();
  const signingPayload = {
    action: String(challenge.action),
    challenge_id: String(challenge.challenge_id),
    expires_at: String(challenge.expires_at),
    nonce: String(challenge.nonce),
    wallet_address: address.toUpperCase(),
  };
  if (challenge.approval) signingPayload.approval = String(challenge.approval);
  const canonical = JSON.stringify(signingPayload, Object.keys(signingPayload).sort());
  const privateKey = hexToBytes(_pwaSigningCtx.privHex.replace(/^0x/, ''));
  const hash = sha256(new TextEncoder().encode(canonical));
  const sig = typeof secp256k1.sign === 'function'
    ? secp256k1.sign(hash, privateKey, { lowS: true })
    : await secp256k1.signAsync(hash, privateKey, { lowS: true });
  return {
    challenge_id: signingPayload.challenge_id,
    wallet_address: signingPayload.wallet_address,
    public_key: bytesToHex(secp256k1.getPublicKey(privateKey, true)),
    signature: sig.toCompactHex(),
  };
}

async function _restoreEarnSessionFromWallet(earnBase) {
  const wallet_address = getActiveAddr();
  if (!wallet_address || !_pwaSigningCtx?.privHex) return false;
  const start = await fetch(`${earnBase}/api/earn/wallet-session/challenge`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    credentials: 'include', body: JSON.stringify({ wallet_address }),
  });
  const challenge = await start.json().catch(() => null);
  if (!start.ok || !challenge?.ok) return false;
  const proof = await _signEarnWalletChallenge(challenge);
  const complete = await fetch(`${earnBase}/api/earn/wallet-session/complete`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    credentials: 'include', body: JSON.stringify(proof),
  });
  return complete.ok;
}

async function _requestEarnLinkMobileApproval(earnBase, walletAddress, challenge) {
  // A registered 3FA device adds a separate mobile-wallet confirmation for
  // desktop/QR pairing.  It is supplemental: the final link still requires
  // the expiring challenge signed by the linked wallet itself.
  const statusResponse = await fetch(
    `${earnBase}/api/3fa/status?wallet=${encodeURIComponent(walletAddress)}`,
    { credentials: 'include' },
  );
  const status = await statusResponse.json().catch(() => null);
  if (!statusResponse.ok || !status?.ok || !status.enabled) return '';

  const requestResponse = await fetch(`${earnBase}/api/3fa/approval/request`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify({
      wallet: walletAddress,
      action: 'earn_wallet_link',
      details: { purpose: 'earn_account_link', challenge_id: String(challenge.challenge_id) },
    }),
  });
  const requestApproval = await requestResponse.json().catch(() => null);
  if (!requestResponse.ok || !requestApproval?.ok || !requestApproval.approval_id) {
    throw new Error(requestApproval?.error || 'mobile_wallet_approval_required');
  }

  const expiresAt = Date.now() + Math.max(1, Number(requestApproval.expires_in || 0)) * 1000;
  while (Date.now() < expiresAt) {
    await new Promise(resolve => setTimeout(resolve, 1500));
    const pollResponse = await fetch(
      `${earnBase}${requestApproval.poll_url}`,
      { credentials: 'include' },
    );
    const poll = await pollResponse.json().catch(() => null);
    if (pollResponse.ok && poll?.status === 'approved') return String(requestApproval.approval_id);
    if (!pollResponse.ok || ['denied', 'expired'].includes(String(poll?.status || ''))) {
      throw new Error(poll?.error || 'mobile_wallet_approval_required');
    }
  }
  throw new Error('mobile_wallet_approval_required');
}

async function _linkActiveWalletToEarn(earnBase, walletUnlockPledgeId = null) {
  const wallet_address = getActiveAddr();
  if (!wallet_address || !_pwaSigningCtx?.privHex) throw new Error('wallet_locked');
  const start = await fetch(`${earnBase}/api/earn/wallet-link/challenge`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    credentials: 'include', body: JSON.stringify({ wallet_address }),
  });
  const challenge = await start.json().catch(() => null);
  if (!start.ok || !challenge?.ok) throw new Error(challenge?.error || 'wallet_link_unavailable');
  const biometricApproved = await requireTxApproval({
    action: 'Link Earn Account',
    address: wallet_address,
    lines: [
      { label: 'Wallet', value: wallet_address },
      { label: 'Account action', value: 'Link to Earn Account' },
    ],
  });
  if (!biometricApproved) throw new Error('biometric_approval_required');
  const mobileApprovalId = await _requestEarnLinkMobileApproval(
    earnBase, wallet_address, challenge,
  );
  const proof = await _signEarnWalletChallenge(challenge);
  const complete = await fetch(`${earnBase}/api/earn/wallet-link/complete`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    // A first-wallet Earn unlock is settled only in the same signed link
    // completion. This client never transmits recovery material or a PIN.
    body: JSON.stringify({
      ...proof,
      mobile_approval_id: mobileApprovalId,
      ...(walletUnlockPledgeId ? { wallet_unlock_pledge_id: walletUnlockPledgeId } : {}),
    }),
  });
  const result = await complete.json().catch(() => null);
  if (!complete.ok || !result?.ok) throw new Error(result?.error || 'wallet_link_failed');
  return result;
}

function _formatEarnThc(raw) {
  const value = String(raw ?? '').trim();
  // A malformed server value is an unavailable value, never a false zero.
  if (!/^\d+(?:\.\d{1,6})?$/.test(value)) return null;
  const [whole, fraction = ''] = value.split('.');
  const significant = fraction.replace(/0+$/, '').length;
  const digits = Math.max(2, significant);
  return whole + '.' + (fraction + '000000').slice(0, digits);
}

function _formatEarnReceiptDate(raw) {
  const seconds = Number(raw);
  if (!Number.isInteger(seconds) || seconds <= 0) return 'Receipt date unavailable';
  const date = new Date(seconds * 1000);
  return Number.isNaN(date.getTime()) ? 'Receipt date unavailable' : date.toLocaleString();
}

function _formatEarnClearance(entry) {
  if (String(entry.state || '').toLowerCase() === 'reversed') {
    return entry.reversal_reason ? `Reversed: ${String(entry.reversal_reason)}` : 'Reversed by provider';
  }
  if (['confirmed', 'payable', 'paid'].includes(entry.state)) {
    return `Recorded state: ${entry.state}`;
  }
  if (entry.earn_hold_until) {
    const days = Math.max(0, Math.ceil((entry.earn_hold_until * 1000 - Date.now()) / 86400000));
    return days ? `Seven-day Earn hold: ${days} day${days === 1 ? '' : 's'} remaining`
      : 'Earn hold elapsed. Awaiting server release.';
  }
  const eta = Number(entry.estimated_clearance_at);
  if (!Number.isInteger(eta) || eta <= 0) {
    return 'Clearance date not yet received from provider.';
  }
  // This is presentation only: no local clock or timer can transition THC.
  if (eta * 1000 <= Date.now()) return 'Estimated time elapsed. Awaiting verified clearance.';
  const remaining = Math.max(0, Math.ceil((eta * 1000 - Date.now()) / 86400000));
  return `Estimated clearance: ${_formatEarnReceiptDate(eta)} (${remaining} day${remaining === 1 ? '' : 's'} remaining)`;
}

let _currentSurface = 'wallet';

async function showEarn(options = {}) {
  _currentSurface = 'earn';
  render(`
    <div class="screen">
      <header class="earn-pwa-product-header">
        <div class="earn-pwa-toolbar">
          <button class="btn--icon" id="earnBackBtn" aria-label="Back">←</button>
          <span class="earn-pwa-toolbar-title">Thronos Earn</span>
          <label class="earn-pwa-language-label" for="earnPwaLanguage">
            <span id="earnPwaLanguageLabel">Language</span>
            <select id="earnPwaLanguage" aria-label="Earn language">
              <option value="gr">Ελληνικά</option>
              <option value="en">English</option>
              <option value="es">Español</option>
              <option value="ja">日本語</option>
              <option value="ru">Русский</option>
            </select>
          </label>
        </div>
        <img class="earn-pwa-brand-image" src="/static/img/THRONOS%20EARN.png"
             alt="Thronos Earn — Powered by ThronosLabs &amp; ENCOMM" decoding="async">
      </header>
      <section id="earnChristmasBanner" aria-label="Goblins Wood Christmas challenge" style="position:relative;overflow:hidden;margin-top:12px;padding:18px;border:1px solid #e5b856;border-radius:14px;background:#09252c url('/wallet-pwa/goblins-wood-christmas.webp') center 42% / cover no-repeat;color:#fff">
        <div style="position:absolute;inset:0;background:#071829d9" aria-hidden="true"></div>
        <div style="position:relative">
          <div style="font-size:.66rem;font-weight:800;letter-spacing:.08em;color:#ffd679">THRONOS EARN · CHRISTMAS 2026</div>
          <h2 style="font-size:1.25rem;line-height:1.2;margin:7px 0">Goblins Wood Challenge</h2>
          <p id="earnPwaChallengeSummary" style="font-size:.76rem;line-height:1.45;margin:0 0 12px">Reach Level 130 · Challenge coming soon.</p>
          <p id="earnWalletGoblinsProgress" style="font-size:.72rem" hidden></p>
          <button class="btn" id="earnChristmasTimewall" type="button" style="background:#f2c14e;color:#111827;font-weight:800">Δες το TimeWall</button>
        </div>
      </section>
      <div class="card" id="earnPwaBody" style="padding:16px;margin-top:10px">
        <p style="color:var(--muted);margin:0">Loading your Earn Account…</p>
      </div>
    </div>
  `);

  // Keep Earn-only language separate from wallet signing/navigation.
  const _earnLangCode = value => {
    const code = String(value || '').toLowerCase().split(/[-_]/)[0];
    return code === 'el' ? 'gr' : ['gr', 'en', 'es', 'ja', 'ru'].includes(code) ? code : 'en';
  };
  const _earnLangSaved = (() => {
    try { return localStorage.getItem('thr_lang') || localStorage.getItem('lang'); }
    catch (_) { return null; }
  })();
  let _earnPwaLang = _earnLangCode(_earnLangSaved || navigator.languages?.[0] || navigator.language || 'en');
  const _earnLabels = {
    en:{language:'Language',offers:'Offers',activity:'Activity',community:'Community',staking:'Staking',
      account:'Account',timewall:'Explore TimeWall',challenge:'Reach Level 130 · Challenge coming soon.',
      checkinTitle:'Daily check-in',checkinButton:'Check in',checkinReady:'Ready for today',
      checkinDormant:'Dormant account · reactivation',checkinAlready:'Already checked in today',
      checkinSuccess:'Check-in recorded',checkinError:'Check-in unavailable'},
    gr:{language:'Γλώσσα',offers:'Αποστολές',activity:'Ιστορικό',community:'Κοινότητα',staking:'Staking',
      account:'Λογαριασμός',timewall:'Δες το TimeWall',challenge:'Φτάσε στο Level 130 · Η πρόκληση ετοιμάζεται.',
      checkinTitle:'Καθημερινό check-in',checkinButton:'Check-in',checkinReady:'Έτοιμο για σήμερα',
      checkinDormant:'Ανενεργός λογαριασμός · επανενεργοποίηση',checkinAlready:'Έχεις ήδη κάνει check-in σήμερα',
      checkinSuccess:'Το check-in καταγράφηκε',checkinError:'Το check-in δεν είναι διαθέσιμο'},
    es:{language:'Idioma',offers:'Ofertas',activity:'Actividad',community:'Comunidad',staking:'Staking',
      account:'Cuenta',timewall:'Explorar TimeWall',challenge:'Alcanza el nivel 130 · Próximamente.',
      checkinTitle:'Registro diario',checkinButton:'Registrar',checkinReady:'Disponible hoy',
      checkinDormant:'Cuenta inactiva · reactivación',checkinAlready:'Ya registraste hoy',
      checkinSuccess:'Registro guardado',checkinError:'Registro no disponible'},
    ja:{language:'言語',offers:'オファー',activity:'履歴',community:'コミュニティ',staking:'ステーキング',
      account:'アカウント',timewall:'TimeWall を見る',challenge:'レベル130を目指そう · 準備中。',
      checkinTitle:'デイリーチェックイン',checkinButton:'チェックイン',checkinReady:'本日チェックイン可能',
      checkinDormant:'休眠アカウント · 再有効化',checkinAlready:'本日はチェックイン済みです',
      checkinSuccess:'チェックインを記録しました',checkinError:'チェックインを利用できません'},
    ru:{language:'Язык',offers:'Задания',activity:'История',community:'Сообщество',staking:'Стейкинг',
      account:'Аккаунт',timewall:'Открыть TimeWall',challenge:'Достигните уровня 130 · Скоро.',
      checkinTitle:'Ежедневная отметка',checkinButton:'Отметиться',checkinReady:'Доступно сегодня',
      checkinDormant:'Неактивный аккаунт · восстановление',checkinAlready:'Сегодня уже отмечено',
      checkinSuccess:'Отметка сохранена',checkinError:'Отметка недоступна'}
  };
  const _applyEarnPwaLabels = () => {
    const labels = _earnLabels[_earnPwaLang] || _earnLabels.en;
    const select = document.getElementById('earnPwaLanguage');
    if (select) select.value = _earnPwaLang;
    const caption = document.getElementById('earnPwaLanguageLabel');
    if (caption) caption.textContent = labels.language;
    const timewallButton = document.getElementById('earnChristmasTimewall');
    if (timewallButton) timewallButton.textContent = labels.timewall;
    const challenge = document.getElementById('earnPwaChallengeSummary');
    if (challenge) challenge.textContent = labels.challenge;
    const checkinTitle = document.getElementById('earnPwaCheckinTitle');
    if (checkinTitle) checkinTitle.textContent = labels.checkinTitle;
    const checkinButton = document.getElementById('earnPwaCheckinBtn');
    if (checkinButton) checkinButton.textContent = labels.checkinButton;
    const checkinStatus = document.getElementById('earnPwaCheckinStatus');
    if (checkinStatus) {
      const state = checkinStatus.dataset.state || 'ready';
      const key = {
        loading: 'checkinReady', ready: 'checkinReady', dormant: 'checkinDormant',
        already: 'checkinAlready', success: 'checkinSuccess', error: 'checkinError',
      }[state] || 'checkinReady';
      const detail = checkinStatus.dataset.detail || '';
      checkinStatus.textContent = labels[key] + (detail ? ` · ${detail}` : '');
    }
    document.querySelectorAll('#earnPwaBody [data-ew-tab]').forEach(button => {
      button.textContent = labels[button.dataset.ewTab] || button.textContent;
    });
  };
  document.getElementById('earnPwaLanguage').addEventListener('change', event => {
    _earnPwaLang = _earnLangCode(event.target.value);
    try { localStorage.setItem('thr_lang', _earnPwaLang); }
    catch (_) { /* In-memory selection remains usable. */ }
    _applyEarnPwaLabels();
  });
  _applyEarnPwaLabels();
  document.getElementById('earnBackBtn').addEventListener('click', showWallet);
  document.getElementById('earnChristmasTimewall').addEventListener('click', () => {
    document.getElementById('ew-tab-offers')?.click();
    const timewall = document.querySelector('#earnPwaBody [data-earn-provider="timewall"]');
    if (timewall) {
      timewall.scrollIntoView({ behavior: 'smooth', block: 'center' });
      timewall.focus({ preventScroll: true });
    } else {
      window.location.assign(`${API_WRITE}/earn`);
    }
  });
  const body = document.getElementById('earnPwaBody');
  const earnBase = API_WRITE;
  try {
    let meResponse = await fetch(`${earnBase}/api/earn/me`, { credentials: 'include' });
    let me = await meResponse.json().catch(() => null);
    if (!meResponse.ok && await _restoreEarnSessionFromWallet(earnBase).catch(() => false)) {
      meResponse = await fetch(`${earnBase}/api/earn/me`, { credentials: 'include' });
      me = await meResponse.json().catch(() => null);
    }
    if (!meResponse.ok || !me?.ok) {
      body.innerHTML = `
        <div style="font-weight:700;font-size:1rem;margin-bottom:7px">Earn Account</div>
        <p style="color:var(--muted);line-height:1.5">Sign in or create an Earn Account to keep your survey rewards and THC history. Your wallet remains separate until you explicitly link it.</p>
        <button class="btn btn--primary" id="openEarnLoginBtn" style="width:100%;padding:11px">Open Earn</button>
      `;
      document.getElementById('openEarnLoginBtn').addEventListener('click', () => {
        window.location.assign(`${earnBase}/earn`);
      });
      return;
    }

    try {
      const progressRes = await fetch(`${earnBase}/api/earn/goblins-wood/progress`, { credentials: 'include' });
      const progress = await progressRes.json();
      const label = document.getElementById('earnWalletGoblinsProgress');
      if (label && progressRes.ok && progress.ok && progress.milestones?.length) {
        label.textContent = `TimeWall: ${progress.milestones.length} reported milestones · latest: ${progress.milestones[0].detail || 'milestone'} (${progress.milestones[0].state}). Contest eligibility awaits provider verification.`;
        label.hidden = false;
      }
    } catch (_) { /* Progress is optional; balance and history still load. */ }

    const [balanceResponse, historyResponse] = await Promise.all([
      fetch(`${earnBase}/api/earn/balance`, { credentials: 'include' }),
      fetch(`${earnBase}/api/earn/history`, { credentials: 'include' }),
    ]);
    const balance = await balanceResponse.json().catch(() => null);
    const history = await historyResponse.json().catch(() => null);
    // Never turn a failed or unauthenticated API response into a false 0.00 balance.
    // The Earn ledger is server-authoritative; an unavailable read must be visible.
    if (!balanceResponse.ok || !balance?.ok || !historyResponse.ok || !history?.ok) {
      throw new Error('earn_data_unavailable');
    }
    const available = _formatEarnThc(balance.available);
    const pending = _formatEarnThc(balance.pending);
    const availableText = available === null ? 'Unavailable' : `${available} THC`;
    const pendingText = pending === null ? 'Unavailable' : `${pending} THC`;
    const allEntries = Array.isArray(history.entries) ? history.entries : [];
    const entries = allEntries.slice(0, 4);
    const renderEntry = (entry) => {
      const amount = _formatEarnThc(entry.amount);
      const amountText = amount === null
        ? 'Amount unavailable'
        : amount === '0.00' && String(entry.state || '').toLowerCase() === 'pending'
        ? 'Provider amount pending'
        : '+' + amount + ' THC';
      return `
        <div data-earn-receipt="${escHtml(entry.entry_id)}" style="display:flex;justify-content:space-between;gap:8px;padding:9px 0;border-top:1px solid #ffffff14;cursor:pointer">
          <div style="min-width:0"><div style="font-size:.8rem">${escHtml(entry.source || 'Earn reward')}</div><div style="font-size:.68rem;color:var(--muted)">${escHtml(entry.provider_status || entry.state || 'pending')} · ${escHtml(_formatEarnReceiptDate(entry.received_at))}</div><div style="font-size:.68rem;color:var(--muted);margin-top:2px">${escHtml(_formatEarnClearance(entry))}</div></div>
          <div style="font-size:.82rem;color:var(--accent)">${escHtml(amountText)}<button type="button" class="btn" data-earn-receipt="${escHtml(entry.entry_id)}" style="display:block;margin-top:6px;font-size:.7rem">Details</button></div>
        </div>`;
    };
    const rows = entries.length ? entries.map(renderEntry).join('') : '<p style="color:var(--muted);font-size:.82rem">No verified rewards yet.</p>';

    body.innerHTML = `
      <div style="font-size:.72rem;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${escHtml(me.email || '')}</div>
        <div style="display:flex;gap:10px;margin:13px 0">
          <button id="earnAvailableCard" type="button" style="flex:1;background:#0d0a1a;border:0;border-radius:9px;padding:10px;text-align:left;cursor:pointer"><div style="font-size:.66rem;color:var(--muted)">AVAILABLE</div><div style="font-size:1.1rem;color:var(--accent);font-weight:700">${availableText}</div></button>
          <button id="earnPendingCard" type="button" style="flex:1;background:#0d0a1a;border:0;border-radius:9px;padding:10px;text-align:left;cursor:pointer"><div style="font-size:.66rem;color:var(--muted)">PENDING</div><div style="font-size:1.1rem;color:#e8bf5a;font-weight:700">${pendingText}</div></button>
      </div>
      <section id="earnPwaCheckin" style="display:flex;align-items:center;justify-content:space-between;gap:12px;margin:12px 0;padding:10px 12px;background:#1a3148;border:1px solid #2e5874;border-radius:10px">
        <div style="min-width:0">
          <div id="earnPwaCheckinTitle" style="font-size:.72rem;font-weight:800;color:#f2c14e">Daily check-in</div>
          <div id="earnPwaCheckinStatus" data-state="loading" style="font-size:.68rem;color:var(--muted);margin-top:3px">Ready for today</div>
        </div>
        <button class="btn" id="earnPwaCheckinBtn" type="button" style="flex:0 0 auto;padding:8px 12px">Check in</button>
      </section>
      <p id="earnPwaMessage" style="font-size:.72rem;color:var(--muted);line-height:1.45;margin:12px 0 4px">Verified provider receipts stay pending during the seven-day Earn hold. Select a receipt to see its own countdown and status.</p>
      <nav id="earnWalletTabs" class="earn-wallet-tabs" role="tablist" aria-label="Earn sections">
        <button type="button" role="tab" id="ew-tab-offers" aria-controls="ew-panel-offers" aria-selected="true" data-ew-tab="offers">Offers</button>
        <button type="button" role="tab" id="ew-tab-activity" aria-controls="ew-panel-activity" aria-selected="false" data-ew-tab="activity">Activity</button>
        <button type="button" role="tab" id="ew-tab-community" aria-controls="ew-panel-community" aria-selected="false" data-ew-tab="community">Community</button>
        <button type="button" role="tab" id="ew-tab-staking" aria-controls="ew-panel-staking" aria-selected="false" data-ew-tab="staking">Staking</button>
        <button type="button" role="tab" id="ew-tab-account" aria-controls="ew-panel-account" aria-selected="false" data-ew-tab="account">Account</button>
      </nav>
      <section id="ew-panel-offers" class="earn-wallet-panel" role="tabpanel" aria-labelledby="ew-tab-offers">
      <div style="margin-top:4px">
        <div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em;margin-bottom:8px">EARN PROVIDERS</div>
        <div id="earnProviderGrid" style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <button class="btn earn-provider-btn" data-earn-provider="cpx" type="button" style="padding:10px;text-align:left">
            <strong>CPX Research</strong><small class="provider-state" style="display:block;color:var(--muted);margin-top:3px">Surveys</small>
          </button>
          <button class="btn earn-provider-btn" data-earn-provider="pure" type="button" style="padding:10px;text-align:left">
            <strong>PureSpectrum</strong><small class="provider-state" style="display:block;color:var(--muted);margin-top:3px">Provider pending</small>
          </button>
          <button class="btn earn-provider-btn" data-earn-provider="timewall" type="button" style="padding:10px;text-align:left">
            <span style="display:flex;align-items:center;gap:6px"><img src="https://timewall.io/favicon.ico" alt="" width="18" height="18" style="border-radius:4px" onerror="this.style.display='none'"><strong>TimeWall</strong></span>
            <small class="provider-state" style="display:block;color:var(--muted);margin-top:3px">Tasks, clicks &amp; surveys</small>
          </button>
          <button class="btn earn-provider-btn" data-earn-provider="train2earn" type="button" disabled style="padding:10px;text-align:left">
            <strong>Train2Earn · Gym</strong>
            <small class="provider-state" style="display:block;color:var(--muted);margin-top:3px">Gym challenges · eligibility only</small>
          </button>
        </div>
      </div>
      </section>
      <section id="ew-panel-account" class="earn-wallet-panel" role="tabpanel" aria-labelledby="ew-tab-account" hidden>
      <button class="btn" id="openEarnCenterBtn" style="width:100%;padding:10px;margin-top:10px">Earn history &amp; account</button>
      ${me.wallet_address ? `<p style="font-size:.72rem;color:#55d6a7;line-height:1.45;margin:10px 0 0">✓ Linked wallet: ${escHtml(me.wallet_address.slice(0, 10))}…</p>` : `<button class="btn" id="linkEarnWalletBtn" style="width:100%;padding:10px;margin-top:8px">Link active Thronos wallet</button>`}
      </section>
      <section id="ew-panel-activity" class="earn-wallet-panel" role="tabpanel" aria-labelledby="ew-tab-activity" hidden>

      <div style="margin-top:12px"><div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em">RECENT REWARDS</div>${rows}</div>
      </section>
      <section id="ew-panel-community" class="earn-wallet-panel" role="tabpanel" aria-labelledby="ew-tab-community" hidden>
      <button class="btn" id="earnReferralsBtn" type="button" style="width:100%;padding:10px;margin-top:12px">Invite friends &amp; referrals →</button>
       <section id="earnPwaLeaderboard" aria-label="30-day Earn leaderboard"></section>
      </section>
      <section id="ew-panel-staking" class="earn-wallet-panel" role="tabpanel" aria-labelledby="ew-tab-staking" hidden>
      ${balance.staked && balance.staked !== '0.000000' ? `
      <div style="margin-top:16px;border-top:1px solid #ffffff14;padding-top:14px">
        <div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em;margin-bottom:8px">EARN REWARDS SUMMARY</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div style="background:#0d0a1a;border-radius:8px;padding:10px"><div style="font-size:.62rem;color:var(--muted)">STAKED THC</div><div style="font-size:.92rem;color:#f2c14e;font-weight:700">${escHtml(balance.staked)} THC</div></div>
          <div style="background:#0d0a1a;border-radius:8px;padding:10px"><div style="font-size:.62rem;color:var(--muted)">TOTAL EARNED</div><div style="font-size:.92rem;color:#55d6a7;font-weight:700">${escHtml(balance.total_earned || '0.000000')} THC</div></div>
        </div>
      </div>` : ''}
      <div id="earnStakingSection" style="margin-top:16px;border-top:1px solid #ffffff14;padding-top:14px">
        <div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em;margin-bottom:10px">STAKING POOLS</div>
        <div id="earnStakingPools"></div>
        <div id="earnStakingPositions" style="display:none;margin-top:10px">
          <div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em;margin-bottom:6px">YOUR POSITIONS</div>
          <div id="earnStakingPosList"></div>
        </div>
        <div id="earnStakingRewards" style="display:none;margin-top:10px">
          <div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em;margin-bottom:6px">ACCUMULATED POOL REWARDS</div>
          <div id="earnStakingRewardsList"></div>
        </div>
      </div>
      </section>
    `;
    const earnCheckinStatus = document.getElementById('earnPwaCheckinStatus');
    const earnCheckinButton = document.getElementById('earnPwaCheckinBtn');
    const setEarnCheckinState = (state, detail = '') => {
      if (!earnCheckinStatus) return;
      earnCheckinStatus.dataset.state = state;
      earnCheckinStatus.dataset.detail = detail;
      _applyEarnPwaLabels();
    };
    const loadEarnDormancy = async () => {
      try {
        const response = await fetch(`${earnBase}/api/earn/dormancy/status`, { credentials: 'include' });
        const data = await response.json().catch(() => null);
        if (!response.ok || !data?.ok) return;
        if (data.is_dormant) {
          const streak = Number.isFinite(Number(data.reactivation_streak))
            ? `${Number(data.reactivation_streak)}/7`
            : '';
          setEarnCheckinState('dormant', streak);
        } else if (earnCheckinStatus?.dataset.state === 'loading') {
          setEarnCheckinState('ready');
        }
      } catch (_) { /* Daily status is non-critical to wallet use. */ }
    };
    earnCheckinButton?.addEventListener('click', async () => {
      earnCheckinButton.disabled = true;
      try {
        const response = await fetch(`${earnBase}/api/earn/checkin`, {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
          body: '{}',
        });
        const data = await response.json().catch(() => null);
        if (!response.ok || !data?.ok) {
          setEarnCheckinState('error', data?.error || '');
          earnCheckinButton.disabled = false;
          return;
        }
        setEarnCheckinState(data.idempotent ? 'already' : 'success', String(data.utc_date || ''));
        void loadEarnDormancy();
      } catch (_) {
        setEarnCheckinState('error');
        earnCheckinButton.disabled = false;
      }
    });
    void loadEarnDormancy();

    const earnTabs = body.querySelectorAll('#earnWalletTabs [data-ew-tab]');
    const selectEarnWalletTab = (section, focus = false) => {
      const target = Array.from(earnTabs).find(button => button.dataset.ewTab === section) || earnTabs[0];
      earnTabs.forEach(button => {
        const selected = button === target;
        button.setAttribute('aria-selected', String(selected));
        button.tabIndex = selected ? 0 : -1;
        const panel = body.querySelector('#ew-panel-' + button.dataset.ewTab);
        if (panel) panel.hidden = !selected;
      });
      if (focus) target.focus();
    };
    const earnTabNav = body.querySelector('#earnWalletTabs');
    earnTabNav.addEventListener('click', event => {
      const button = event.target.closest('[data-ew-tab]');
      if (button && earnTabNav.contains(button)) selectEarnWalletTab(button.dataset.ewTab);
    });
    earnTabNav.addEventListener('keydown', event => {
      if (!['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) return;
      const active = Array.from(earnTabs).findIndex(b => b.getAttribute('aria-selected') === 'true');
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? earnTabs.length - 1
        : (active + (event.key === 'ArrowRight' ? 1 : -1) + earnTabs.length) % earnTabs.length;
      event.preventDefault();
      selectEarnWalletTab(earnTabs[next].dataset.ewTab, true);
    });
    selectEarnWalletTab(options.focusLeaderboard ? 'community' : 'offers');
    _applyEarnPwaLabels();
    window.ThronosEarnLeaderboard.mount(document.getElementById('earnPwaLeaderboard'), { base: earnBase }).then(() => {
      if (options.focusLeaderboard) document.getElementById('earnPwaLeaderboard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    document.getElementById('earnReferralsBtn').addEventListener('click', showEarnReferrals);
    const openReceiptDetails = (event) => {
      const button = event.target.closest('[data-earn-receipt]');
      if (button) window.ThronosEarnReceipts.open(button.dataset.earnReceipt, { base: earnBase });
    };
    body.addEventListener('click', openReceiptDetails);
    const openEarnActivity = () => {
      const overlay = document.createElement('div');
      overlay.setAttribute('role', 'dialog');
      overlay.setAttribute('aria-modal', 'true');
      overlay.style.cssText = 'position:fixed;inset:0;z-index:10000;background:#070612ee;padding:max(18px,env(safe-area-inset-top)) 14px 18px;overflow:auto;';
      const walletText = me.wallet_address
        ? 'Linked: ' + escHtml(me.wallet_address)
        : 'Not linked yet.';
      const walletAction = me.wallet_address ? '' : `
        <button id="linkEarnWalletFromActivity" class="btn btn--primary" type="button" style="width:100%;padding:9px;margin-top:8px;font-size:.76rem">Link active Thronos wallet</button>
        <div id="earnActivityLinkMessage" style="font-size:.7rem;color:var(--muted);margin-top:6px"></div>`;
      const activityRows = allEntries.length
        ? allEntries.map(renderEntry).join('')
        : '<p style="color:var(--muted);font-size:.82rem">No verified rewards yet.</p>';
      overlay.innerHTML = `
        <div style="max-width:520px;margin:0 auto;background:#17152f;border:1px solid #453b78;border-radius:18px;padding:16px">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px">
            <div><div style="font-size:1.1rem;font-weight:800">⏱ Earn activity</div><div style="color:var(--muted);font-size:.75rem;margin-top:3px">${escHtml(me.email || '')}</div></div>
            <button id="closeEarnActivity" class="btn--icon" type="button" aria-label="Close">×</button>
          </div>
          <div style="display:flex;gap:10px;margin:15px 0">
            <div style="flex:1;background:#0d0a1a;border-radius:9px;padding:10px"><div style="font-size:.66rem;color:var(--muted)">AVAILABLE</div><div style="font-size:1.1rem;color:var(--accent);font-weight:700">${availableText}</div></div>
            <div style="flex:1;background:#0d0a1a;border-radius:9px;padding:10px"><div style="font-size:.66rem;color:var(--muted)">PENDING</div><div style="font-size:1.1rem;color:#e8bf5a;font-weight:700">${pendingText}</div></div>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:9px;margin-bottom:12px;font-size:.73rem">
            <div style="background:#0d0a1a;border-radius:8px;padding:10px"><div style="color:var(--muted);margin-bottom:4px">THRONOS WALLET</div><div>${walletText}</div>${walletAction}</div>
            <div style="background:#0d0a1a;border-radius:8px;padding:10px"><div style="color:var(--muted);margin-bottom:4px">CASH-OUT</div><div>Not enabled yet.</div></div>
          </div>
          <p style="font-size:.74rem;color:var(--muted);line-height:1.45;margin:0 0 10px">Pending receipts remain unavailable until provider clearance.</p>
          <div style="font-size:.7rem;color:var(--muted);letter-spacing:.08em">RECENT REWARDS</div>
          <div style="margin-top:6px">${activityRows}</div>
        </div>`;
      document.body.appendChild(overlay);
      overlay.addEventListener('click', openReceiptDetails);
      overlay.querySelector('#closeEarnActivity').addEventListener('click', () => overlay.remove());
      overlay.addEventListener('click', (event) => { if (event.target === overlay) overlay.remove(); });
      overlay.querySelector('#linkEarnWalletFromActivity')?.addEventListener('click', async (event) => {
        const button = event.currentTarget;
        const message = overlay.querySelector('#earnActivityLinkMessage');
        button.disabled = true;
        if (message) message.textContent = 'Requesting signed wallet proof…';
        try {
          await _linkActiveWalletToEarn(earnBase);
          if (message) message.textContent = 'Wallet linked securely.';
          overlay.remove();
          await showEarn();
        } catch (error) {
          button.disabled = false;
          if (message) message.textContent = 'Could not link wallet: ' + (error.message || 'unknown_error');
        }
      });
    };
    window.__thronosOpenEarnActivity = openEarnActivity;
    document.getElementById('openEarnCenterBtn').addEventListener('click', openEarnActivity);
    document.getElementById('earnAvailableCard').addEventListener('click', openEarnActivity);
    document.getElementById('earnPendingCard').addEventListener('click', openEarnActivity);
    document.getElementById('linkEarnWalletBtn')?.addEventListener('click', async () => {
      const message = document.getElementById('earnPwaMessage');
      message.textContent = 'Requesting wallet proof…';
      try {
        await _linkActiveWalletToEarn(earnBase);
        message.textContent = 'Wallet linked securely.';
        setTimeout(showEarn, 500);
      } catch (error) {
        message.textContent = `Could not link wallet: ${error.message || 'unknown_error'}`;
      }
    });
    const providerDefinitions = {
      cpx: { endpoint: '/api/earn/cpx/offerwall', label: 'CPX Research' },
      pure: { endpoint: '/api/earn/pure/offerwall', label: 'PureSpectrum' },
      timewall: { endpoint: '/api/earn/timewall/offerwall', label: 'TimeWall' },
      train2earn: { endpoint: '/api/earn/t2e/discovery', label: 'Train2Earn · Gym' },
    };
    const openEarnProvider = async (provider, definition) => {
      const message = document.getElementById('earnPwaMessage');
      message.textContent = 'Opening ' + definition.label + '…';
      try {
        await window.ThronosEarnTabs.open(provider, async () => {
          const response = await fetch(earnBase + definition.endpoint, { credentials: 'include' });
          const offerwall = await response.json().catch(() => null);
          if (!response.ok || !offerwall?.ok || !offerwall.url) {
            throw new Error(offerwall?.error || 'provider_unavailable');
          }
          return offerwall.url;
        }, me.earn_user_id);
        message.textContent = definition.label + ' opened in a browser tab. Tap again to return to it.';
      } catch (error) {
        message.textContent = error.message === 'popup_blocked'
          ? 'Allow pop-ups for this site, then tap ' + definition.label + ' again.'
          : definition.label + ' is temporarily unavailable. Your Earn balance remains unchanged.';
      }
    };
    document.querySelectorAll('[data-earn-provider]').forEach(button => {
      button.addEventListener('click', () => {
        const provider = button.dataset.earnProvider;
        const definition = providerDefinitions[provider];
        if (!definition) return;
        if (provider === 'timewall' || provider === 'cpx') {
          const message = document.getElementById('earnPwaMessage');
          message.textContent = 'Opening ' + definition.label + '…';
          window.ThronosEarnTabs.open(provider, async () => {
            const response = await fetch(earnBase + definition.endpoint, { credentials: 'include' });
            const offerwall = await response.json().catch(() => null);
            if (!response.ok || !offerwall?.ok || !offerwall.url) {
              throw new Error(offerwall?.error || 'provider_unavailable');
            }
            return offerwall.url;
          }, me.earn_user_id).then(() => {
            message.textContent = definition.label + ' opened in a browser tab. Tap again to return to it.';
          }).catch(error => {
            message.textContent = error.message === 'popup_blocked'
              ? 'Allow pop-ups for this site, then tap ' + definition.label + ' again.'
              : definition.label + ' is temporarily unavailable. Your Earn balance remains unchanged.';
          });
        } else {
          openEarnProvider(provider, definition);
        }
      });
    });
    try {
      const providerResponse = await fetch(earnBase + '/api/earn/providers', { credentials: 'include' });
      const providerData = await providerResponse.json().catch(() => null);
      for (const provider of (providerData?.providers || [])) {
        const button = document.querySelector('[data-earn-provider="' + provider.id + '"]');
        if (!button) continue;
        const state = button.querySelector('.provider-state');
        if (provider.enabled) {
          button.disabled = false;
          if (state && provider.id === 'train2earn') state.textContent = 'Gym challenges · no automatic THC credit';
          else if (state && provider.id !== 'timewall') state.textContent = 'Available';
        } else {
          button.disabled = true;
          if (state) state.textContent = provider.id === 'pure' ? 'Provider pending' : 'Coming soon';
        }
      }
    } catch (_) {
      // The provider grid remains visible; individual endpoint errors are fail-closed.
    }
    // Staking pools
    try {
      const [poolsRes, posRes] = await Promise.all([
        fetch(`${earnBase}/api/earn/staking/pools`, { credentials: 'include' }),
        fetch(`${earnBase}/api/earn/staking/positions`, { credentials: 'include' }),
      ]);
      const poolsData = await poolsRes.json().catch(() => ({}));
      const posData = await posRes.json().catch(() => ({}));
      const poolsEl = document.getElementById('earnStakingPools');
      if (poolsRes.ok && poolsData?.ok && poolsData.pools?.length) {
        poolsEl.innerHTML = poolsData.pools.map(pool => `
          <div style="background:#0d0a1a;border-radius:9px;padding:10px;margin-bottom:8px">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
              <span style="font-weight:700;font-size:.82rem">${escHtml(pool.label)}</span>
              <span style="font-size:.66rem;background:#f2c14e22;color:#f2c14e;padding:2px 6px;border-radius:99px">${escHtml(pool.token)}</span>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:.72rem;margin-bottom:8px">
              <div style="background:#070612;border-radius:6px;padding:6px"><div style="color:var(--muted);font-size:.62rem">${pool.token === 'THC' ? 'FLEX MODEL APY' : 'ILLUSTRATIVE BASE APY'}</div><div style="color:#55d6a7;font-weight:700">${escHtml(pool.token === 'THC' ? pool.flex_apy : pool.base_apy)}%</div></div>
              <div style="background:#070612;border-radius:6px;padding:6px"><div style="color:var(--muted);font-size:.62rem">${pool.token === 'THC' ? 'FIXED-TERM MODEL APY' : 'ILLUSTRATIVE BOOST'}</div><div style="color:#55d6a7;font-weight:700">${escHtml(pool.token === 'THC' ? pool.base_apy : pool.boosted_apy)}%</div></div>
              <div style="background:#070612;border-radius:6px;padding:6px"><div style="color:var(--muted);font-size:.62rem">STAKED</div><div>${escHtml(pool.total_staked)} ${escHtml(pool.token)}</div></div>
              <div style="background:#070612;border-radius:6px;padding:6px"><div style="color:var(--muted);font-size:.62rem">STAKERS</div><div>${pool.stakers}</div></div>
            </div>
            <div style="font-size:.66rem;color:var(--muted);margin-bottom:8px">APY is a model projection, not accrued or payable yield. ${pool.token === 'THC' ? 'THC stake/unstake fee: 0.09% · Pythia THC reserve.' : 'THR stake paused until signed wallet authorization. Existing THR unstake is fee-free.'}</div>
            ${pool.token === 'THC' ? `
              <label style="display:block;font-size:.7rem;color:#f2c14e;margin:7px 0 4px">Choose your THC lock duration</label>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                <input type="number" step="any" min="${escHtml(pool.min_stake)}" class="pwa-stake-input" data-pool="${escHtml(pool.pool_id)}" placeholder="Amount (${escHtml(pool.token)})" style="flex:1;background:#070612;border:1px solid #453b78;border-radius:6px;color:#fff;padding:7px;font-size:.76rem">
                <select class="pwa-stake-term" data-pool="${escHtml(pool.pool_id)}" aria-label="Lock duration" style="flex:1 1 100%;min-height:42px;background:#070612;color:#fff;border:1px solid #f2c14e;border-radius:6px;font-size:.82rem"><option value="flex">Flex · 3% model APY · withdraw anytime</option><option value="six_months">6 calendar months · locked</option><option value="one_year">1 calendar year · locked</option></select>
                <button class="btn btn--primary pwa-stake-btn" data-pool="${escHtml(pool.pool_id)}" style="padding:7px 12px;font-size:.72rem;white-space:nowrap">Stake</button>
              </div>
              <div style="font-size:.62rem;color:var(--muted);margin-top:3px">Min: ${escHtml(pool.min_stake)} ${escHtml(pool.token)}</div>
              <div class="pwa-stake-msg" data-pool="${escHtml(pool.pool_id)}" style="font-size:.66rem;min-height:14px;margin-top:2px"></div>
            ` : '<div style="font-size:.68rem;color:#e8bf5a;margin-top:4px">THR staking is paused until wallet-signed authorization is available. Existing positions remain visible and can be unstaked.</div>'}
          </div>
        `).join('');
        poolsEl.querySelectorAll('.pwa-stake-btn').forEach(btn => {
          btn.addEventListener('click', async () => {
            const poolId = btn.dataset.pool;
            const input = poolsEl.querySelector(`.pwa-stake-input[data-pool="${poolId}"]`);
            const msg = poolsEl.querySelector(`.pwa-stake-msg[data-pool="${poolId}"]`);
            const amount = (input?.value || '').trim();
            const term = poolsEl.querySelector(`.pwa-stake-term[data-pool="${poolId}"]`)?.value || 'flex';
            if (!amount || isNaN(Number(amount)) || Number(amount) <= 0) {
              if (msg) { msg.textContent = 'Enter a valid amount'; msg.style.color = '#f87171'; }
              return;
            }
            btn.disabled = true;
            try {
              const quoteRes = await fetch(`${earnBase}/api/earn/staking/fee-quote?pool_id=${encodeURIComponent(poolId)}&amount=${encodeURIComponent(amount)}&term=${encodeURIComponent(term)}`, { credentials: 'include', cache: 'no-store' });
              const quote = await quoteRes.json().catch(() => ({}));
              if (!quoteRes.ok || !quote?.ok) throw new Error(quote?.error || 'fee_quote_unavailable');
              const duration = quote.term === 'flex' ? 'Flex: unstake anytime' : `${quote.term === 'six_months' ? '6 calendar months' : '1 calendar year'}: no early unstake; estimated unlock ${new Date(quote.estimated_unlock_at * 1000).toLocaleString()}`;
              if (!window.confirm(`Stake ${quote.amount} ${quote.token}? ${duration}. Illustrative APY: ${quote.illustrative_apy}%, not accrued or payable. Fee: ${quote.fee} ${quote.token} (0.09% to Pythia reserve). Total debit: ${quote.total_debit} ${quote.token}.`)) return;
              const res = await fetch(`${earnBase}/api/earn/staking/stake`, {
                method: 'POST', credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ pool_id: poolId, amount: quote.amount, term: quote.term, accepted_fee: quote.fee, idempotency_key: crypto.randomUUID() }),
              });
              const data = await res.json().catch(() => ({}));
              if (res.ok && data?.ok) {
                if (msg) { msg.textContent = `Staked ${data.amount} ${data.token}!`; msg.style.color = '#55d6a7'; }
                if (input) input.value = '';
                showEarn();
              } else {
                if (msg) { msg.textContent = (data?.error || 'error').replace(/_/g, ' '); msg.style.color = '#f87171'; }
              }
            } catch (error) { if (msg) { msg.textContent = error.message || 'Staking failed. Try again.'; msg.style.color = '#f87171'; }
            } finally { btn.disabled = false; }
          });
        });
      }
      if (posRes.ok && posData?.ok && posData.positions?.length) {
        const posEl = document.getElementById('earnStakingPositions');
        const list = document.getElementById('earnStakingPosList');
        posEl.style.display = '';
        list.innerHTML = posData.positions.map(pos => `
          <div style="background:#0d0a1a;border-radius:8px;padding:9px;margin-bottom:5px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:4px">
            <div>
              <span style="color:#f2c14e;font-weight:700;font-size:.82rem">${escHtml(pos.amount)} ${escHtml(pos.token)}</span>
              <span style="font-size:.66rem;color:#55d6a7;margin-left:6px">Illustrative APY: ${escHtml(pos.apy)}%</span>
              <span style="font-size:.66rem;color:var(--muted);margin-left:6px">Unfunded projection: ${escHtml(pos.projected_rewards)} ${escHtml(pos.token)}</span>
              <span style="font-size:.66rem;color:var(--muted);margin-left:6px">${pos.term === 'six_months' ? '6 months' : pos.term === 'one_year' ? '1 year' : 'Flex'}${pos.unlock_at ? ` · unlock ${new Date(pos.unlock_at * 1000).toLocaleString()}` : ''}</span>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              <span style="font-size:.62rem;padding:2px 6px;border-radius:4px;${pos.status === 'active' ? 'background:#065f4633;color:#34d399' : 'background:#92400e33;color:#fbbf24'}">${escHtml(pos.status)}</span>
              ${pos.status === 'active' ? `<button class="pwa-unstake-btn" data-pos="${escHtml(pos.position_id)}" data-fee="${escHtml(pos.unstake_fee || '0.000000')}" data-token="${escHtml(pos.token)}" data-amount="${escHtml(pos.amount)}" ${pos.unlock_at && Date.now() < pos.unlock_at * 1000 ? 'disabled title="Locked until maturity"' : ''} style="font-size:.62rem;color:#f87171;background:none;border:1px solid #f8717144;border-radius:4px;padding:3px 7px;cursor:pointer">Unstake</button>` : ''}
            </div>
          </div>
        `).join('');
        list.querySelectorAll('.pwa-unstake-btn').forEach(btn => {
          btn.addEventListener('click', async () => {
            if (btn.dataset.token === 'THC' && !window.confirm(`Unstake ${btn.dataset.amount} THC? Fee: ${btn.dataset.fee} THC to Pythia reserve.`)) return;
            btn.disabled = true;
            try {
              const res = await fetch(`${earnBase}/api/earn/staking/unstake`, {
                method: 'POST', credentials: 'include',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ position_id: btn.dataset.pos, accepted_fee: btn.dataset.fee }),
              });
              if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || 'unstake_failed');
              showEarn();
            } catch (error) { alert('Unstake failed: ' + error.message); } finally { btn.disabled = false; }
          });
        });
        const activePositions = posData.positions.filter(p => p.status === 'active');
        if (activePositions.length) {
          const byToken = {};
          for (const pos of activePositions) {
            const t = pos.token || '?';
            if (!byToken[t]) byToken[t] = { staked: 0, rewards: 0 };
            byToken[t].staked += parseFloat(pos.amount) || 0;
            byToken[t].rewards += parseFloat(pos.projected_rewards) || 0;
          }
          const rewardsEl = document.getElementById('earnStakingRewards');
          const rewardsList = document.getElementById('earnStakingRewardsList');
          rewardsEl.style.display = '';
          rewardsList.innerHTML = Object.entries(byToken).map(([token, data]) => `
            <div style="background:#0d0a1a;border-radius:8px;padding:10px;margin-bottom:5px;display:flex;justify-content:space-between;align-items:center">
              <div>
                <div style="font-size:.76rem;color:var(--muted)">${escHtml(token)} staked</div>
                <div style="font-size:.92rem;font-weight:700;color:#f2c14e">${data.staked.toFixed(6)} ${escHtml(token)}</div>
              </div>
              <div style="text-align:right">
                <div style="font-size:.76rem;color:var(--muted)">Unfunded projection · not payable</div>
                <div style="font-size:.92rem;font-weight:700;color:var(--muted)">${data.rewards.toFixed(6)} ${escHtml(token)}</div>
              </div>
            </div>
          `).join('');
        }
      }
    } catch {}
  } catch {
    body.innerHTML = `
      <p style="color:var(--muted);margin:0 0 12px">Earn data could not be loaded. No zero balance is assumed; your wallet and rewards remain unchanged.</p>
      <button class="btn" id="retryEarnLoadBtn" type="button" style="width:100%;padding:10px">Retry Earn data</button>
    `;
    document.getElementById('retryEarnLoadBtn')?.addEventListener('click', showEarn);
  }
}


// ─── Token detail modal ────────────────────────────────────────────────────────

function showTokenDetail(t) {
  const sym   = t.symbol || '?';
  const name  = t.name || sym;
  const bal   = Number(t.balance || 0);
  const color = t.color || '#00ff66';
  const logo  = t.logo_url || t.logo || '';
  const valThr = t.value_in_thr != null ? `${Number(t.value_in_thr).toFixed(4)} THR` : '—';
  const valUsd = t.value_usd != null    ? `$${Number(t.value_usd).toFixed(2)}`        : '—';
  const valBtc = t.value_wbtc != null   ? `₿ ${Number(t.value_wbtc).toFixed(8)}`      : '';
  const logoHtml = logo
    ? `<img src="${logo}" alt="${sym}" style="width:56px;height:56px;border-radius:50%;object-fit:cover" onerror="this.style.display='none'">`
    : `<div style="width:56px;height:56px;border-radius:50%;background:${color}33;border:2px solid ${color};display:flex;align-items:center;justify-content:center;font-size:1.3rem;font-weight:bold;color:${color}">${sym[0]}</div>`;
  const explorerUrl = `https://thronoschain.org/token/${encodeURIComponent(sym)}`;

  // Overlay modal
  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000000aa;z-index:999;display:flex;align-items:flex-end;justify-content:center;';
  overlay.innerHTML = `
    <div style="background:#13112a;border-radius:16px 16px 0 0;width:100%;max-width:480px;padding:20px 20px 32px;box-shadow:0 -4px 24px #00000088">
      <div style="display:flex;align-items:center;gap:14px;margin-bottom:18px">
        ${logoHtml}
        <div>
          <div style="font-size:1.15rem;font-weight:700;color:#fff">${escHtml(name)}</div>
          <div style="color:var(--muted);font-size:.85rem">${sym} · Thronos</div>
        </div>
        <button id="tdClose" style="margin-left:auto;background:none;border:none;color:var(--muted);font-size:1.4rem;cursor:pointer;padding:4px 8px">✕</button>
      </div>

      <div style="background:#0d0a1a;border-radius:10px;padding:14px;margin-bottom:16px">
        <div style="font-size:1.6rem;font-weight:700;color:#fff;margin-bottom:4px">${bal.toFixed(t.decimals ?? 6)} ${sym}</div>
        <div style="color:var(--muted);font-size:.82rem">≈ ${valUsd} · ${valThr}${valBtc ? ' · ' + valBtc : ''}</div>
      </div>

      ${t.description ? `<div style="font-size:.82rem;color:var(--muted);margin-bottom:14px;line-height:1.5">${escHtml(t.description)}</div>` : ''}

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <button id="tdSend" class="btn btn--primary" style="padding:12px">💸 Send</button>
        <a href="${explorerUrl}" target="_blank" id="tdExplore" style="display:flex;align-items:center;justify-content:center;padding:12px;background:var(--card);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:.88rem;text-decoration:none;font-weight:600">⬡ Explore</a>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
  overlay.addEventListener('click', e => { if (e.target === overlay) overlay.remove(); });
  overlay.querySelector('#tdClose').addEventListener('click', () => overlay.remove());
  overlay.querySelector('#tdSend').addEventListener('click', () => {
    overlay.remove();
    showSend(sym);
  });
}

// ─── Tokens screen ────────────────────────────────────────────────────────────

async function showTokens() {
  const address = getActiveAddr();
  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">Token Balances</span>
      </div>
      <div id="tokenList" class="card mt16">
        <p style="color:var(--muted);font-size:.88rem">Loading…</p>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);

  const data = await fetchBalances(address);
  const el = document.getElementById('tokenList');
  if (!el) return;
  el.innerHTML = renderBalances(data);
}

// ─── Send screen ──────────────────────────────────────────────────────────────

// ── WalletConnect — scan QR from ThronosBuilder or paste URI ──────────────────
// Architecture: lightweight custom relay.
// ThronosBuilder generates thrconnect:// URI + QR code → PWA scans → paired.
// Builder posts sign requests → PWA polls, shows approval → user approves.

const WC_POLL_INTERVAL = 4000;
let _wcPollTimer = null;

function showWalletConnect() {
  const address = getActiveAddr();
  // jsQR handles all browsers including iOS Safari — camera access is all we need
  const canScan = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="wcBackBtn">←</button>
        <span class="header__title">⬡ Connect dApp</span>
      </div>

      <!-- Camera scan -->
      ${canScan ? `
      <button class="btn btn--primary" id="scanQrBtn" style="width:100%;padding:14px;font-size:1rem;margin-bottom:14px;display:flex;align-items:center;justify-content:center;gap:8px">
        📷 Scan QR Code
      </button>
      <div style="text-align:center;color:var(--muted);font-size:.82rem;margin-bottom:12px">— or paste URI manually —</div>
      ` : `
      <div style="background:#1a1040;border:1px solid #7c5cbf;border-radius:8px;padding:10px 12px;margin-bottom:12px;font-size:.78rem;color:#b08cf8">
        Camera not available on this browser. Paste the URI from ThronosBuilder below.
      </div>
      `}

      <!-- Manual paste -->
      <div class="card" style="padding:12px;margin-bottom:12px">
        <label style="font-size:.82rem;color:var(--accent);display:block;margin-bottom:6px">Paste connection URI</label>
        <textarea id="wcUri" class="input" rows="3" placeholder="thrconnect://… or wc://…" style="font-family:monospace;font-size:.75rem;resize:none"></textarea>
        <button class="btn btn--primary mt8" id="wcConnectBtn" style="width:100%">🔗 Connect</button>
      </div>

      <!-- Status + pending requests -->
      <div style="background:#0d0a1a;border:1px solid var(--accent);border-radius:8px;padding:12px">
        <div id="wcStatus" style="font-size:.82rem;color:var(--accent);margin-bottom:8px">● Ready to connect</div>
        <div id="wcRequestArea"></div>
      </div>

      <div style="margin-top:12px;padding:10px;background:#0a0a14;border-radius:6px;font-size:.72rem;color:var(--muted)">
        <b style="color:var(--accent)">Wallet:</b><br>
        <span style="font-family:monospace;word-break:break-all">${address}</span>
      </div>
    </div>
  `);

  document.getElementById('wcBackBtn').addEventListener('click', () => {
    if (_wcPollTimer) { clearInterval(_wcPollTimer); _wcPollTimer = null; }
    showWallet();
  });

  if (canScan) {
    document.getElementById('scanQrBtn').addEventListener('click', () => _openQrScanner(address));
  }

  document.getElementById('wcConnectBtn').addEventListener('click', async () => {
    const uri = document.getElementById('wcUri')?.value?.trim();
    if (!uri) return;
    await _handleWcUri(uri, address);
  });

  // Resume polling if already paired this session
  const existingSession = sessionStorage.getItem('thr_wc_session');
  if (existingSession) {
    const statusEl = document.getElementById('wcStatus');
    if (statusEl) statusEl.textContent = `● Connected (session: ${existingSession.slice(0,8)}…)`;
    _startWcPoll(address, existingSession);
  } else {
    _startWcPoll(address, null);
  }
}

// ─── QR Scanner ───────────────────────────────────────────────────────────────

// Generic QR scanner — calls onResult(data) with the raw scanned string
async function _openQrScannerGeneric(onResult) {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 720 } }
    });
  } catch (e) {
    alert('Camera permission denied or unavailable: ' + e.message);
    return;
  }

  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000;z-index:9999;display:flex;flex-direction:column;align-items:center;justify-content:center;';
  overlay.innerHTML = `
    <div style="position:relative;width:min(100vw,480px);max-height:60vh;overflow:hidden;border-radius:10px">
      <video id="qrVideo2" autoplay playsinline muted style="width:100%;display:block"></video>
      <div style="position:absolute;inset:0;pointer-events:none">
        <div style="position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:200px;height:200px;
                    border:3px solid #f5c842;border-radius:12px;
                    box-shadow:0 0 0 4000px rgba(0,0,0,.55)"></div>
      </div>
    </div>
    <p style="color:#fff;margin:16px 0 8px;font-size:.9rem;text-align:center">Scan a QR code</p>
    <button id="cancelScanBtn2" style="padding:10px 28px;background:#222;color:#fff;border:1px solid #555;border-radius:8px;font-size:.9rem;cursor:pointer">Cancel</button>
  `;
  document.body.appendChild(overlay);

  const video = overlay.querySelector('#qrVideo2');
  video.srcObject = stream;

  const stopScan = () => { stream.getTracks().forEach(t => t.stop()); overlay.remove(); };
  overlay.querySelector('#cancelScanBtn2').addEventListener('click', stopScan);

  let _jsQR = window.jsQR || null;
  if (!_jsQR) {
    await new Promise((resolve) => {
      const s = document.createElement('script');
      s.src = 'https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.min.js';
      s.onload = () => { _jsQR = window.jsQR; resolve(); };
      s.onerror = () => resolve();
      document.head.appendChild(s);
    });
  }

  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d');

  // Some browsers expose the BarcodeDetector API but throw at construction
  // or detect()-time (e.g. missing OS-level qr_code format support). If we
  // silently swallow that every frame and keep retrying the same broken
  // path, the scanner runs forever without ever falling back to jsQR. Once
  // BarcodeDetector fails, disable it permanently for this scan session.
  let barcodeDetectorOk = ('BarcodeDetector' in window);
  const scanLoop = async () => {
    if (!overlay.isConnected) return;
    let handled = false;
    if (barcodeDetectorOk) {
      try {
        const codes = await new BarcodeDetector({ formats: ['qr_code'] }).detect(video);
        for (const c of codes) { if (c.rawValue) { stopScan(); onResult(c.rawValue); return; } }
        handled = true;
      } catch (_) {
        barcodeDetectorOk = false;
      }
    }
    if (!handled && _jsQR && video.readyState >= 2) {
      try {
        const w = video.videoWidth || 640, h = video.videoHeight || 480;
        canvas.width = w; canvas.height = h;
        ctx.drawImage(video, 0, 0, w, h);
        const img = ctx.getImageData(0, 0, w, h);
        // attemptBoth: ThronosBuilder's QR uses inverted colors (white modules on
        // dark background), which 'dontInvert' cannot decode.
        const res = _jsQR(img.data, img.width, img.height, { inversionAttempts: 'attemptBoth' });
        if (res?.data) { stopScan(); onResult(res.data); return; }
      } catch (_) {}
    }
    requestAnimationFrame(scanLoop);
  };
  video.addEventListener('loadedmetadata', () => requestAnimationFrame(scanLoop));
  if (video.readyState >= 2) requestAnimationFrame(scanLoop);
}

// Scan a recipient address (THR address or anything) and deliver it to a callback
function _openQrScannerForAddress(onAddress) {
  _openQrScannerGeneric((data) => {
    // If it looks like a THR address, use it directly
    if (/^THR[A-Za-z0-9]{30,60}$/.test(data.trim())) {
      onAddress(data.trim());
    } else {
      // Ask user if they want to use the scanned value anyway
      if (confirm(`Scanned: ${data.slice(0, 60)}${data.length > 60 ? '…' : ''}\n\nUse as recipient address?`)) {
        onAddress(data.trim());
      }
    }
  });
}

async function _openQrScanner(address) {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 720 } }
    });
  } catch (e) {
    alert('Camera permission denied or unavailable: ' + e.message);
    return;
  }

  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000;z-index:9999;display:flex;flex-direction:column;align-items:center;justify-content:center;';
  overlay.innerHTML = `
    <div style="position:relative;width:min(100vw,480px);max-height:60vh;overflow:hidden;border-radius:10px">
      <video id="qrVideo" autoplay playsinline muted style="width:100%;display:block"></video>
      <!-- Viewfinder overlay -->
      <div style="position:absolute;inset:0;pointer-events:none">
        <div style="position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);width:200px;height:200px;
                    border:3px solid var(--accent,#00ff66);border-radius:12px;
                    box-shadow:0 0 0 4000px rgba(0,0,0,.55)"></div>
      </div>
    </div>
    <p style="color:#fff;margin:16px 0 8px;font-size:.9rem;text-align:center">
      Aim the QR code at the box above
    </p>
    <button id="cancelScanBtn" style="padding:10px 28px;background:#222;color:#fff;border:1px solid #555;border-radius:8px;font-size:.9rem;cursor:pointer">Cancel</button>
  `;
  document.body.appendChild(overlay);

  const video = overlay.querySelector('#qrVideo');
  video.srcObject = stream;

  const stopScan = () => {
    stream.getTracks().forEach(t => t.stop());
    overlay.remove();
  };

  overlay.querySelector('#cancelScanBtn').addEventListener('click', stopScan);

  // Load jsQR dynamically as a universal fallback (works on iOS Safari, all browsers)
  let _jsQR = window.jsQR || null;
  if (!_jsQR) {
    await new Promise((resolve) => {
      const s = document.createElement('script');
      s.src = 'https://cdn.jsdelivr.net/npm/jsqr@1.4.0/dist/jsQR.min.js';
      s.onload = () => { _jsQR = window.jsQR; resolve(); };
      s.onerror = () => resolve(); // proceed even if CDN fails
      document.head.appendChild(s);
    });
  }

  const _scanCanvas = document.createElement('canvas');
  const _scanCtx = _scanCanvas.getContext('2d');

  // See _openQrScannerGeneric for why BarcodeDetector failures must
  // permanently fall back to jsQR rather than being retried every frame.
  let _barcodeDetectorOk = ('BarcodeDetector' in window);
  const _scanLoop = async () => {
    if (!overlay.isConnected) return;
    let _handled = false;
    if (_barcodeDetectorOk) {
      try {
        // Native API (Chrome Android, Chrome desktop)
        const detector = new BarcodeDetector({ formats: ['qr_code'] });
        const codes = await detector.detect(video);
        for (const code of codes) {
          if (code.rawValue) { stopScan(); await _handleWcUri(code.rawValue, address); return; }
        }
        _handled = true;
      } catch (_) {
        _barcodeDetectorOk = false;
      }
    }
    if (!_handled && _jsQR && video.readyState >= 2) {
      // jsQR canvas decode — works on iOS Safari, Firefox, all browsers
      try {
        const w = video.videoWidth || 640;
        const h = video.videoHeight || 480;
        _scanCanvas.width = w;
        _scanCanvas.height = h;
        _scanCtx.drawImage(video, 0, 0, w, h);
        const imgData = _scanCtx.getImageData(0, 0, w, h);
        // attemptBoth: ThronosBuilder's QR uses inverted colors (white modules on
        // dark background), which 'dontInvert' cannot decode.
        const result = _jsQR(imgData.data, imgData.width, imgData.height, { inversionAttempts: 'attemptBoth' });
        if (result && result.data) {
          stopScan();
          await _handleWcUri(result.data, address);
          return;
        }
      } catch (_) {}
    } else if (!_handled && !_barcodeDetectorOk && !_jsQR) {
      // Neither native detector nor jsQR is usable — fall back to paste UI
      stopScan();
      alert('Camera QR scan unavailable. Please copy the URI from ThronosBuilder and paste it below.');
      return;
    }
    requestAnimationFrame(_scanLoop);
  };

  video.addEventListener('loadedmetadata', () => requestAnimationFrame(_scanLoop));
  // Start scan loop immediately if video is already ready
  if (video.readyState >= 2) requestAnimationFrame(_scanLoop);
}

// ─── dApp approval (requires PIN/Face ID before connection) ────────────────────

async function requestDappApproval(dappName) {
  return new Promise((resolve) => {
    const address = getActiveAddr();
    const fid = LS.getObj(`thr_fid_${address}`);
    const hasFid = !!(fid?.credId);

    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.92);z-index:9999;display:flex;align-items:center;justify-content:center;';
    overlay.innerHTML = `
      <div style="background:#0d0a1a;border-radius:12px;padding:24px;max-width:320px;text-align:center;border:1px solid #2a2050">
        <div style="font-size:2rem;margin-bottom:12px">🔐</div>
        <p style="font-size:1.1rem;font-weight:600;color:#fff;margin-bottom:6px">Approve dApp Connection</p>
        <p style="color:var(--muted);font-size:.9rem;margin-bottom:20px">Connecting to <strong>${escHtml(dappName)}</strong></p>
        ${hasFid ? `<button class="btn btn--faceid" id="fidApproveBtn" style="margin-bottom:12px;width:100%">${fidSvg()} Approve with Face ID</button><div class="divider">or</div>` : ''}
        <div style="width:100%;display:flex;flex-direction:column;gap:8px;margin-bottom:12px">
          <input type="password" id="pinApproveInput" class="input" placeholder="Enter PIN" autocomplete="current-password">
          <button class="btn btn--primary" id="pinApproveBtn">Approve with PIN</button>
        </div>
        <button class="btn btn--ghost" id="cancelApproveBtn" style="width:100%">Cancel</button>
      </div>
    `;
    document.body.appendChild(overlay);

    const closeOverlay = (result) => { overlay.remove(); resolve(result); };

    overlay.querySelector('#cancelApproveBtn')?.addEventListener('click', () => closeOverlay(false));
    overlay.querySelector('#pinApproveInput')?.addEventListener('keydown', e => {
      if (e.key === 'Enter') overlay.querySelector('#pinApproveBtn')?.click();
    });

    overlay.querySelector('#fidApproveBtn')?.addEventListener('click', async () => {
      try {
        const fid = LS.getObj(`thr_fid_${address}`);
        const env = LS.getObj(`thr_env_${address}`);
        if (!fid?.credId || !env) throw new Error('Face ID not available');
        const privHex = await unwrapFromSession(address, env);
        if (privHex) { closeOverlay(true); return; }
        throw new Error('Face ID unlock failed');
      } catch (err) {
        if (err.name === 'NotAllowedError') {
          closeOverlay(false);
        } else {
          alert('Face ID failed: ' + (err.message || 'try PIN instead'));
        }
      }
    });

    overlay.querySelector('#pinApproveBtn')?.addEventListener('click', async () => {
      const pin = overlay.querySelector('#pinApproveInput')?.value?.trim();
      if (!pin) { alert('Enter your PIN'); return; }
      try {
        const acc = getAccount(address);
        if (!acc) throw new Error('Account not found');
        const kit = typeof acc.kit === 'string' ? JSON.parse(acc.kit) : acc.kit;
        const encBlob = kit.encrypted_private_key_backup ?? kit.wallet_v1_encrypted_priv ?? kit.encrypted_private_key ?? kit.enc_key;
        const privHex = await decryptBlob(encBlob, pin);
        closeOverlay(true);
      } catch {
        alert('Wrong PIN — please try again');
      }
    });
  });
}

// ─── URI handler ──────────────────────────────────────────────────────────────

async function _handleWcUri(uri, address) {
  const statusEl = document.getElementById('wcStatus');
  const setStatus = t => { if (statusEl) statusEl.textContent = t; };

  // thrconnect://SESSION_ID?relay=URL&dapp=NAME
  if (uri.startsWith('thrconnect://')) {
    const withoutProto = uri.slice('thrconnect://'.length);
    const [sessionId, queryStr] = withoutProto.split('?');
    const params = new URLSearchParams(queryStr || '');
    const dapp   = params.get('dapp') || 'dApp';

    // Require PIN/Face ID authentication before approving the connection
    const approved = await requestDappApproval(dapp);
    if (!approved) {
      setStatus(`⚠️ Connection cancelled`);
      return;
    }

    setStatus(`🔗 Pairing with ${dapp}…`);
    try {
      const r = await fetch(`${API_WRITE}/api/wallet/wc/pair`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ address, session_id: sessionId, dapp })
      });
      const d = await r.json().catch(() => ({}));
      if (d.ok) {
        sessionStorage.setItem('thr_wc_session', sessionId);
        setStatus(`✅ Connected to ${dapp} — awaiting requests`);
        _startWcPoll(address, sessionId);
      } else {
        setStatus(`⚠️ Pair failed: ${d.error || 'unknown'}`);
      }
    } catch (e) {
      setStatus(`⚠️ Network error: ${e.message}`);
    }
    return;
  }

  // wc:// (standard WalletConnect v2)
  if (uri.startsWith('wc:')) {
    const topic = uri.split('@')[0].replace('wc:', '');

    // Require PIN/Face ID authentication before approving the connection
    const approved = await requestDappApproval('WalletConnect dApp');
    if (!approved) {
      setStatus(`⚠️ Connection cancelled`);
      return;
    }

    setStatus(`🔗 WC pairing: ${topic.slice(0,8)}…`);
    try {
      const r = await fetch(`${API_WRITE}/api/wallet/wc/pair`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ address, wc_uri: uri, topic })
      });
      const d = await r.json().catch(() => ({}));
      if (d.ok) {
        sessionStorage.setItem('thr_wc_session', d.session_id || topic);
        setStatus(`✅ Paired — waiting for sign requests`);
        _startWcPoll(address, d.session_id || topic);
      } else {
        setStatus(`⚠️ Pair failed: ${d.error || 'unknown'}`);
      }
    } catch (e) {
      setStatus(`⚠️ Error: ${e.message}`);
    }
    return;
  }

  // thronos://login?challenge_id=...&nonce=...&audience=...&ts=...
  if (uri.startsWith('thronos://login')) {
    await _handleLoginQr(uri, address);
    return;
  }

  alert('Unknown URI format. Expected thrconnect://, thronos://login, or wc://');
}

// ─── Login QR handler — thronos://login?challenge_id=...&nonce=...&audience=...&ts=... ──
async function _handleLoginQr(uri, address) {
  const params = new URLSearchParams(uri.split('?')[1] || '');
  const challengeId = params.get('challenge_id');
  const nonce = params.get('nonce');
  const audience = params.get('audience');
  const ts = params.get('ts');

  if (!challengeId || !nonce || !audience) {
    alert('Invalid login QR — missing challenge parameters.');
    return;
  }

  const challengeResponse = {
    audience: audience,
    challenge_id: challengeId,
    nonce: nonce,
    timestamp: ts || String(Math.floor(Date.now() / 1000)),
    type: 'thronos_api_login',
    version: '1',
  };

  let signature, public_key;

  const ws = window.walletSession;
  if (ws && ws.signLoginChallenge && !(ws.isLocked && ws.isLocked())) {
    try {
      const result = await ws.signLoginChallenge(challengeResponse);
      signature = result.signature;
      public_key = result.public_key;
    } catch (e) {
      if (e.message !== 'wallet_locked') { alert('Login signing failed: ' + e.message); return; }
    }
  }

  if (!signature && _pwaSigningCtx?.privHex) {
    const approved = await requireTxApproval({ action: 'Login', address, lines: [{ label: 'Audience', value: audience }] });
    if (!approved) return;
    try {
      const { secp256k1, sha256 } = await _loadNobleLibs();
      const privBytes = hexToBytes(_pwaSigningCtx.privHex.replace(/^0x/, ''));
      const pubBytes = secp256k1.getPublicKey(privBytes, true);
      const fields = Object.keys(challengeResponse).sort();
      const canonical = '{' + fields.map(k => `"${k}":${JSON.stringify(String(challengeResponse[k]))}`).join(',') + '}';
      const hash = sha256(new TextEncoder().encode(canonical));
      const sig = typeof secp256k1.sign === 'function'
        ? secp256k1.sign(hash, privBytes, { lowS: true })
        : await secp256k1.signAsync(hash, privBytes, { lowS: true });
      signature = sig.toDERHex();
      public_key = bytesToHex(pubBytes);
    } catch (e) { alert('Signing failed: ' + e.message); return; }
  }

  if (!signature) {
    alert('Wallet is locked — unlock first to approve login.');
    return;
  }

  try {
    const resp = await fetch(`${API_WRITE}/api/auth/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ challenge_response: challengeResponse, signature, public_key }),
    });
    const data = await resp.json();
    if (data.ok) {
      alert(`Logged in as ${(data.address || address).slice(0, 14)}...\nPledge: ${data.pledge_ok ? 'Active' : 'Not pledged'}`);
    } else {
      alert('Login failed: ' + (data.detail || data.error || 'Unknown error'));
    }
  } catch (e) {
    alert('Login request failed: ' + e.message);
  }
}

function _startWcPoll(address, sessionId) {
  if (_wcPollTimer) clearInterval(_wcPollTimer);
  _wcPollTimer = setInterval(() => _checkWcRequests(address, sessionId), WC_POLL_INTERVAL);
  _checkWcRequests(address, sessionId); // immediate first check
}

async function _checkWcRequests(address, sessionId) {
  const reqArea  = document.getElementById('wcRequestArea');
  const statusEl = document.getElementById('wcStatus');
  if (!reqArea) { clearInterval(_wcPollTimer); return; }
  try {
    const url = `${API_WRITE}/api/wallet/wc/requests?address=${encodeURIComponent(address)}`
              + (sessionId ? `&session=${encodeURIComponent(sessionId)}` : '');
    const r = await fetch(url);
    if (!r.ok) return;
    const d = await r.json().catch(() => ({}));
    const requests = d.requests || [];
    if (!requests.length) {
      if (statusEl && !statusEl.textContent.includes('Connected') && !statusEl.textContent.includes('Paired')) {
        statusEl.textContent = '● Ready — no pending requests';
      }
      reqArea.innerHTML = '';
      return;
    }
    if (statusEl) statusEl.textContent = `🔔 ${requests.length} request(s) need your approval`;
    reqArea.innerHTML = requests.map(req => {
      const p = req.payload || {};
      const toShort = p.to ? p.to.slice(0,12) + '…' : '—';
      const amtLine = p.amount ? `<div style="font-size:1rem;font-weight:700;color:#fff;margin:6px 0">${p.amount} ${p.token || 'THR'}</div>` : '';
      const toLine  = p.to    ? `<div style="font-size:.72rem;color:var(--muted)">To: <span style="font-family:monospace">${toShort}</span></div>` : '';
      return `
      <div style="background:#0d0a1a;border:2px solid #7c5cbf;border-radius:10px;padding:12px;margin-bottom:8px">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <div style="font-size:.78rem;color:#b08cf8;font-weight:600">${escHtml(req.dapp || 'dApp')} — ${escHtml(req.action || 'Sign Request')}</div>
          <div style="font-size:.7rem;color:var(--muted)">${new Date((req.ts || Date.now() / 1000) * 1000).toLocaleTimeString()}</div>
        </div>
        ${amtLine}${toLine}
        <div style="display:flex;gap:8px;margin-top:10px">
          <button class="btn btn--primary" style="flex:2;padding:10px;font-size:.85rem" onclick="_approveWcRequest('${escHtml(req.id)}', '${escHtml(address)}')">
            🔐 Approve
          </button>
          <button class="btn btn--ghost" style="flex:1;padding:10px;font-size:.85rem;color:#ff6b6b;border-color:#ff6b6b" onclick="_rejectWcRequest('${escHtml(req.id)}', '${escHtml(address)}')">
            ✗ Reject
          </button>
        </div>
      </div>`;
    }).join('');
  } catch { /* network error — retry next tick */ }
}

async function _approveWcRequest(requestId, address) {
  const approved = await requireTxApproval({
    action: 'dApp Connect',
    address,
    lines: [{ label: 'Request', value: requestId }],
  });
  if (!approved) return;

  const sessionKey = sessionStorage.getItem(`thr_sk_${address}`);
  if (!sessionKey) {
    const reqArea = document.getElementById('wcRequestArea');
    if (reqArea) {
      const el = reqArea.querySelector(`[onclick*="${requestId}"]`)?.closest('div[style]');
      if (el) el.querySelector('div:last-child').innerHTML = '<span style="color:#f88">Wallet locked — unlock first.</span>';
    }
    return;
  }

  try {
    const r = await fetch(`${API_WRITE}/api/wallet/wc/approve`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request_id: requestId, address, session_key: sessionKey })
    });
    const d = await r.json().catch(() => ({}));
    if (d.ok) {
      const reqArea = document.getElementById('wcRequestArea');
      if (reqArea) {
        const el = reqArea.querySelector(`[onclick*="${requestId}"]`)?.closest('div[style]');
        if (el) { el.style.border = '1px solid #4a8a2a'; el.querySelector('div:last-child').innerHTML = '✅ Approved & signed'; }
      }
    } else {
      const reqArea = document.getElementById('wcRequestArea');
      if (reqArea) {
        const el = reqArea.querySelector(`[onclick*="${requestId}"]`)?.closest('div[style]');
        if (el) el.querySelector('div:last-child').innerHTML = `<span style="color:#f88">Failed: ${d.error || 'unknown'}</span>`;
      }
    }
  } catch(e) {
    const reqArea = document.getElementById('wcRequestArea');
    if (reqArea) {
      const el = reqArea.querySelector(`[onclick*="${requestId}"]`)?.closest('div[style]');
      if (el) el.querySelector('div:last-child').innerHTML = `<span style="color:#f88">Network error</span>`;
    }
  }
}

async function _rejectWcRequest(requestId, address) {
  await fetch(`${API_WRITE}/api/wallet/wc/reject`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ request_id: requestId, address })
  }).catch(() => {});
  _checkWcRequests(address, sessionStorage.getItem('thr_wc_session'));
}

// ─── Multi-chain portfolio ────────────────────────────────────────────────────

async function showMultiChain() {
  const address = getActiveAddr();
  const { privHex } = unlocked.get(address) || {};
  let btcAddr = privHex ? await _fetchBtcAddress(privHex, address) : '';

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">🌐 Networks</span>
        <button class="btn--icon" id="refreshCcBtn" title="Refresh balances">↻</button>
      </div>
      <div style="padding:0 12px">
        <div id="evmAddrRow" style="display:none;background:#12122a;border:1px solid #2a2050;border-radius:8px;padding:10px 12px;margin-bottom:12px">
          <div style="font-size:.7rem;color:var(--muted);text-transform:uppercase;letter-spacing:1px;margin-bottom:4px">EVM Address (ETH / BNB / L2)</div>
          <div id="evmAddrVal" style="font-family:monospace;font-size:.75rem;color:#b08cf8;word-break:break-all"></div>
          <button id="copyEvmBtn" class="btn btn--ghost" style="margin-top:6px;padding:3px 10px;font-size:.72rem">📋 Copy</button>
        </div>
        <div id="ccBalances" style="display:flex;flex-direction:column;gap:8px">
          <div style="color:var(--muted);text-align:center;padding:32px 0">⏳ Fetching cross-chain balances…</div>
        </div>
        <div style="margin-top:16px;background:#1a1040;border:1px solid #7c5cbf;border-radius:12px;padding:14px">
          <div style="font-size:.88rem;font-weight:700;color:#fff;margin-bottom:6px">⚡ Instant Bridge → Thronos</div>
          <div style="font-size:.78rem;color:var(--muted);margin-bottom:10px">Convert BTC or ETH to WBTC on Thronos in minutes</div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
            <button class="btn btn--primary" id="btcBridgeBtn" style="padding:10px;font-size:.82rem">₿ BTC → WBTC</button>
            <button class="btn btn--ghost" id="ethBridgeBtn" style="padding:10px;font-size:.82rem">Ξ ETH → Bridge</button>
          </div>
        </div>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);
  document.getElementById('btcBridgeBtn').addEventListener('click', () => showBridge('BTC', 'WBTC'));
  document.getElementById('ethBridgeBtn').addEventListener('click', () => showBridge('ETH', 'THR'));

  const renderCc = async () => {
    const el = document.getElementById('ccBalances');
    if (!el) return;
    if (!privHex) {
      el.innerHTML = '<div style="color:#ff6b6b;text-align:center;padding:24px 0">Wallet locked — unlock to view balances</div>';
      return;
    }
    el.innerHTML = '<div style="color:var(--muted);text-align:center;padding:24px 0">⏳ Loading…</div>';
    const bal = await _fetchAllChainBalances(privHex, btcAddr);

    if (bal.evmAddr) {
      document.getElementById('evmAddrRow').style.display = '';
      document.getElementById('evmAddrVal').textContent = bal.evmAddr;
      document.getElementById('copyEvmBtn').addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(bal.evmAddr); } catch {}
        const b = document.getElementById('copyEvmBtn');
        if (b) { b.textContent = '✓ Copied'; setTimeout(() => { if(b) b.textContent = '📋 Copy'; }, 2000); }
      });
    }

    const fmt = (v, d=8) => v == null ? '—' : v === 0 ? (0).toFixed(d) : v.toFixed(d);
    const chains = [
      { icon:'₿', label:'Bitcoin',         sym:'BTC',  val:bal.btc,      color:'#f7931a', net:'bitcoin',  addr:btcAddr },
      { icon:'Ξ', label:'Ethereum',         sym:'ETH',  val:bal.eth,      color:'#627eea', net:'ethereum', addr:bal.evmAddr },
      { icon:'🔶',label:'BNB Chain',        sym:'BNB',  val:bal.bnb,      color:'#f3ba2f', net:'bnb',      addr:bal.evmAddr },
      { icon:'₮', label:'USDT on BNB',      sym:'USDT', val:bal.usdtBnb,  color:'#26a17b', net:'bnb',      addr:bal.evmAddr },
      { icon:'🔵',label:'Arbitrum',          sym:'ETH',  val:bal.arb,      color:'#28a0f0', net:'arbitrum', addr:bal.evmAddr },
      { icon:'₮', label:'USDT on Arbitrum', sym:'USDT', val:bal.usdtArb,  color:'#26a17b', net:'arbitrum', addr:bal.evmAddr },
      { icon:'⬛',label:'Optimism',          sym:'ETH',  val:bal.op,       color:'#ff0420', net:'optimism', addr:bal.evmAddr },
      { icon:'⬛',label:'Base',              sym:'ETH',  val:bal.base,     color:'#0052ff', net:'base',     addr:bal.evmAddr },
      { icon:'$', label:'USDC on Base',      sym:'USDC', val:bal.usdcBase, color:'#2775ca', net:'base',     addr:bal.evmAddr },
      { icon:'$', label:'USDC on Arbitrum',   sym:'USDC', val:bal.usdcArb,  color:'#2775ca', net:'arbitrum', addr:bal.evmAddr },
    ];

    el.innerHTML = chains.map(c => `
      <div style="background:#12122a;border:1px solid #2a2050;border-radius:10px;padding:11px 13px;display:flex;align-items:center;gap:10px">
        <div style="width:36px;height:36px;border-radius:50%;background:${c.color}20;border:1px solid ${c.color}40;display:flex;align-items:center;justify-content:center;font-size:1rem;flex-shrink:0">${c.icon}</div>
        <div style="flex:1;min-width:0">
          <div style="font-size:.84rem;font-weight:700;color:#fff">${c.label}</div>
          ${c.addr ? `<div style="font-size:.68rem;color:var(--muted);font-family:monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${c.addr.slice(0,14)}…${c.addr.slice(-5)}</div>` : ''}
        </div>
        <div style="text-align:right;flex-shrink:0">
          <div style="font-size:.88rem;font-weight:700;color:${c.val ? '#fff' : 'var(--muted)'}">${fmt(c.val)} ${c.sym}</div>
          ${(c.val && c.val > 0) ? `<button onclick="showBridge('${c.sym}','WBTC')" style="font-size:.68rem;padding:2px 7px;margin-top:3px;background:#2a1a4a;border:1px solid #7c5cbf;color:#b08cf8;border-radius:4px;cursor:pointer">Bridge→</button>` : ''}
        </div>
      </div>`).join('');
  };

  await renderCc();
  document.getElementById('refreshCcBtn')?.addEventListener('click', renderCc);
}

// ─── Bridge screen ─────────────────────────────────────────────────────────────

// ─── USDT-on-BNB-Chain Pledge (PWA/mobile only) ────────────────────────────

async function showUsdtPledge(address) {
  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="logo--sm thr-brand thr-brand--small">${THR_COIN_MARK}<span>THR</span></span>
        <span style="width:32px"></span>
      </div>
      <h2 style="font-size:1.1rem;margin-top:8px">💵 USDT Pledge (BNB Chain)</h2>
      <p style="color:var(--muted);font-size:.85rem">Send USDT (BEP20) on Binance Smart Chain to the vault below. Once confirmed, your THR equivalent is credited automatically — half is paired into the THR/USDT liquidity pool. Minimum pledge applies.</p>

      <div id="pledgeQuoteArea" class="card" style="padding:12px;margin-bottom:10px">
        <div style="color:var(--muted);font-size:.85rem">Loading vault details…</div>
      </div>

      <div class="card" style="padding:12px;margin-bottom:10px">
        <h3 style="font-size:.95rem;margin-bottom:6px">1. Register your sending BNB address</h3>
        <p style="color:var(--muted);font-size:.8rem">Enter the BNB/BEP20 address you'll send USDT FROM — this links your pledge to your THR wallet.</p>
        <input type="text" id="bnbAddrInput" class="input" placeholder="0x... (your BNB sending address)" autocomplete="off">
        <button class="btn btn--primary mt8" id="bnbRegisterBtn">Register Address</button>
        <div id="bnbRegisterMsg" style="margin-top:8px;font-size:.82rem"></div>
      </div>

      <div id="pledgeErr" class="banner banner--error hidden"></div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);

  // Load quote (vault address, contract, min, rate)
  try {
    const r = await fetch(`${API_WRITE}/api/pledge/bnb/quote`);
    const d = await r.json().catch(() => ({}));
    const quoteEl = document.getElementById('pledgeQuoteArea');
    if (r.ok && d.ok !== false) {
      quoteEl.innerHTML = `
        <div style="font-size:.78rem;color:var(--muted);margin-bottom:4px">Send USDT (BEP20) to:</div>
        <div style="font-family:monospace;font-size:.82rem;color:var(--accent);word-break:break-all;background:#0d0a1a;border-radius:6px;padding:8px;margin-bottom:8px" id="vaultAddrLine">${d.vault_address || '—'}</div>
        <button class="btn btn--ghost" id="copyVaultBtn" style="font-size:.75rem;padding:4px 10px;margin-bottom:8px">Copy Address</button>
        <div style="font-size:.78rem;color:var(--muted)">Token contract: <span style="font-family:monospace">${d.token_contract || '—'}</span></div>
        <div style="font-size:.78rem;color:var(--muted)">Network: ${d.chain || 'BNB Smart Chain (BEP20)'}</div>
        <div style="font-size:.78rem;color:var(--muted)">Minimum pledge: ${d.min_usdt ?? 10} USDT</div>
        <div style="font-size:.78rem;color:var(--muted)">Rate: 1 USDT ≈ ${d.usdt_thr_rate ?? 100} THR</div>
      `;
      document.getElementById('copyVaultBtn')?.addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(d.vault_address || ''); } catch {}
        const b = document.getElementById('copyVaultBtn');
        if (b) { b.textContent = '✓ Copied'; setTimeout(() => { if (b) b.textContent = 'Copy Address'; }, 1500); }
      });
    } else {
      quoteEl.innerHTML = `<div style="color:#ff6b6b;font-size:.85rem">Pledge vault not configured yet. Try again later.</div>`;
    }
  } catch (e) {
    document.getElementById('pledgeQuoteArea').innerHTML = `<div style="color:#ff6b6b;font-size:.85rem">Network error loading vault details.</div>`;
  }

  document.getElementById('bnbRegisterBtn').addEventListener('click', async () => {
    const bnbAddr = document.getElementById('bnbAddrInput')?.value?.trim();
    const msgEl = document.getElementById('bnbRegisterMsg');
    const errEl = document.getElementById('pledgeErr');
    errEl.classList.add('hidden');
    msgEl.textContent = '';
    if (!bnbAddr || !/^0x[a-fA-F0-9]{40}$/.test(bnbAddr)) {
      errEl.textContent = 'Enter a valid BNB (0x...) address';
      errEl.classList.remove('hidden');
      return;
    }
    const btn = document.getElementById('bnbRegisterBtn');
    btn.disabled = true; btn.textContent = 'Registering…';
    try {
      const r = await fetch(`${API_WRITE}/api/pledge/bnb/register`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ thr_address: address, bnb_address: bnbAddr })
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || d.ok === false) {
        errEl.textContent = 'Registration failed: ' + (d.error || 'unknown');
        errEl.classList.remove('hidden');
        return;
      }
      msgEl.style.color = '#4ade80';
      msgEl.textContent = '✅ Address registered. Send USDT from this address to the vault above — THR will be credited once confirmed (~5 min).';
    } catch (e) {
      errEl.textContent = 'Network error: ' + e.message;
      errEl.classList.remove('hidden');
    } finally {
      btn.disabled = false; btn.textContent = 'Register Address';
    }
  });
}

const _BRIDGE_PAIRS = [
  { from:'BTC',  to:'WBTC', fee:0.1,  time:'~5 min',  label:'₿ BTC → WBTC',  available:true },
  { from:'WBTC', to:'BTC',  fee:0.1,  time:'~15 min', label:'WBTC → ₿ BTC',  available:true },
  { from:'THR',  to:'WBTC', fee:0.1,  time:'~2 min',  label:'THR → WBTC',    available:true },
  { from:'ETH',  to:'THR',  fee:0.2,  time:'~10 min', label:'Ξ ETH → THR',   available:false },
  { from:'BNB',  to:'THR',  fee:0.15, time:'~8 min',  label:'🔶 BNB → THR',  available:false },
];

async function showBridge(fromToken = 'BTC', toToken = 'WBTC') {
  const address = getActiveAddr();
  const { privHex } = unlocked.get(address) || {};
  let activePair = _BRIDGE_PAIRS.find(p => p.from === fromToken && p.to === toToken) || _BRIDGE_PAIRS[0];

  const pairBtns = _BRIDGE_PAIRS.map((p, i) => {
    const isActive = p.from === fromToken && p.to === toToken;
    return `<button class="bridge-pair-btn${isActive?' bpb-active':''}" data-from="${p.from}" data-to="${p.to}"
      style="background:${isActive?'#1a1040':'#0d0d1a'};border:1px solid ${isActive?'#7c5cbf':'#2a2050'};
      border-radius:10px;padding:11px 13px;display:flex;align-items:center;justify-content:space-between;
      cursor:${p.available?'pointer':'not-allowed'};color:${p.available?'#fff':'#555'}">
      <span style="font-size:.86rem;font-weight:600">${p.label}</span>
      <span style="font-size:.72rem;color:${p.available?'#b08cf8':'#555'}">${p.available?p.fee+'% · '+p.time:'Coming soon'}</span>
    </button>`;
  }).join('');

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">⚡ Bridge</span>
        <span style="width:36px"></span>
      </div>
      <div style="padding:0 12px;display:flex;flex-direction:column;gap:10px">
        <div style="display:flex;flex-direction:column;gap:6px">${pairBtns}</div>
        <div style="background:#12122a;border:1px solid #7c5cbf;border-radius:12px;padding:16px">
          <div id="bridgePairLabel" style="font-size:1rem;font-weight:700;color:#fff;margin-bottom:12px">${activePair.label}</div>
          <label style="color:var(--muted);font-size:.82rem">Amount (<span id="bridgeFromSym">${activePair.from}</span>)</label>
          <input type="number" id="bridgeAmt" class="input" placeholder="0.0001" step="any" inputmode="decimal" min="0">
          <div id="quoteBox" style="display:none;background:#0d0d1a;border-radius:8px;padding:10px;margin:10px 0;font-size:.82rem">
            <div style="display:flex;justify-content:space-between"><span style="color:var(--muted)">You receive</span><span id="quoteOut" style="color:#00ff66;font-weight:700"></span></div>
            <div style="display:flex;justify-content:space-between;margin-top:4px"><span style="color:var(--muted)">Fee</span><span id="quoteFee" style="color:#b08cf8"></span></div>
            <div style="display:flex;justify-content:space-between;margin-top:4px"><span style="color:var(--muted)">Est. time</span><span id="quoteTime" style="color:var(--muted)"></span></div>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:10px">
            <button class="btn btn--ghost" id="quoteBtn" style="padding:12px">Get Quote</button>
            <button class="btn btn--primary" id="bridgeBtn" style="padding:12px" disabled>Bridge Now</button>
          </div>
          <div id="bridgeErr" style="margin-top:8px;color:#ff6b6b;font-size:.82rem;display:none"></div>
          <div id="bridgeOk" style="margin-top:8px;color:#00ff66;font-size:.82rem;display:none"></div>
        </div>
        <div style="font-size:.72rem;color:var(--muted);text-align:center">Non-custodial · Powered by Thronos Cross-Chain Protocol</div>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showMultiChain);

  document.querySelectorAll('.bridge-pair-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      const p = _BRIDGE_PAIRS.find(x => x.from === btn.dataset.from && x.to === btn.dataset.to);
      if (!p || !p.available) return;
      activePair = p;
      document.querySelectorAll('.bridge-pair-btn').forEach(b => {
        const active = b.dataset.from === p.from && b.dataset.to === p.to;
        b.style.background = active ? '#1a1040' : '#0d0d1a';
        b.style.borderColor = active ? '#7c5cbf' : '#2a2050';
      });
      document.getElementById('bridgePairLabel').textContent = p.label;
      document.getElementById('bridgeFromSym').textContent = p.from;
      document.getElementById('quoteBox').style.display = 'none';
      document.getElementById('bridgeBtn').disabled = true;
    });
  });

  document.getElementById('quoteBtn').addEventListener('click', () => {
    const amt = parseFloat(document.getElementById('bridgeAmt').value);
    document.getElementById('bridgeErr').style.display = 'none';
    if (!amt || amt <= 0) { document.getElementById('bridgeErr').textContent = 'Enter an amount'; document.getElementById('bridgeErr').style.display = ''; return; }
    const fee = amt * (activePair.fee / 100);
    document.getElementById('quoteOut').textContent = `${(amt - fee).toFixed(8)} ${activePair.to}`;
    document.getElementById('quoteFee').textContent = `${fee.toFixed(8)} ${activePair.from} (${activePair.fee}%)`;
    document.getElementById('quoteTime').textContent = activePair.time;
    document.getElementById('quoteBox').style.display = '';
    document.getElementById('bridgeBtn').disabled = false;
  });

  document.getElementById('bridgeBtn').addEventListener('click', async () => {
    if (!privHex) { document.getElementById('bridgeErr').textContent = 'Wallet locked'; document.getElementById('bridgeErr').style.display = ''; return; }
    const amt = parseFloat(document.getElementById('bridgeAmt').value);
    if (!amt || amt <= 0) return;
    const btn = document.getElementById('bridgeBtn');
    btn.disabled = true; btn.textContent = 'Bridging…';
    document.getElementById('bridgeErr').style.display = 'none';
    try {
      const r = await fetch(`${API_WRITE}/api/bridge/execute`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ from_token: activePair.from, to_token: activePair.to, amount: amt, from_address: address, private_key_hex: privHex }),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && (d.ok || d.accepted || d.tx_id || d.txid)) {
        document.getElementById('bridgeOk').textContent = `✅ Bridge initiated! TX: ${d.tx_id || d.txid || 'submitted'}`;
        document.getElementById('bridgeOk').style.display = '';
        btn.textContent = 'Done ✓';
      } else {
        throw new Error(d.error || d.message || `HTTP ${r.status}`);
      }
    } catch (e) {
      document.getElementById('bridgeErr').textContent = e.message;
      document.getElementById('bridgeErr').style.display = '';
      btn.disabled = false; btn.textContent = 'Bridge Now';
    }
  });
}

// ─── Music screen ─────────────────────────────────────────────────────────────
// NOTE: L2E (Learn-to-Earn) = earned from Courses, NOT music.
//        Music listening rewards = T2E (Time-to-Earn) / boost credits.
//        GPS telemetry: activated during CarPlay/Android Auto sessions.

let _musicSession  = null;   // { session_id, track_id, started, artist_address }
let _musicAudio    = null;
let _musicObjectUrl = null; // decrypted local audio Blob URL, revoked on stop
let _gpsWatchId    = null;   // navigator.geolocation.watchPosition id
let _gpsPoints     = [];     // accumulated GPS points for route hash
let _trackQueue    = [];     // ordered list of track objects for prev/next
let _trackQueueIdx = -1;     // index of currently playing track in _trackQueue

// PWA offline music is deliberately split into two records:
// 1) the server-side signed preference (which tracks belong to this wallet),
// 2) an encrypted IndexedDB audio cache (which makes playback possible offline).
// The private key is used only while the wallet is unlocked and is never stored
// in IndexedDB, Cache Storage, or sent to the server.
const MUSIC_CACHE_DB = 'thr-wallet-music-v1';
const MUSIC_CACHE_STORE = 'tracks';
const MUSIC_CACHE_MAX_BYTES = 50 * 1024 * 1024;

function _musicCacheKey(address, trackId) {
  return `${String(address || '').toUpperCase()}:${String(trackId || '')}`;
}

function _openMusicCacheDb() {
  if (!('indexedDB' in window)) return Promise.reject(new Error('Offline cache unavailable'));
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(MUSIC_CACHE_DB, 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(MUSIC_CACHE_STORE)) {
        db.createObjectStore(MUSIC_CACHE_STORE, { keyPath: 'key' });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error('Offline cache unavailable'));
  });
}

async function _musicCacheGet(address, trackId) {
  const db = await _openMusicCacheDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(MUSIC_CACHE_STORE, 'readonly');
    const request = tx.objectStore(MUSIC_CACHE_STORE).get(_musicCacheKey(address, trackId));
    request.onsuccess = () => resolve(request.result || null);
    request.onerror = () => reject(request.error || new Error('Offline cache read failed'));
    tx.oncomplete = () => db.close();
    tx.onerror = () => reject(tx.error || new Error('Offline cache read failed'));
  });
}

async function _musicCacheList(address) {
  const db = await _openMusicCacheDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(MUSIC_CACHE_STORE, 'readonly');
    const request = tx.objectStore(MUSIC_CACHE_STORE).getAll();
    request.onsuccess = () => {
      const prefix = `${String(address || '').toUpperCase()}:`;
      resolve((request.result || []).filter(item => String(item.key || '').startsWith(prefix)));
    };
    request.onerror = () => reject(request.error || new Error('Offline cache list failed'));
    tx.oncomplete = () => db.close();
    tx.onerror = () => reject(tx.error || new Error('Offline cache list failed'));
  });
}

async function _musicCacheDelete(address, trackId) {
  const db = await _openMusicCacheDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(MUSIC_CACHE_STORE, 'readwrite');
    tx.objectStore(MUSIC_CACHE_STORE).delete(_musicCacheKey(address, trackId));
    tx.oncomplete = () => { db.close(); resolve(); };
    tx.onerror = () => { db.close(); reject(tx.error || new Error('Offline cache delete failed')); };
  });
}

async function _musicCacheClear(address) {
  const items = await _musicCacheList(address);
  if (!items.length) return;
  const db = await _openMusicCacheDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(MUSIC_CACHE_STORE, 'readwrite');
    const store = tx.objectStore(MUSIC_CACHE_STORE);
    items.forEach(item => store.delete(item.key));
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error || new Error('Offline cache cleanup failed'));
  }).finally(() => db.close());
}

async function _musicCacheKeyForWallet(address, privHex) {
  if (!address || !privHex) throw new Error('Wallet locked');
  const material = `thronos-music-offline-v1|${String(address).toUpperCase()}|${String(privHex).replace(/^0x/, '')}`;
  const raw = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(material));
  return crypto.subtle.importKey('raw', raw, { name: 'AES-GCM' }, false, ['encrypt', 'decrypt']);
}

async function _readMusicResponseBytes(response) {
  const headerSize = Number(response.headers.get('content-length') || 0);
  if (headerSize > MUSIC_CACHE_MAX_BYTES) throw new Error('Audio file exceeds the 50 MB offline limit');
  if (!response.body?.getReader) {
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (!bytes.length) throw new Error('Audio file is empty');
    if (bytes.byteLength > MUSIC_CACHE_MAX_BYTES) throw new Error('Audio file exceeds the 50 MB offline limit');
    return bytes;
  }
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > MUSIC_CACHE_MAX_BYTES) {
      await reader.cancel().catch(() => {});
      throw new Error('Audio file exceeds the 50 MB offline limit');
    }
    chunks.push(value);
  }
  if (!total) throw new Error('Audio file is empty');
  const bytes = new Uint8Array(total);
  let offset = 0;
  chunks.forEach(chunk => { bytes.set(chunk, offset); offset += chunk.byteLength; });
  return bytes;
}

async function _cacheMusicTrack(address, track, sourceUrl) {
  const { privHex } = unlocked.get(address) || {};
  const key = await _musicCacheKeyForWallet(address, privHex);
  const response = await fetch(sourceUrl, { cache: 'no-store' });
  if (!response.ok) throw new Error(`Audio download failed (${response.status})`);
  const plain = await _readMusicResponseBytes(response);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const trackId = track.id || track.track_id;
  const aad = new TextEncoder().encode(_musicCacheKey(address, trackId));
  const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: aad }, key, plain);
  const db = await _openMusicCacheDb();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(MUSIC_CACHE_STORE, 'readwrite');
    tx.objectStore(MUSIC_CACHE_STORE).put({
      key: _musicCacheKey(address, trackId),
      track: { ...track, stream_url: '', audio_url: '', url: '' },
      iv: new Uint8Array(iv),
      ciphertext,
      bytes: plain.byteLength,
      updatedAt: Date.now(),
    });
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error || new Error('Offline cache write failed'));
  }).finally(() => db.close());
}

async function _loadCachedMusicAudio(address, trackId) {
  const item = await _musicCacheGet(address, trackId);
  if (!item) return null;
  const { privHex } = unlocked.get(address) || {};
  const key = await _musicCacheKeyForWallet(address, privHex);
  const aad = new TextEncoder().encode(_musicCacheKey(address, trackId));
  const plain = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: new Uint8Array(item.iv), additionalData: aad },
    key,
    item.ciphertext,
  );
  const mime = item.track?.mime_type || item.track?.mime || 'audio/mpeg';
  return { blob: new Blob([plain], { type: mime }), track: item.track || {} };
}

async function _buildMusicSignedRequest(action, payload = {}) {
  const address = getActiveAddr();
  const { privHex } = unlocked.get(address) || {};
  if (!address || !privHex || _pwaSigningCtx?.address !== address) throw new Error('Wallet locked');
  const { secp256k1, sha256 } = await _loadNobleLibs();
  const privateKey = hexToBytes(String(privHex).replace(/^0x/, ''));
  const publicKey = bytesToHex(secp256k1.getPublicKey(privateKey, true));
  const timestamp = new Date().toISOString();
  const nonce = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  const signingPayload = { action, canonical_v1_address: address, payload, timestamp, nonce };
  // Mirrors walletV1BuildSignedRequest: the sorted replacer serializes the
  // nested payload as {} for server verification.
  const signingJson = JSON.stringify(signingPayload, Object.keys(signingPayload).sort());
  const digest = sha256(new TextEncoder().encode(signingJson));
  const signature = secp256k1.sign(digest, privateKey).toCompactHex();
  return {
    canonical_v1_address: address,
    from: address,
    public_key: publicKey,
    bound_key_address: null,
    signature,
    signature_format: 'compact_secp256k1_hex',
    signing_payload_hash: bytesToHex(digest),
    action,
    payload,
    timestamp,
    nonce,
  };
}

function _musicDeviceId() {
  const key = 'thr_music_device_id';
  let value = localStorage.getItem(key);
  if (!value) {
    value = (window.crypto?.randomUUID ? window.crypto.randomUUID() : `music-device-${Date.now()}-${Math.random().toString(36).slice(2)}`);
    localStorage.setItem(key, value);
  }
  return value;
}

async function _sendMusicGpsPoint(position) {
  const session = _musicSession;
  if (!session?.session_id || !position?.coords) return;
  const coords = position.coords;
  try {
    const eventId = `music-gps-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    const signed = await _buildMusicSignedRequest('music_gps_telemetry', {
      tenant_id: session.tenant_id,
      app_id: session.app_id,
      device_id: session.device_id,
      session_id: session.session_id,
      event_id: eventId,
    });
    await fetch(`${API_WRITE}/api/music/gps_telemetry`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...signed,
        address: getActiveAddr(),
        tenant_id: session.tenant_id,
        app_id: session.app_id,
        device_id: session.device_id,
        source: session.source,
        session_id: session.session_id,
        event_id: eventId,
        latitude: coords.latitude,
        longitude: coords.longitude,
        altitude: coords.altitude,
        speed: coords.speed,
        heading: coords.heading,
        timestamp: new Date().toISOString(),
      }),
    });
  } catch {
    // Telemetry is best-effort and never a settlement path.
  }
}


function _musicTrackFromRow(row) {
  return {
    id: row.dataset.tid,
    title: row.dataset.title,
    artist: row.dataset.artist,
    artist_address: row.dataset.artistAddr,
    url: row.dataset.url,
  };
}

async function _refreshMusicOfflineButtons(address, container = document) {
  let cached = [];
  try { cached = await _musicCacheList(address); } catch { return; }
  const cachedIds = new Set(cached.map(item => String(item.track?.id || item.track?.track_id || '')));
  container.querySelectorAll('.music-offline-btn').forEach(button => {
    const ready = cachedIds.has(button.dataset.offlineTid);
    button.textContent = ready ? '✅' : '⇩';
    button.title = ready ? 'Remove encrypted offline copy' : 'Download encrypted offline copy';
    button.dataset.cached = ready ? '1' : '0';
  });
}

async function _toggleMusicOffline(address, track, button) {
  if (!address || !track.id) return;
  button.disabled = true;
  const wasCached = button.dataset.cached === '1';
  try {
    if (wasCached) {
      const signed = await _buildMusicSignedRequest('music_offline_remove', { track_id: track.id });
      const r = await fetch(`${API_WRITE}/api/music/offline/${encodeURIComponent(address)}/${encodeURIComponent(track.id)}`, {
        method: 'DELETE', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...signed, address }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) throw new Error(d.error || 'Offline removal failed');
      await _musicCacheDelete(address, track.id);
    } else {
      if (!track.url) throw new Error('This track has no downloadable audio source');
      await _cacheMusicTrack(address, track, track.url);
      try {
        const signed = await _buildMusicSignedRequest('music_offline_save', { track_id: track.id });
        const r = await fetch(`${API_WRITE}/api/music/offline/save`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...signed, address, track_id: track.id }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok || !d.ok) throw new Error(d.error || 'Offline save failed');
      } catch (error) {
        await _musicCacheDelete(address, track.id).catch(() => {});
        throw error;
      }
    }
    button.dataset.cached = wasCached ? '0' : '1';
    button.textContent = wasCached ? '⇩' : '✅';
    button.title = wasCached ? 'Download encrypted offline copy' : 'Remove encrypted offline copy';
    if (document.getElementById('tabOffline')?.style.background !== 'transparent') _loadMusicOffline(address);
  } catch (error) {
    alert(error?.message || 'Offline action failed');
  } finally {
    button.disabled = false;
  }
}

function _bindMusicTrackRows(container, address) {
  container.querySelectorAll('.music-track-row').forEach(row => {
    row.addEventListener('click', () => {
      const qidx = Number.parseInt(row.dataset.qidx || '', 10);
      if (Number.isInteger(qidx)) _trackQueueIdx = qidx;
      _playTrack(_musicTrackFromRow(row));
    });
  });
  container.querySelectorAll('.music-offline-btn').forEach(button => {
    button.addEventListener('click', event => {
      event.stopPropagation();
      _toggleMusicOffline(address, _musicTrackFromRow(button.closest('.music-track-row')), button);
    });
  });
  _refreshMusicOfflineButtons(address, container);
}

function _resolveMusicUrl(url) {
  if (!url) return '';
  try { return new URL(url, API_WRITE || window.location.origin).toString(); }
  catch { return String(url); }
}

// Detect CarPlay / Android Auto (audio session on external display)
function _detectCarPlayOrAuto() {
  const ua = navigator.userAgent || '';
  const isIOS     = /iPhone|iPad|iPod/.test(ua);
  const isAndroid = /Android/.test(ua);
  // CarPlay: iOS + audio output on external; use MediaDevices if available
  const hasExternalAudio = typeof AudioContext !== 'undefined';
  // Heuristic: standalone PWA on iOS = potential CarPlay context
  const isStandalone = window.matchMedia('(display-mode: standalone)').matches ||
                       window.navigator.standalone === true;
  return { isIOS, isAndroid, isStandalone, likelyCar: isStandalone && (isIOS || isAndroid) };
}

// SHA-256 hash of GPS route string (privacy-preserving)
async function _hashRoute(points) {
  if (!points.length) return '';
  const str = points.map(p => `${p.lat.toFixed(4)},${p.lng.toFixed(4)}`).join(';');
  const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(str));
  return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2,'0')).join('');
}

function _startGpsTracking() {
  if (!navigator.geolocation) return;
  _gpsPoints = [];
  _gpsWatchId = navigator.geolocation.watchPosition(
    pos => {
      _gpsPoints.push({ lat: pos.coords.latitude, lng: pos.coords.longitude, ts: Date.now() });
      void _sendMusicGpsPoint(pos);
      // Keep last 200 points to cap memory
      if (_gpsPoints.length > 200) _gpsPoints.shift();
    },
    () => {}, // permission denied — silent
    { enableHighAccuracy: true, maximumAge: 5000, timeout: 10000 }
  );
}

function _stopGpsTracking() {
  if (_gpsWatchId !== null) {
    navigator.geolocation.clearWatch(_gpsWatchId);
    _gpsWatchId = null;
  }
}

async function showMusic() {
  const address = getActiveAddr();

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">♪ Music</span>
        <button class="btn--icon" id="artistStudioBtn" title="Artist Studio">🎙</button>
        <button class="btn--icon" id="musicTabBtn" title="Library/Playlists">📚</button>
      </div>

      <!-- Now Playing (hidden until track selected) -->
      <div id="nowPlaying" style="display:none;background:#1a1040;border:1px solid #7c5cbf;border-radius:12px;padding:12px 14px;margin:10px 0">
        <div style="font-size:.72rem;color:var(--muted);margin-bottom:4px">NOW PLAYING</div>
        <div id="npTitle" style="font-weight:700;color:#fff;font-size:.95rem;margin-bottom:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis"></div>
        <div id="npArtist" style="font-size:.8rem;color:#b08cf8;margin-bottom:8px;cursor:pointer"></div>
        <!-- Progress bar -->
        <div style="height:3px;background:#2a2050;border-radius:2px;margin-bottom:10px;position:relative">
          <div id="npProgress" style="height:100%;background:linear-gradient(90deg,#7c5cbf,#b08cf8);border-radius:2px;width:0%;transition:width .5s linear"></div>
        </div>
        <!-- Controls row -->
        <div style="display:flex;align-items:center;gap:8px">
          <button class="btn btn--ghost" id="prevBtn" style="padding:7px 10px;font-size:1rem">⏮</button>
          <button class="btn btn--ghost" id="playPauseBtn" style="padding:7px 14px;font-size:1rem;flex:1">⏸ Pause</button>
          <button class="btn btn--ghost" id="nextBtn" style="padding:7px 10px;font-size:1rem">⏭</button>
          <button class="btn btn--primary" id="tipBtn" style="padding:7px 12px;font-size:.8rem">💰 Tip</button>
          <div id="sessionTimer" style="color:var(--accent);font-size:.78rem;min-width:38px;text-align:right"></div>
        </div>
        <div id="carPlayBadge" style="display:none;margin-top:8px;font-size:.72rem;color:#00ff66">🚗 CarPlay · GPS · +T2E</div>
      </div>

      <!-- Tabs: Library | Offline | Playlists -->
      <div style="display:flex;gap:0;margin-bottom:10px;border:1px solid var(--border);border-radius:8px;overflow:hidden">
        <button id="tabLibrary" style="flex:1;padding:8px;background:#1a1040;border:none;color:#b08cf8;font-size:.82rem;cursor:pointer;font-weight:600">🎵 Library</button>
        <button id="tabOffline" style="flex:1;padding:8px;background:transparent;border:none;color:var(--muted);font-size:.82rem;cursor:pointer">📥 Offline</button>
        <button id="tabPlaylists" style="flex:1;padding:8px;background:transparent;border:none;color:var(--muted);font-size:.82rem;cursor:pointer">📋 Playlists</button>
      </div>

      <div id="musicContent" style="display:flex;flex-direction:column;gap:6px">
        <p style="color:var(--muted);font-size:.88rem">Loading…</p>
      </div>
    </div>
  `);

  let currentTab = 'library';

  document.getElementById('backBtn').addEventListener('click', () => {
    if (_musicAudio) _musicAudio.pause();
    showWallet();
  });
  document.getElementById('tipBtn').addEventListener('click', _showTipModal);
  document.getElementById('artistStudioBtn').addEventListener('click', _showArtistStudio);

  const switchTab = (tab) => {
    currentTab = tab;
    document.getElementById('tabLibrary').style.background   = tab === 'library'   ? '#1a1040' : 'transparent';
    document.getElementById('tabLibrary').style.color        = tab === 'library'   ? '#b08cf8' : 'var(--muted)';
    document.getElementById('tabOffline').style.background   = tab === 'offline'   ? '#1a1040' : 'transparent';
    document.getElementById('tabOffline').style.color        = tab === 'offline'   ? '#b08cf8' : 'var(--muted)';
    document.getElementById('tabPlaylists').style.background = tab === 'playlists' ? '#1a1040' : 'transparent';
    document.getElementById('tabPlaylists').style.color      = tab === 'playlists' ? '#b08cf8' : 'var(--muted)';
    if (tab === 'library')   _loadMusicLibrary(address);
    if (tab === 'offline')   _loadMusicOffline(address);
    if (tab === 'playlists') _loadPlaylists(address);
  };

  document.getElementById('tabLibrary').addEventListener('click',   () => switchTab('library'));
  document.getElementById('tabOffline').addEventListener('click',   () => switchTab('offline'));
  document.getElementById('tabPlaylists').addEventListener('click', () => switchTab('playlists'));

  // Check CarPlay/car environment on open
  const carCtx = _detectCarPlayOrAuto();
  if (carCtx.likelyCar && _musicSession) {
    const badge = document.getElementById('carPlayBadge');
    if (badge) badge.style.display = '';
  }

  switchTab('library');
}

function _renderTrackRow(t, idx) {
  const tid      = t.id || t.track_id || '';
  const title    = t.title || t.name || tid || '—';
  const artist   = t.artist_name || t.artist || '';
  const dur      = t.duration_seconds
    ? `${Math.floor(t.duration_seconds / 60)}:${String(t.duration_seconds % 60).padStart(2,'0')}`
    : '';
  const artAddr  = t.artist_address || '';
  const isActive = _musicSession?.track_id === tid;
  const qidxAttr = idx !== undefined ? `data-qidx="${idx}"` : '';
  const activeBorder = isActive ? 'border:1px solid #7c5cbf;' : '';
  const activeIcon   = isActive ? '▶' : '▶';
  const activeIconBg = isActive ? '#3a1080' : '#1a1040';
  const activeIconColor = isActive ? '#fff' : '#b08cf8';
  return `<div class="tx-item music-track-row" style="cursor:pointer;${activeBorder}"
      data-tid="${escHtml(tid)}" data-title="${escHtml(title)}" data-artist="${escHtml(artist)}"
      data-artist-addr="${escHtml(artAddr)}" data-url="${escHtml(_resolveMusicUrl(t.stream_url || t.audio_url || ''))}" ${qidxAttr}>
    <div class="tx-item__dir" style="background:${activeIconBg};color:${activeIconColor};font-size:1rem">${isActive ? '🎵' : '▶'}</div>
    <div class="tx-item__info">
      <div class="tx-item__label" style="${isActive ? 'color:#b08cf8;' : ''}">${escHtml(title)}</div>
      <div class="tx-item__date">${escHtml(artist)}${dur ? ' · ' + dur : ''}</div>
    </div>
    <div class="tx-item__amount" style="color:#7c5cbf;font-size:.72rem">${isActive ? '▶ Playing' : '+T2E'}</div>
    <button class="music-offline-btn" data-offline-tid="${escHtml(tid)}" title="Download encrypted offline copy"
      style="margin-left:6px;background:transparent;border:1px solid #3a2b68;border-radius:6px;color:#b08cf8;padding:5px 7px;cursor:pointer;font-size:.85rem">⇩</button>
  </div>`;
}

async function _loadMusicLibrary(address) {
  const el = document.getElementById('musicContent');
  if (!el) return;
  el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">Loading tracks…</p>';
  try {
    const r = await fetch(`${API_WRITE}/api/v1/music/tracks`);
    const d = r.ok ? await r.json() : { tracks: [] };
    const tracks = Array.isArray(d) ? d : (d.tracks || d.data || []);
    if (!tracks.length) { el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">No tracks available.</p>'; return; }
    const visibleTracks = tracks.slice(0, 50);
    _trackQueue = visibleTracks;
    _trackQueueIdx = -1;
    el.innerHTML = visibleTracks.map((t, i) => _renderTrackRow(t, i)).join('');
    _bindMusicTrackRows(el, address);
  } catch {
    el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">Could not load tracks.</p>';
  }
}

async function _loadMusicOffline(address) {
  const el = document.getElementById('musicContent');
  if (!el) return;
  el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">Loading encrypted offline library…</p>';
  try {
    const [serverResult, localResult] = await Promise.allSettled([
      fetch(`${API_WRITE}/api/music/offline/${encodeURIComponent(address)}`).then(r => r.ok ? r.json() : ({ tracks: [] })),
      _musicCacheList(address),
    ]);
    const serverTracks = serverResult.status === 'fulfilled' && Array.isArray(serverResult.value?.tracks)
      ? serverResult.value.tracks : [];
    const localItems = localResult.status === 'fulfilled' ? localResult.value : [];
    const byId = new Map(serverTracks.map(track => [String(track.id || track.track_id), track]));
    localItems.forEach(item => {
      const track = item.track || {};
      const id = String(track.id || track.track_id || '');
      if (id && !byId.has(id)) byId.set(id, { ...track, id });
    });
    const tracks = Array.from(byId.values());
    _trackQueue = tracks;
    _trackQueueIdx = -1;
    if (!tracks.length) {
      el.innerHTML = `<div style="padding:18px 12px;border:1px dashed #3a2b68;border-radius:10px;color:var(--muted);font-size:.84rem">
        <div style="color:#b08cf8;font-weight:600;margin-bottom:6px">No offline tracks yet</div>
        <div>Use ⇩ beside a track in Library. Audio is encrypted on this device and needs an unlocked wallet to play.</div>
      </div>`;
      return;
    }
    el.innerHTML = `<div style="font-size:.76rem;color:var(--muted);margin:0 2px 4px">Encrypted on this device · wallet unlock required</div>${tracks.map((track, i) => _renderTrackRow(track, i)).join('')}`;
    _bindMusicTrackRows(el, address);
  } catch {
    el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">Offline library unavailable on this device.</p>';
  }
}

async function _loadPlaylists(address) {
  const el = document.getElementById('musicContent');
  if (!el) return;
  el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">Loading playlists…</p>';
  try {
    const r = await fetch(`${API_WRITE}/api/music/playlists/${encodeURIComponent(address)}`);
    const d = r.ok ? await r.json() : {};
    const lists = Array.isArray(d) ? d : (d.playlists || []);
    if (!lists.length) {
      el.innerHTML = `
        <p style="color:var(--muted);font-size:.85rem;margin-bottom:12px">No playlists yet.</p>
        <button class="btn btn--primary" id="newPlaylistBtn">＋ New Playlist</button>`;
      document.getElementById('newPlaylistBtn')?.addEventListener('click', () => _createPlaylist(address));
      return;
    }
    el.innerHTML = `
      <button class="btn btn--ghost" id="newPlaylistBtn" style="margin-bottom:8px">＋ New Playlist</button>
      ${lists.map(pl => `
        <div class="tx-item" style="cursor:pointer" data-plid="${escHtml(pl.id || pl.playlist_id || '')}">
          <div class="tx-item__dir" style="background:#1a1040;color:#b08cf8">▶</div>
          <div class="tx-item__info">
            <div class="tx-item__label">${escHtml(pl.name || pl.title || 'Playlist')}</div>
            <div class="tx-item__date">${pl.track_count || pl.tracks?.length || 0} κομμάτια</div>
          </div>
        </div>`).join('')}`;
    document.getElementById('newPlaylistBtn')?.addEventListener('click', () => _createPlaylist(address));
    el.querySelectorAll('[data-plid]').forEach(row => {
      row.addEventListener('click', () => _openPlaylist(row.dataset.plid, address));
    });
  } catch {
    el.innerHTML = '<p style="color:var(--muted);font-size:.88rem">Could not load playlists.</p>';
  }
}

async function _createPlaylist(address) {
  const name = prompt('Playlist name:');
  if (!name) return;
  try {
    const signed = await _buildMusicSignedRequest('music_playlist_create', { name, track_ids: [] });
    const r = await fetch(`${API_WRITE}/api/music/playlists/${encodeURIComponent(address)}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...signed, address, name, track_ids: [] })
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok && d.ok) { _loadPlaylists(address); }
    else { alert(d.error || 'Could not create playlist'); }
  } catch { alert('Network error'); }
}

async function _openPlaylist(playlistId, address) {
  const el = document.getElementById('musicContent');
  if (!el) return;
  el.innerHTML = '<p style="color:var(--muted)">Loading…</p>';
  try {
    const r = await fetch(`${API_WRITE}/api/music/playlists/${encodeURIComponent(address)}/${encodeURIComponent(playlistId)}`);
    const d = r.ok ? await r.json() : {};
    const playlist = d.playlist || d;
    const tracks = playlist.tracks || [];
    el.innerHTML = `
      <button class="btn btn--ghost" id="backToPlaylists" style="margin-bottom:8px">← Back</button>
      <div style="font-weight:600;color:#fff;margin-bottom:8px">${escHtml(playlist.name || playlist.title || 'Playlist')}</div>
      ${tracks.length ? tracks.map(_renderTrackRow).join('') : '<p style="color:var(--muted);font-size:.85rem">Empty playlist</p>'}`;
    document.getElementById('backToPlaylists')?.addEventListener('click', () => _loadPlaylists(address));
    _bindMusicTrackRows(el, address);
  } catch {
    el.innerHTML = '<p style="color:var(--muted)">Could not load playlist.</p>';
  }
}

function _showArtistStudio() {
  const address = getActiveAddr();
  if (!address) {
    alert('Unlock a Wallet V1 account before opening Artist Studio.');
    return;
  }
  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000000aa;z-index:1000;display:flex;align-items:flex-end;justify-content:center;';
  overlay.innerHTML = `
    <div style="background:#13112a;border-radius:16px 16px 0 0;width:100%;max-width:520px;padding:20px 20px 30px;max-height:92vh;overflow-y:auto">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px">
        <div>
          <div style="font-size:1.05rem;font-weight:700;color:#fff">🎙 Artist Studio</div>
          <div style="font-size:.76rem;color:var(--muted)">Register your profile and publish a track from this PWA.</div>
        </div>
        <button id="artistStudioClose" style="background:none;border:none;color:var(--muted);font-size:1.35rem;cursor:pointer">✕</button>
      </div>
      <div id="artistStudioServiceStatus" style="margin-bottom:14px;padding:10px 12px;border:1px solid #3b3566;border-radius:10px;background:#0d0b20;color:var(--muted);font-size:.74rem;line-height:1.45">Loading profile and Studio service status…</div>
      <div id="artistStudioPlans" style="margin-bottom:16px;padding:10px 12px;border:1px solid #30295a;border-radius:10px;background:#100d25;color:var(--muted);font-size:.72rem;line-height:1.4">Loading Artist Services plans…</div>
      <div id="artistStudioClipPanel" style="margin-bottom:16px;padding:12px;border:1px solid #443774;border-radius:10px;background:#171333">
        <div style="font-weight:700;color:#fff;font-size:.86rem;margin-bottom:4px">🎬 Request a videoclip quote</div>
        <div style="font-size:.7rem;color:var(--muted);line-height:1.4;margin-bottom:10px">Profile creation and music uploads are free. This records a quote request only; the active subscription and payment are checked before Studio execution or rig work.</div>
        <label style="font-size:.78rem;color:var(--muted)">Track</label>
        <select id="artistStudioClipTrack" class="input" style="margin:4px 0 9px"><option value="">Loading your tracks…</option></select>
        <label style="font-size:.78rem;color:var(--muted)">Clip request title</label>
        <input id="artistStudioClipTitle" class="input" maxlength="160" placeholder="Official videoclip" style="margin:4px 0 9px">
        <label style="font-size:.78rem;color:var(--muted)">Creative brief</label>
        <textarea id="artistStudioClipBrief" class="input" maxlength="4000" placeholder="Describe the story, mood, characters, locations or visual references…" style="margin:4px 0 9px;min-height:72px;resize:vertical"></textarea>
        <label style="font-size:.78rem;color:var(--muted)">Notes for the Studio</label>
        <textarea id="artistStudioClipNotes" class="input" maxlength="2000" placeholder="Optional notes, language or delivery details" style="margin:4px 0 9px;min-height:52px;resize:vertical"></textarea>
        <button id="artistStudioClipRequest" class="btn btn--primary" style="width:100%;padding:11px">Request quote</button>
        <div id="artistStudioClipErr" style="display:none;margin-top:8px;color:#ff6b6b;font-size:.78rem"></div>
        <div id="artistStudioClipResult" style="display:none;margin-top:8px;color:#9ee6b8;font-size:.78rem"></div>
      </div>
      <label style="font-size:.78rem;color:var(--muted)">Artist / project name</label>
      <input id="artistStudioName" class="input" maxlength="80" placeholder="Artist name" style="margin:4px 0 10px">
      <label style="font-size:.78rem;color:var(--muted)">Bio</label>
      <textarea id="artistStudioBio" class="input" maxlength="800" placeholder="Short artist bio" style="margin:4px 0 10px;min-height:62px;resize:vertical"></textarea>
      <label style="font-size:.78rem;color:var(--muted)">Track title</label>
      <input id="artistStudioTitle" class="input" maxlength="160" placeholder="Track title" style="margin:4px 0 10px">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
        <div><label style="font-size:.78rem;color:var(--muted)">Genre</label><input id="artistStudioGenre" class="input" maxlength="60" placeholder="Other" style="margin:4px 0 10px"></div>
        <div><label style="font-size:.78rem;color:var(--muted)">Status</label><select id="artistStudioStatus" class="input" style="margin:4px 0 10px"><option value="draft">Draft</option><option value="published">Published</option></select></div>
      </div>
      <label style="font-size:.78rem;color:var(--muted)">Description</label>
      <textarea id="artistStudioDescription" class="input" maxlength="1200" placeholder="Track description" style="margin:4px 0 10px;min-height:62px;resize:vertical"></textarea>
      <label style="font-size:.78rem;color:var(--muted)">Audio file</label>
      <input id="artistStudioAudio" type="file" accept="audio/mpeg,audio/wav,audio/ogg,audio/flac,audio/mp4,audio/x-m4a,.mp3,.wav,.ogg,.flac,.m4a" style="display:block;width:100%;margin:5px 0 10px;color:var(--muted)">
      <label style="font-size:.78rem;color:var(--muted)">Cover art (optional)</label>
      <input id="artistStudioCover" type="file" accept="image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp" style="display:block;width:100%;margin:5px 0 10px;color:var(--muted)">
      <div id="artistStudioErr" style="display:none;margin:8px 0;color:#ff6b6b;font-size:.82rem"></div>
      <button id="artistStudioSubmit" class="btn btn--primary" style="width:100%;padding:12px">Upload track</button>
      <div style="margin-top:8px;color:var(--muted);font-size:.7rem">Audio limit 50 MB · cover limit 8 MB · uploads are signed by the active Wallet V1 address.</div>
    </div>`;
  document.body.appendChild(overlay);
  overlay.querySelector('#artistStudioClose').addEventListener('click', () => overlay.remove());
  const serviceStatusEl = overlay.querySelector('#artistStudioServiceStatus');
  const plansEl = overlay.querySelector('#artistStudioPlans');
  const clipTrackEl = overlay.querySelector('#artistStudioClipTrack');
  const clipTitleEl = overlay.querySelector('#artistStudioClipTitle');
  const clipBriefEl = overlay.querySelector('#artistStudioClipBrief');
  const clipNotesEl = overlay.querySelector('#artistStudioClipNotes');
  const clipRequestBtn = overlay.querySelector('#artistStudioClipRequest');
  const clipErrorEl = overlay.querySelector('#artistStudioClipErr');
  const clipResultEl = overlay.querySelector('#artistStudioClipResult');
  const renderClipOrders = (orders) => {
    if (!orders.length) return '';
    const rows = orders.map(order => `<div style="margin-top:6px;padding-top:6px;border-top:1px solid #2e2850"><strong style="color:#fff">${escHtml(order.title || order.track_title || 'Videoclip')}</strong><br><span style="color:#b9abd8">${escHtml(order.production_status || 'awaiting_quote')} · ${escHtml(order.quote_status || 'not_issued')} · ${escHtml(order.payment_status || 'subscription_required')} · ${escHtml(order.rig_dispatch || 'not_dispatched')}</span></div>`).join('');
    return `<div style="margin-top:8px;color:#b08cf8;font-size:.7rem">Recent Studio requests${rows}</div>`;
  };
  const renderArtistPlans = (plans) => {
    if (!plans.length) {
      plansEl.textContent = 'Artist Services plan catalogue unavailable.';
      return;
    }
    const cards = plans.map(plan => {
      const amount = plan?.price?.amount;
      const price = amount === 0 ? 'Free' : amount === null || amount === undefined ? 'Price pending configuration' : `${String(amount)} ${plan?.price?.currency || 'THR'}`;
      const availability = plan.availability === 'available' ? 'Available' : plan.availability === 'quote_required' ? 'Quote required' : 'Planned';
      const paymentOptions = Array.isArray(plan?.payment_options)
        ? plan.payment_options.map(option => {
          const asset = option?.asset || 'asset';
          const optionAmount = option?.amount;
          return optionAmount === null || optionAmount === undefined
            ? `${asset} equivalent cross-chain quote`
            : `${asset} ${optionAmount}`;
        }).join(' / ')
        : '';
      const benefits = Array.isArray(plan?.benefits) ? plan.benefits.join(' · ') : '';
      const discount = plan?.discounts?.thc_clip_discount_percent;
      return `<div style="margin-top:7px;padding-top:7px;border-top:1px solid #2e2850"><strong style="color:#fff">${escHtml(plan.description || plan.plan_id || 'Artist service')}</strong><br><span style="color:#b9abd8">${escHtml(plan.billing_period || '—')} · ${escHtml(price)} · ${escHtml(availability)}</span>${paymentOptions ? `<br><span style="color:#8ed6ff">Pay: ${escHtml(paymentOptions)}</span>` : ''}${discount ? `<br><span style="color:#ffd36a">THC videoclip discount: ${escHtml(String(discount))}%</span>` : ''}${benefits ? `<br><span style="color:#b9abd8">Benefits: ${escHtml(benefits)}</span>` : ''}</div>`;
    }).join('');
    plansEl.innerHTML = `<strong style="color:#b08cf8">Artist Services</strong><br><span>Profile and uploads are free. Monthly access is 3 THR, annual access is 50 THR, or equivalent USDT/USDC cross-chain quote. THC eligibility can unlock 5% videoclip discount, loyalty rewards and ThronosDecent Music sponsorship.</span>${cards}`;
  };
  fetch(`${API_READ}/api/v1/music/artist/plans`)
    .then(response => response.ok ? response.json() : null)
    .then(result => renderArtistPlans(Array.isArray(result?.plans) ? result.plans : []))
    .catch(() => { plansEl.textContent = 'Artist Services plan catalogue unavailable.'; });
  const refreshArtistStudioStatus = async () => {
    try {
      const publicResponse = await fetch(`${API_READ}/api/v1/music/artist/${encodeURIComponent(address)}/services`);
      const publicResult = publicResponse.ok ? await publicResponse.json() : null;
      const services = publicResult?.services;
      if (!services) throw new Error('status unavailable');
      let orders = [];
      try {
        const statusSigned = await _buildMusicSignedRequest('music_clip_order_status', {});
        const statusResponse = await fetch(`${API_READ}/api/v1/music/artist/clip-orders/status`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...statusSigned, artist_address: address }),
        });
        const statusResult = statusResponse.ok ? await statusResponse.json() : null;
        orders = Array.isArray(statusResult?.orders) ? statusResult.orders : [];
      } catch { /* Public profile status is still useful if signing is unavailable. */ }
      const profile = services.profile || {};
      const studio = services.studio || {};
      serviceStatusEl.innerHTML = `🎤 Profile: <strong style="color:#fff">${escHtml(profile.access_status || 'free')}</strong> · uploads free<br>🎬 Studio: <strong style="color:#fff">${escHtml(studio.clip_production || 'subscription required')}</strong> · ${Number(studio.clip_orders_count || 0)} request(s)<br><span style="font-size:.68rem">Active subscription and payment are checked before videoclip, promotion or event execution; NFT tickets remain a later service.</span>${renderClipOrders(orders)}`;
    } catch {
      serviceStatusEl.textContent = 'Profile service status unavailable. Upload remains signed and protected.';
    }
  };
  const loadArtistStudioTracks = async () => {
    try {
      const response = await fetch(`${API_READ}/api/v1/music/artist/${encodeURIComponent(address)}`);
      const result = response.ok ? await response.json() : null;
      const tracks = Array.isArray(result?.tracks) ? result.tracks : [];
      clipTrackEl.innerHTML = '';
      if (!tracks.length) {
        clipTrackEl.innerHTML = '<option value="">Upload a track first</option>';
        clipRequestBtn.disabled = true;
        return;
      }
      clipTrackEl.innerHTML = '<option value="">Select an uploaded track…</option>';
      tracks.forEach(track => {
        const option = document.createElement('option');
        option.value = String(track.id || track.track_id || '');
        option.textContent = String(track.title || track.name || option.value);
        clipTrackEl.appendChild(option);
      });
    } catch {
      clipTrackEl.innerHTML = '<option value="">Could not load tracks</option>';
      clipRequestBtn.disabled = true;
    }
  };
  clipTrackEl.addEventListener('change', () => {
    const selected = clipTrackEl.options[clipTrackEl.selectedIndex];
    if (selected?.value && !clipTitleEl.value.trim()) clipTitleEl.value = `${selected.textContent} — Official Videoclip`;
  });
  refreshArtistStudioStatus();
  loadArtistStudioTracks();
  let clipIdempotencyKey = null;
  let clipFingerprint = '';
  clipRequestBtn.addEventListener('click', async () => {
    const trackId = clipTrackEl.value;
    const title = clipTitleEl.value.trim();
    const brief = clipBriefEl.value.trim();
    const notes = clipNotesEl.value.trim();
    clipErrorEl.style.display = 'none';
    clipResultEl.style.display = 'none';
    if (!trackId) { clipErrorEl.textContent = 'Select one of your uploaded tracks first.'; clipErrorEl.style.display = ''; return; }
    if (title.length < 2) { clipErrorEl.textContent = 'Add a title for the videoclip request.'; clipErrorEl.style.display = ''; return; }
    if (brief.length < 10) { clipErrorEl.textContent = 'Add a short creative brief so the Studio can prepare a useful quote.'; clipErrorEl.style.display = ''; return; }
    const fingerprint = [trackId, title, brief, notes].join('|');
    if (fingerprint !== clipFingerprint) {
      clipIdempotencyKey = `music-clip-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
      clipFingerprint = fingerprint;
    }
    clipRequestBtn.disabled = true;
    clipRequestBtn.textContent = 'Sending request…';
    try {
      const signed = await _buildMusicSignedRequest('music_clip_order', {
        track_id: trackId,
        title,
        brief,
        deliverables: ['16:9', '9:16', 'thumbnail'],
        language: 'EN/GR',
        notes,
      });
      const response = await fetch(`${API_WRITE}/api/v1/music/artist/clip-orders`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...signed, artist_address: address, track_id: trackId, title, brief, deliverables: ['16:9', '9:16', 'thumbnail'], language: 'EN/GR', notes, idempotency_key: clipIdempotencyKey }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || result.status !== 'success') throw new Error(result.message || result.error || 'Could not request a videoclip quote');
      clipResultEl.textContent = `✅ Request recorded: ${result.order?.production_status || 'awaiting_quote'}. No payment was taken yet; payment and subscription are checked before execution.`;
      clipResultEl.style.display = '';
      await refreshArtistStudioStatus();
    } catch (error) {
      clipErrorEl.textContent = error?.message || 'Could not request a videoclip quote';
      clipErrorEl.style.display = '';
    } finally {
      clipRequestBtn.disabled = false;
      clipRequestBtn.textContent = 'Request quote';
    }
  });
  const errorEl = overlay.querySelector('#artistStudioErr');
  const submitBtn = overlay.querySelector('#artistStudioSubmit');
  let uploadIdempotencyKey = null;
  let uploadFingerprint = '';
  const showError = (message) => { errorEl.textContent = message; errorEl.style.display = ''; };
  submitBtn.addEventListener('click', async () => {
    const name = overlay.querySelector('#artistStudioName').value.trim();
    const bio = overlay.querySelector('#artistStudioBio').value.trim();
    const title = overlay.querySelector('#artistStudioTitle').value.trim();
    const genre = overlay.querySelector('#artistStudioGenre').value.trim() || 'Other';
    const description = overlay.querySelector('#artistStudioDescription').value.trim();
    const status = overlay.querySelector('#artistStudioStatus').value;
    const audio = overlay.querySelector('#artistStudioAudio').files?.[0];
    const cover = overlay.querySelector('#artistStudioCover').files?.[0];
    errorEl.style.display = 'none';
    if (name.length < 2) return showError('Artist name is required (minimum 2 characters).');
    if (title.length < 2) return showError('Track title is required.');
    if (!audio) return showError('Choose an audio file first.');
    if (audio.size > 50 * 1024 * 1024) return showError('Audio file exceeds the 50 MB limit.');
    if (cover && cover.size > 8 * 1024 * 1024) return showError('Cover file exceeds the 8 MB limit.');
    const fingerprint = [name, bio, title, genre, description, status, audio.name, audio.size, cover?.name || '', cover?.size || 0].join('|');
    if (fingerprint !== uploadFingerprint) {
      uploadIdempotencyKey = `music-upload-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
      uploadFingerprint = fingerprint;
    }
    submitBtn.disabled = true;
    submitBtn.textContent = 'Uploading…';
    try {
      const profileSigned = await _buildMusicSignedRequest('music_artist_profile', { name, bio });
      const profileResponse = await fetch(`${API_WRITE}/api/v1/music/register_artist`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...profileSigned, address, name, bio }),
      });
      const profileResult = await profileResponse.json().catch(() => ({}));
      if (!profileResponse.ok || profileResult.status !== 'success') throw new Error(profileResult.message || profileResult.error || 'Artist profile registration failed');
      const signed = await _buildMusicSignedRequest('music_upload', { title, genre, description, status });
      const formData = new FormData();
      [
        ['canonical_v1_address', signed.canonical_v1_address],
        ['public_key', signed.public_key],
        ['bound_key_address', signed.bound_key_address || ''],
        ['signature', signed.signature],
        ['signature_format', signed.signature_format],
        ['action', signed.action],
        ['timestamp', signed.timestamp],
        ['nonce', signed.nonce],
        ['artist_address', address],
        ['idempotency_key', uploadIdempotencyKey],
        ['title', title],
        ['genre', genre],
        ['description', description],
        ['status', status],
      ].forEach(([key, value]) => formData.append(key, String(value ?? '')));
      formData.append('audio', audio, audio.name);
      if (cover) formData.append('cover', cover, cover.name);
      const uploadResponse = await fetch(`${API_WRITE}/api/v1/music/upload`, { method: 'POST', body: formData });
      const uploadResult = await uploadResponse.json().catch(() => ({}));
      if (!uploadResponse.ok || uploadResult.status !== 'success') throw new Error(uploadResult.message || uploadResult.error || 'Track upload failed');
      overlay.innerHTML = `<div style="padding:28px 20px 38px;text-align:center;color:#00ff66;font-size:1rem">✅ ${status === 'draft' ? 'Draft saved' : 'Track published'}<br><span style="font-size:.82rem;color:#fff">${escHtml(uploadResult.track?.title || title)}</span></div>`;
      setTimeout(() => { overlay.remove(); _loadMusicLibrary(address); }, 1400);
    } catch (error) {
      submitBtn.disabled = false;
      submitBtn.textContent = 'Upload track';
      showError(error?.message || 'Upload failed');
    }
  });
}
function _showTipModal() {
  if (!_musicSession?.artist_address) {
    alert('No artist address available for this track.');
    return;
  }
  const artistAddr = _musicSession.artist_address;
  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000000aa;z-index:999;display:flex;align-items:flex-end;justify-content:center;';
  overlay.innerHTML = `
    <div style="background:#13112a;border-radius:16px 16px 0 0;width:100%;max-width:480px;padding:20px 20px 32px">
      <div style="font-size:1rem;font-weight:700;color:#fff;margin-bottom:16px">💰 Send Tip to Artist</div>
      <div style="font-size:.8rem;color:var(--muted);margin-bottom:12px;word-break:break-all">${escHtml(artistAddr)}</div>
      <label style="font-size:.82rem;color:var(--muted)">Amount (THR)</label>
      <input type="number" id="tipAmount" class="input" value="1.00" min="0.01" step="0.01" inputmode="decimal" style="margin-bottom:14px">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <button id="tipCancel" class="btn btn--ghost" style="padding:12px">Cancel</button>
        <button id="tipSend" class="btn btn--primary" style="padding:12px">Send Tip</button>
      </div>
      <div id="tipErr" style="margin-top:10px;color:#ff6b6b;font-size:.82rem;display:none"></div>
    </div>`;
  document.body.appendChild(overlay);
  overlay.querySelector('#tipCancel').addEventListener('click', () => overlay.remove());
  let tipIdempotencyKey = null;
  let tipAmountForKey = null;
  overlay.querySelector('#tipSend').addEventListener('click', async () => {
    const amount = parseFloat(overlay.querySelector('#tipAmount').value);
    const errorEl = overlay.querySelector('#tipErr');
    if (!amount || amount <= 0) { errorEl.textContent = 'Enter a valid amount'; errorEl.style.display = ''; return; }
    const address = getActiveAddr();
    const trackId = _musicSession?.track_id || '';
    if (!trackId) { errorEl.textContent = 'Play a track before sending a tip'; errorEl.style.display = ''; return; }
    if (tipAmountForKey !== amount) {
      tipIdempotencyKey = `music-tip-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
      tipAmountForKey = amount;
    }
    const sendBtn = overlay.querySelector('#tipSend');
    sendBtn.disabled = true;
    sendBtn.textContent = 'Sending…';
    try {
      const signed = await _buildMusicSignedRequest('tip', {
        track_id: trackId,
        amount,
        token_symbol: 'THR',
        idempotency_key: tipIdempotencyKey,
      });
      const response = await fetch(`${API_WRITE}/api/v1/music/tip`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...signed,
          address,
          from_address: address,
          track_id: trackId,
          amount,
          token_symbol: 'THR',
          idempotency_key: tipIdempotencyKey,
        }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok || result.status !== 'success') {
        throw new Error(result.message || result.error || 'Tip failed');
      }
      overlay.innerHTML = `<div style="padding:24px 20px 40px;text-align:center;color:#00ff66;font-size:1rem">✅ Tip sent! TXid: ${escHtml(result.tx_id || result.tx_hash || result.txid || 'ok')}</div>`;
      setTimeout(() => overlay.remove(), 2500);
    } catch (e) {
      sendBtn.disabled = false;
      sendBtn.textContent = 'Send Tip';
      errorEl.textContent = e.message || 'Send failed';
      errorEl.style.display = '';
    }
  });
}

function escHtml(s) { return (s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }

async function _playTrack(track) {
  const address = getActiveAddr();
  if (_musicSession) await _stopMusic();

  // Detect car environment for GPS + T2E boost
  const carCtx = _detectCarPlayOrAuto();
  if (carCtx.likelyCar) _startGpsTracking();

  // Register Media Session API (shows controls on CarPlay / lock screen)
  if ('mediaSession' in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({
      title:  track.title  || 'Unknown',
      artist: track.artist || 'Thronos Music',
      album:  'Thronos Network',
    });
    navigator.mediaSession.setActionHandler('stop',          _stopMusic);
    navigator.mediaSession.setActionHandler('pause',         _stopMusic);
    navigator.mediaSession.setActionHandler('previoustrack', _playPrev);
    navigator.mediaSession.setActionHandler('nexttrack',     _playNext);
  }


  // Start a signed session. GPS is evidence-only and cannot settle rewards.
  try {
    const source = carCtx.likelyCar ? (carCtx.isIOS ? 'carplay' : 'android_auto') : 'pwa';
    const context = {
      tenant_id: 'thronos_music',
      app_id: 'thronos_wallet_pwa',
      device_id: _musicDeviceId(),
      source,
    };
    const idempotencyKey = `music-start-${track.id}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    const signed = await _buildMusicSignedRequest('music_session_start', {
      ...context,
      idempotency_key: idempotencyKey,
      track_id: track.id,
      artist_address: track.artist_address || '',
    });
    const carPayload = carCtx.likelyCar
      ? { car_context: true, platform: source }
      : {};
    const r = await fetch(`${API_WRITE}/api/music/session/start`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ...signed,
        address,
        ...context,
        idempotency_key: idempotencyKey,
        track_id: track.id,
        artist_address: track.artist_address || '',
        ...carPayload,
      }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok || !d.session_id) throw new Error(d.error || 'Music session start failed');
    _musicSession = {
      session_id: d.session_id,
      track_id: track.id,
      artist_address: d.artist_address || track.artist_address || '',
      started: Date.now(),
      car: carCtx.likelyCar,
      ...context,
      start_idempotency_key: idempotencyKey,
      end_idempotency_key: `music-end-${d.session_id}`,
    };
  } catch (error) {
    console.warn('[Music] Signed session start failed', error);
    _musicSession = null;
  }

  // Audio playback.  // Audio playback. Prefer the wallet-bound encrypted IndexedDB copy. If no
  // local copy exists, use the normal stream while online.
  let playbackUrl = track.url || '';
  try {
    const cachedAudio = await _loadCachedMusicAudio(address, track.id);
    if (cachedAudio) {
      _musicObjectUrl = URL.createObjectURL(cachedAudio.blob);
      playbackUrl = _musicObjectUrl;
    }
  } catch {
    // A stale/corrupt local record must not block online playback.
    await _musicCacheDelete(address, track.id).catch(() => {});
  }
  if (playbackUrl) {
    if (_musicAudio) { _musicAudio.pause(); _musicAudio = null; }
    _musicAudio = new Audio(playbackUrl);
    _musicAudio.play().catch(() => {});
    _musicAudio.addEventListener('ended', _playNext);
    _musicAudio.addEventListener('timeupdate', () => {
      const progressEl = document.getElementById('npProgress');
      if (progressEl && _musicAudio && _musicAudio.duration) {
        progressEl.style.width = (_musicAudio.currentTime / _musicAudio.duration * 100).toFixed(1) + '%';
      }
    });
  }

  // Update UI
  const np = document.getElementById('nowPlaying');
  if (np) {
    np.style.display = '';
    const npTitle = document.getElementById('npTitle');
    if (npTitle) npTitle.textContent = track.title || '—';
    const npArtist = document.getElementById('npArtist');
    if (npArtist) {
      npArtist.textContent = track.artist || '';
      if (track.artist_address) {
        npArtist.onclick = () => _showArtistProfile(track.artist_address, track.artist || '');
        npArtist.style.textDecoration = 'underline';
      }
    }
    const badge = document.getElementById('carPlayBadge');
    if (badge) badge.style.display = carCtx.likelyCar ? '' : 'none';

    // Wire play/pause button
    const ppBtn = document.getElementById('playPauseBtn');
    if (ppBtn) {
      ppBtn.textContent = '⏸ Pause';
      ppBtn.onclick = () => {
        if (!_musicAudio) return;
        if (_musicAudio.paused) {
          _musicAudio.play().catch(() => {});
          ppBtn.textContent = '⏸ Pause';
        } else {
          _musicAudio.pause();
          ppBtn.textContent = '▶ Resume';
        }
      };
    }

    // Wire prev/next buttons
    const prevBtn = document.getElementById('prevBtn');
    if (prevBtn) prevBtn.onclick = _playPrev;
    const nextBtn = document.getElementById('nextBtn');
    if (nextBtn) nextBtn.onclick = _playNext;

    // Refresh track list rows to show active state
    document.querySelectorAll('.music-track-row').forEach(row => {
      const isActive = row.dataset.tid === (track.id || '');
      row.querySelector('.tx-item__dir').textContent = isActive ? '🎵' : '▶';
      row.querySelector('.tx-item__dir').style.background = isActive ? '#3a1080' : '#1a1040';
      row.querySelector('.tx-item__dir').style.color      = isActive ? '#fff'    : '#b08cf8';
      row.querySelector('.tx-item__label').style.color    = isActive ? '#b08cf8' : '';
      row.querySelector('.tx-item__amount').textContent   = isActive ? '▶ Playing' : '+T2E';
      row.style.border = isActive ? '1px solid #7c5cbf' : '';
    });
  }


  // Individual GPS points are signed and sent by _startGpsTracking().
  const tick = setInterval(() => {
    const timerEl = document.getElementById('sessionTimer');
    if (!timerEl || !_musicSession) { clearInterval(tick); return; }
    const sec = Math.floor((Date.now() - _musicSession.started) / 1000);
    timerEl.textContent = `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2,'0')}`;
  }, 1000);

}

function _playPrev() {
  if (!_trackQueue.length) return;
  _trackQueueIdx = (_trackQueueIdx - 1 + _trackQueue.length) % _trackQueue.length;
  _playTrack(_trackQueue[_trackQueueIdx]);
}
function _playNext() {
  if (!_trackQueue.length) return;
  _trackQueueIdx = (_trackQueueIdx + 1) % _trackQueue.length;
  _playTrack(_trackQueue[_trackQueueIdx]);
}

async function _showArtistProfile(artistAddr, artistName) {
  try {
    const r = await fetch(`${API_WRITE}/api/v1/music/artist/${encodeURIComponent(artistAddr)}`);
    const d = r.ok ? await r.json() : {};

    const overlay = document.createElement('div');
    overlay.style.cssText = 'position:fixed;inset:0;background:#000000aa;z-index:999;display:flex;align-items:flex-end;justify-content:center;';
    overlay.innerHTML = `
      <div style="background:#13112a;border-radius:16px 16px 0 0;width:100%;max-width:480px;padding:20px 20px 32px;max-height:70vh;overflow-y:auto">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:14px">
          <div>
            <div style="font-size:1.1rem;font-weight:700;color:#fff">${escHtml(d.name || artistName || 'Artist')}</div>
            <div style="font-size:.75rem;color:var(--muted);font-family:monospace">${escHtml(artistAddr.slice(0,18))}…</div>
          </div>
          <button id="apClose" style="background:none;border:none;color:var(--muted);font-size:1.4rem;cursor:pointer">✕</button>
        </div>
        ${d.bio ? `<p style="font-size:.82rem;color:var(--muted);margin-bottom:14px">${escHtml(d.bio)}</p>` : ''}
        <div style="font-size:.72rem;color:var(--accent);text-transform:uppercase;letter-spacing:1px;margin-bottom:8px">Tracks</div>
        ${(d.tracks || []).slice(0,10).map(_renderTrackRow).join('') || '<p style="color:var(--muted);font-size:.82rem">No tracks</p>'}
        <button class="btn btn--primary mt8" id="apTip" style="width:100%;padding:12px;margin-top:14px">💰 Send Tip</button>
      </div>`;
    document.body.appendChild(overlay);
    overlay.querySelector('#apClose').addEventListener('click', () => overlay.remove());
    overlay.querySelector('#apTip').addEventListener('click', () => {
      if (!_musicSession) _musicSession = { artist_address: artistAddr };
      else _musicSession.artist_address = artistAddr;
      overlay.remove();
      _showTipModal();
    });
    _bindMusicTrackRows(overlay, getActiveAddr());
    overlay.querySelectorAll('.music-track-row').forEach(row => {
      row.addEventListener('click', () => overlay.remove(), { once: true });
    });
  } catch {
    alert('Could not load artist profile');
  }
}

async function _stopMusic() {
  if (_musicAudio) { _musicAudio.pause(); _musicAudio = null; }
  if (_musicObjectUrl) {
    URL.revokeObjectURL(_musicObjectUrl);
    _musicObjectUrl = null;
  }
  _stopGpsTracking();
  if (_musicSession?._gpsInterval) clearInterval(_musicSession._gpsInterval);

  // GPS points are local evidence only; each point was sent signed above.
  _gpsPoints = [];


  if (_musicSession?.session_id) {
    try {
      const session = _musicSession;
      const signed = await _buildMusicSignedRequest('music_session_end', {
        tenant_id: session.tenant_id,
        app_id: session.app_id,
        device_id: session.device_id,
        session_id: session.session_id,
        idempotency_key: session.end_idempotency_key || `music-end-${session.session_id}`,
      });
      const r = await fetch(`${API_WRITE}/api/music/session/end`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...signed,
          address: getActiveAddr(),
          tenant_id: session.tenant_id,
          app_id: session.app_id,
          device_id: session.device_id,
          source: session.source,
          session_id: session.session_id,
          idempotency_key: session.end_idempotency_key || `music-end-${session.session_id}`,
          reason: 'stop',
          tip_amount: 0,
        }),
      });
      if (!r.ok) throw new Error('Music session end failed');
    } catch (error) {
      console.warn('[Music] Signed session end failed', error);
    }
  }

  _musicSession = null;  _musicSession = null;

  const np = document.getElementById('nowPlaying');
  if (np) np.style.display = 'none';

  if ('mediaSession' in navigator) {
    navigator.mediaSession.setActionHandler('stop',          null);
    navigator.mediaSession.setActionHandler('pause',         null);
    navigator.mediaSession.setActionHandler('previoustrack', null);
    navigator.mediaSession.setActionHandler('nexttrack',     null);
  }
}

async function _pwaConfirmSend(address, to, amount, token) {
  return requireTxApproval({
    action: 'Send',
    address,
    lines: [
      { label: 'Amount', value: `${amount} ${token}` },
      { label: 'To', value: to },
    ],
  });
}


function showSend(preselectedToken = null, prefillAddr = null) {
  _currentSurface = 'send';
  const address = getActiveAddr();

  const NETWORKS_DEF = [
    { id: 'thronos', label: '🔗 THR',  placeholder: 'THR…',       addrKey: null },
    { id: 'bitcoin', label: '₿ BTC',   placeholder: 'bc1… or 1…', addrKey: 'btc' },
    { id: 'ethereum',label: 'Ξ ETH',   placeholder: '0x…',        addrKey: 'evm' },
    { id: 'bnb',     label: '🔶 BNB',  placeholder: '0x…',        addrKey: 'evm' },
    { id: 'arbitrum',label: '🔵 ARB',  placeholder: '0x…',        addrKey: 'evm' },
    { id: 'base',    label: '⬛ Base', placeholder: '0x…',        addrKey: 'evm' },
    { id: 'polygon', label: '🟣 POL',  placeholder: '0x…',        addrKey: 'evm' },
    { id: 'solana',  label: '◎ SOL',   placeholder: 'So…',        addrKey: 'sol' },
    { id: 'xrp',     label: '✕ XRP',   placeholder: 'r…',         addrKey: 'xrp' },
  ];

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">Send</span>
        <span style="width:36px"></span>
      </div>
      <div class="card mt16">
        <!-- Network selector -->
        <label style="color:var(--muted);font-size:.82rem;margin-bottom:6px;display:block">Network</label>
        <div style="display:flex;gap:0;overflow-x:auto;border:1px solid #2a2050;border-radius:8px;margin-bottom:12px" id="netTabs">
          ${NETWORKS_DEF.map((n,i) => `<button class="send-net-tab${i===0?' active':''}" data-net="${n.id}" style="flex:1;min-width:56px;padding:8px 6px;background:${i===0?'#1a1040':'transparent'};border:none;color:${i===0?'#b08cf8':'var(--muted)'};font-size:.75rem;cursor:pointer;white-space:nowrap;border-right:1px solid #2a2050">${n.label}</button>`).join('')}
        </div>
        <!-- Deposit address for current network -->
        <div id="depositAddrRow" style="display:none;background:#12122a;border:1px solid #2a2050;border-radius:8px;padding:8px 10px;margin-bottom:10px;font-size:.75rem">
          <div style="color:var(--muted);font-size:.7rem;text-transform:uppercase;letter-spacing:1px;margin-bottom:3px">Your address on this network</div>
          <div id="depositAddrVal" style="font-family:monospace;color:#b08cf8;word-break:break-all"></div>
        </div>
        <!-- Token -->
        <label style="color:var(--muted);font-size:.82rem">Token</label>
        <select id="tokenSel" class="input" style="cursor:pointer">
          <option value="THR">THR — Thronos</option>
          ${preselectedToken && preselectedToken !== 'THR' ? `<option value="${escHtml(preselectedToken)}" selected>${escHtml(preselectedToken)}</option>` : ''}
        </select>
        <!-- Recipient -->
        <label style="color:#b08cf8;font-size:.88rem;margin-bottom:6px;display:block;font-weight:600">Recipient address</label>
        <div style="display:flex;gap:8px;align-items:stretch;margin-bottom:12px">
          <input type="text" id="toAddr" class="input" placeholder="THR… or 0x…" value="${escHtml(prefillAddr||'')}" autocomplete="off" autocorrect="off" spellcheck="false" style="flex:1;margin-bottom:0;padding:14px 14px;font-family:'Courier New',monospace;font-size:1rem;letter-spacing:.3px;border:2px solid #7c5cbf;border-radius:10px;background:#0d0a1a;color:#e8e0ff;min-height:52px">
          <button id="scanAddrBtn" class="btn btn--ghost" style="padding:10px 14px;font-size:1.3rem;flex-shrink:0;line-height:1;min-width:52px;min-height:52px;border-radius:10px;border:2px solid #7c5cbf;background:#1a1040;display:flex;align-items:center;justify-content:center" title="Scan QR">📷</button>
        </div>
        <!-- Amount -->
        <label style="color:var(--muted);font-size:.82rem">Amount</label>
        <input type="number" id="amount" class="input" placeholder="0.00" min="0.000001" step="any" inputmode="decimal">
        <!-- Speed -->
        <div style="display:flex;gap:8px;margin-top:8px" id="speedRow">
          <button class="btn btn--ghost speed-btn active" data-speed="fast" style="flex:1;padding:8px;font-size:.8rem;border:1px solid #7c5cbf;background:#1a1040">⚡ Fast <span style="color:var(--muted);font-size:.72rem">0.5%</span></button>
          <button class="btn btn--ghost speed-btn" data-speed="slow" style="flex:1;padding:8px;font-size:.8rem">🐢 Slow <span style="color:var(--muted);font-size:.72rem">0.09%</span></button>
        </div>
        <button class="btn btn--primary mt8" id="sendBtn">Send</button>
        <div id="err" class="banner banner--error hidden"></div>
        <div id="ok" class="banner banner--success hidden"></div>
      </div>
    </div>
  `);

  let selectedNetwork = 'thronos';
  let selectedSpeed = 'fast';
  let cachedEvmAddr = null;
  const { privHex } = unlocked.get(address) || {};

  // Pre-derive EVM address from signing context only — never from fallback source
  if (_pwaSigningCtx?.privHex) {
    _deriveEvmAddress(_pwaSigningCtx.privHex).then(a => {
      if (a && !_EVM_BLOCKED_SENDERS.has(a.toLowerCase())) cachedEvmAddr = a;
    }).catch(() => {});
  }

  let btcAddr = '', solAddr = '', xrpAddr = '';
  if (privHex) {
    _fetchBtcAddress(privHex, address).then(a => {
      btcAddr = a;
      if (selectedNetwork === 'bitcoin') {
        const depVal = document.getElementById('depositAddrVal');
        if (depVal) depVal.textContent = getDepositAddr('bitcoin');
      }
    }).catch(() => {});
  }
  // Fetch SOL/XRP addresses from wallet profile
  fetch(`${API_WRITE}/wallet_data/${encodeURIComponent(address)}`).then(r => r.json()).then(d => {
    solAddr = d?.sol_address || d?.addresses?.sol || '';
    xrpAddr = d?.xrp_address || d?.addresses?.xrp || '';
  }).catch(() => {});

  const getDepositAddr = (netId) => {
    if (netId === 'bitcoin') return btcAddr || '(unlock wallet to see)';
    if (['ethereum','bnb','arbitrum','base','polygon'].includes(netId)) {
      if (cachedEvmAddr && _EVM_BLOCKED_SENDERS.has(cachedEvmAddr.toLowerCase())) return '(address error — contact support)';
      return cachedEvmAddr || '(unlock wallet to see)';
    }
    if (netId === 'solana') return solAddr || '(SOL address — check wallet profile)';
    if (netId === 'xrp') return xrpAddr || '(XRP address — check wallet profile)';
    return address;
  };

  const switchNet = (netId) => {
    selectedNetwork = netId;
    const def = NETWORKS_DEF.find(n => n.id === netId);
    document.querySelectorAll('.send-net-tab').forEach(b => {
      const isActive = b.dataset.net === netId;
      b.style.background = isActive ? '#1a1040' : 'transparent';
      b.style.color = isActive ? '#b08cf8' : 'var(--muted)';
    });
    const toEl = document.getElementById('toAddr');
    if (toEl) toEl.placeholder = def?.placeholder || '…';
    // Show deposit address for non-Thronos networks
    const depRow = document.getElementById('depositAddrRow');
    const depVal = document.getElementById('depositAddrVal');
    const speedRow = document.getElementById('speedRow');
    if (netId !== 'thronos') {
      if (depRow) depRow.style.display = '';
      if (depVal) depVal.textContent = getDepositAddr(netId);
      if (speedRow) speedRow.style.display = 'none';
    } else {
      if (depRow) depRow.style.display = 'none';
      if (speedRow) speedRow.style.display = '';
    }
    // Update token selector
    const sel = document.getElementById('tokenSel');
    if (sel) {
      const tokensByNet = {
        thronos:  ['THR','WBTC','L2E','T2E','JAM'],
        bitcoin:  ['BTC'],
        ethereum: ['ETH','USDT','USDC','WBTC'],
        bnb:      ['BNB','USDT','USDC','BUSD'],
        arbitrum: ['ETH','USDT','USDC','ARB'],
        base:     ['ETH','USDC','USDT'],
        polygon:  ['POL','USDT','USDC'],
        solana:   ['SOL'],
        xrp:      ['XRP'],
      };
      const tokens = tokensByNet[netId] || ['THR'];
      sel.innerHTML = tokens.map(t => `<option value="${t}"${t === (preselectedToken||tokens[0])?' selected':''}>${t}</option>`).join('');
    }
  };

  document.querySelectorAll('.send-net-tab').forEach(b => {
    b.addEventListener('click', () => switchNet(b.dataset.net));
  });

  document.querySelectorAll('.speed-btn').forEach(b => {
    b.addEventListener('click', () => {
      selectedSpeed = b.dataset.speed;
      document.querySelectorAll('.speed-btn').forEach(x => {
        x.style.background = x.dataset.speed === selectedSpeed ? '#1a1040' : 'transparent';
        x.style.borderColor = x.dataset.speed === selectedSpeed ? '#7c5cbf' : 'var(--border)';
      });
    });
  });

  document.getElementById('backBtn').addEventListener('click', showWallet);
  document.getElementById('scanAddrBtn').addEventListener('click', () => {
    _openQrScannerForAddress(addr => { const el = document.getElementById('toAddr'); if (el) el.value = addr; });
  });

  // Populate token selector from live balances (Thronos only)
  fetchBalances(address).then(data => {
    if (selectedNetwork !== 'thronos') return;
    const tokens = Array.isArray(data?.tokens) ? data.tokens.filter(t => Number(t.balance) > 0) : [];
    const sel = document.getElementById('tokenSel');
    if (!sel || !tokens.length) return;
    sel.innerHTML = tokens.map(t =>
      `<option value="${escHtml(t.symbol)}" ${t.symbol === (preselectedToken||'THR') ? 'selected' : ''}>${escHtml(t.symbol)} — ${escHtml(t.name||t.symbol)}</option>`
    ).join('');
  }).catch(() => {});

  document.getElementById('sendBtn').addEventListener('click', async () => {
    const to = document.getElementById('toAddr').value.trim();
    const amount = parseFloat(document.getElementById('amount').value);
    const token = document.getElementById('tokenSel').value;

    if (!to) { setError('Enter a recipient address'); return; }
    if (!amount || amount <= 0) { setError('Enter a valid amount'); return; }

    if (!privHex && !_pwaSigningCtx?.privHex) { setError('Wallet is locked — please unlock first'); return; }

    const confirmed = await _pwaConfirmSend(address, to, amount, token);
    if (!confirmed) return;

    const btn = document.getElementById('sendBtn');
    btn.disabled = true; btn.textContent = 'Sending…'; setError(null);
    try {
      let result;
      if (selectedNetwork === 'thronos') {
        result = await sendToken(address, to.toUpperCase(), amount, token, privHex);
      } else if (['ethereum','bnb','arbitrum','base','polygon'].includes(selectedNetwork)) {
        if (!cachedEvmAddr) throw new Error('EVM address not available — unlock wallet first');
        const guard = await _pwaEvmSendGuard(selectedNetwork, cachedEvmAddr);
        if (!guard.ok) throw new Error(guard.userMsg);
        const nonce = await _pwaEvmRpc(selectedNetwork, 'eth_getTransactionCount', [cachedEvmAddr, 'latest']);
        const gasPrice = await _pwaEvmRpc(selectedNetwork, 'eth_gasPrice', []);
        const nativeTokens = { ethereum:'ETH', bnb:'BNB', arbitrum:'ETH', base:'ETH', polygon:'POL' };
        const isNative = token === nativeTokens[selectedNetwork] || token === 'ETH';
        let txData = '0x', txTo = to, txValue = 0n, gasLimit = 21000n;
        if (!isNative) {
          const tkCfg = (_EVM_TOKENS[selectedNetwork] || {})[token];
          if (!tkCfg) throw new Error(`Token ${token} not configured for ${selectedNetwork}`);
          txData = _pwaEncodeErc20Transfer(to, amount, tkCfg.decimals);
          txTo = tkCfg.contract;
          gasLimit = 65000n;
        } else {
          txValue = BigInt(Math.round(amount * 1e18));
        }
        const txHash = await _pwaEvmSignAndBroadcast({
          network: selectedNetwork, from: cachedEvmAddr, to: txTo,
          value: txValue, data: txData, gasLimit, gasPrice, nonce,
        });
        result = { txid: txHash };
      } else if (selectedNetwork === 'bitcoin') {
        result = await sendToken(address, to, amount, 'BTC', privHex);
      } else if (selectedNetwork === 'solana' || selectedNetwork === 'xrp') {
        result = await _pwaSendSignedIntent(address, to.trim(), amount, token);
      } else {
        throw new Error('Unsupported network');
      }
      setSuccess(`Sent! TX: ${result.tx_hash || result.txid || result.tx || 'submitted'}`);
      btn.textContent = 'Sent ✓';
      setTimeout(showWallet, 3000);
    } catch (err) {
      btn.disabled = false; btn.textContent = 'Send';
      setError(err.message || 'Transaction failed');
    }
  });
}


// ─── Receive screen ───────────────────────────────────────────────────────────

function showReceive() {
  _currentSurface = 'receive';
  const address = getActiveAddr();
  const qr = `https://api.qrserver.com/v1/create-qr-code/?data=${encodeURIComponent(address)}&size=180x180&color=ffffff&bgcolor=0a0a0f&margin=8`;

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span class="header__title">Receive THR</span>
        <span style="width:36px"></span>
      </div>
      <div class="card mt16" style="align-items:center;gap:20px">
        <div class="qr-wrapper"><img src="${qr}" alt="QR" loading="lazy"></div>
        <p class="address-full">${address}</p>
        <button class="btn btn--primary" id="copyBtn">Copy Address</button>
        <div id="ok" class="banner banner--success hidden" style="width:100%;text-align:center"></div>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);
  document.getElementById('copyBtn').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(address); } catch {}
    setSuccess('Address copied!');
    const btn = document.getElementById('copyBtn');
    if (btn) { btn.textContent = 'Copied!'; setTimeout(() => { if (btn) btn.textContent = 'Copy Address'; }, 2000); }
  });
}

// ─── Swap ─────────────────────────────────────────────────────────────────────

async function showSwap(preselectedIn = null) {
  const address = getActiveAddr();
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  // Fetch tokens and pools for the selector
  let tokens = ['THR', 'WBTC', 'L2E', 'USDT'];
  try {
    const [pr, tr] = await Promise.all([
      fetch(`${API_BASE}/api/v1/pools`).then(r => r.json()).catch(() => ({})),
      fetch(`${API_BASE}/api/v1/tokens`).then(r => r.json()).catch(() => ({})),
    ]);
    const poolSyms = new Set();
    (pr.pools || []).forEach(p => {
      if (p.token_a) poolSyms.add(p.token_a.toUpperCase());
      if (p.token_b) poolSyms.add(p.token_b.toUpperCase());
    });
    (tr.tokens || []).forEach(t => poolSyms.add((t.symbol || '').toUpperCase()));
    if (poolSyms.size) tokens = [...poolSyms].filter(s => s);
  } catch {}

  const makeOptions = (selected) => tokens.map(t => `<option value="${t}" ${t === selected ? 'selected' : ''}>${t}</option>`).join('');

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span style="font-weight:700;color:#fff">🔄 Swap</span>
        <span></span>
      </div>
      <div class="card" style="padding:16px;margin-top:10px">
        <label style="font-size:.82rem;color:var(--muted)">From</label>
        <div style="display:flex;gap:8px;margin-bottom:12px">
          <select id="tokenIn" class="input" style="flex:1">${makeOptions(preselectedIn || 'THR')}</select>
          <input type="number" id="amountIn" class="input" style="flex:2" placeholder="0.00" min="0.000001" step="0.000001" inputmode="decimal">
        </div>
        <div style="text-align:center;margin:4px 0">
          <button id="swapDir" style="background:none;border:none;color:var(--accent);font-size:1.4rem;cursor:pointer">⇅</button>
        </div>
        <label style="font-size:.82rem;color:var(--muted)">To</label>
        <select id="tokenOut" class="input" style="margin-bottom:12px">${makeOptions('WBTC')}</select>

        <div id="quoteBox" style="background:#0d0a1a;border-radius:8px;padding:10px;margin-bottom:12px;min-height:48px;display:flex;align-items:center;justify-content:center">
          <span style="color:var(--muted);font-size:.85rem">Enter amount to see quote</span>
        </div>

        <button class="btn btn--primary" id="getQuoteBtn" style="width:100%;margin-bottom:8px">Get Quote</button>
        <button class="btn btn--primary" id="swapExecBtn" style="width:100%;display:none;background:#00c853">Swap Now</button>
        <div id="swapErr" style="color:#ff6b6b;font-size:.82rem;margin-top:8px;display:none"></div>
        <div id="swapOk" style="color:#00ff66;font-size:.82rem;margin-top:8px;display:none"></div>
      </div>
      <div class="card" style="padding:12px;margin-top:10px;opacity:.7;text-align:center;font-size:.82rem;color:var(--muted)">
        🌉 Cross-chain THR/USDT via Binance — <em>coming soon</em>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);

  let lastQuote = null;

  const setSwapErr = (msg) => {
    const e = document.getElementById('swapErr');
    if (e) { e.textContent = msg || ''; e.style.display = msg ? '' : 'none'; }
  };
  const setSwapOk = (msg) => {
    const e = document.getElementById('swapOk');
    if (e) { e.textContent = msg || ''; e.style.display = msg ? '' : 'none'; }
  };

  document.getElementById('swapDir').addEventListener('click', () => {
    const ti = document.getElementById('tokenIn');
    const to = document.getElementById('tokenOut');
    const tmp = ti.value; ti.value = to.value; to.value = tmp;
    document.getElementById('swapExecBtn').style.display = 'none';
    lastQuote = null;
  });

  document.getElementById('getQuoteBtn').addEventListener('click', async () => {
    const tokenIn = document.getElementById('tokenIn').value;
    const tokenOut = document.getElementById('tokenOut').value;
    const amtIn = parseFloat(document.getElementById('amountIn').value);
    const qb = document.getElementById('quoteBox');
    setSwapErr(null);
    document.getElementById('swapExecBtn').style.display = 'none';
    lastQuote = null;

    if (!amtIn || amtIn <= 0) { setSwapErr('Enter a valid amount'); return; }
    if (tokenIn === tokenOut) { setSwapErr('Select different tokens'); return; }

    qb.innerHTML = '<span style="color:var(--muted)">Getting quote…</span>';
    try {
      const r = await fetch(`${API_BASE}/api/swap/quote?token_in=${encodeURIComponent(tokenIn)}&token_out=${encodeURIComponent(tokenOut)}&amount_in=${encodeURIComponent(amtIn)}`);
      const d = await r.json();
      if (!r.ok || d.status !== 'success') {
        qb.innerHTML = '<span style="color:#ff6b6b">No route found</span>';
        return;
      }
      lastQuote = d;
      const impact = d.price_impact ? ` (${(d.price_impact * 100).toFixed(2)}% impact)` : '';
      qb.innerHTML = `
        <div style="text-align:center">
          <div style="color:#00ff66;font-size:1.1rem;font-weight:700">${Number(d.amount_out).toLocaleString(undefined, {maximumFractionDigits:8})} ${tokenOut}</div>
          <div style="color:var(--muted);font-size:.78rem">fee: ${d.fee || '~'} ${tokenIn}${impact}</div>
          <div style="color:var(--muted);font-size:.75rem">Rate: 1 ${tokenIn} ≈ ${(d.amount_out / amtIn).toFixed(6)} ${tokenOut}</div>
        </div>`;
      document.getElementById('swapExecBtn').style.display = '';
    } catch {
      qb.innerHTML = '<span style="color:#ff6b6b">Quote failed</span>';
    }
  });

  document.getElementById('swapExecBtn').addEventListener('click', async () => {
    if (!lastQuote) { setSwapErr('Get a quote first'); return; }
    if (!_pwaSigningCtx?.privHex) {
      const ws = window.walletSession;
      if (!ws || (ws.isLocked && ws.isLocked())) {
        setSwapErr('Unlock wallet with biometric/passkey to approve this action.'); return;
      }
    }
    const tokenIn = document.getElementById('tokenIn').value;
    const tokenOut = document.getElementById('tokenOut').value;
    const amtIn = parseFloat(document.getElementById('amountIn').value);
    const minOut = lastQuote.amount_out * 0.97; // 3% slippage tolerance

    const approved = await requireTxApproval({
      action: 'Swap',
      address,
      lines: [
        { label: 'From', value: `${amtIn} ${tokenIn}` },
        { label: 'To (est.)', value: `${Number(lastQuote.amount_out).toFixed(6)} ${tokenOut}` },
        { label: 'Slippage', value: '3%' },
      ],
    });
    if (!approved) return;

    const btn = document.getElementById('swapExecBtn');
    btn.disabled = true; btn.textContent = 'Swapping…';
    setSwapErr(null); setSwapOk(null);

    try {
      const ws = window.walletSession;
      const payload = { token_in: tokenIn, token_out: tokenOut, amount_in: amtIn, min_amount_out: minOut };
      let r, d;

      if (ws && ws.buildWalletActionIntent && !(ws.isLocked && ws.isLocked())) {
        const intent = await ws.buildWalletActionIntent(
          'swap',
          { from_thr: address, wallet_id: address, chain: 'thronos', asset: tokenIn, amount: String(amtIn), recipient: tokenOut },
          payload
        );
        const { signature, public_key } = await ws.signWalletActionIntent(intent);
        r = await fetch(`${API_WRITE}/api/wallet/v1/swap`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ intent, signature, public_key, payload }),
        });
      } else if (_pwaSigningCtx?.privHex) {
        const { secp256k1, sha256 } = await _loadNobleLibs();
        const privBytes = hexToBytes(_pwaSigningCtx.privHex.replace(/^0x/, ''));
        const pubBytes = secp256k1.getPublicKey(privBytes, true);
        const nonce = bytesToHex(crypto.getRandomValues(new Uint8Array(16)));
        const ts = new Date().toISOString();
        const sigPayload = { action: 'swap', canonical_v1_address: address, nonce, payload: {}, timestamp: ts };
        const sigJson = JSON.stringify(sigPayload, Object.keys(sigPayload).sort());
        const hash = sha256(new TextEncoder().encode(sigJson));
        let sig;
        if (typeof secp256k1.sign === 'function') {
          sig = secp256k1.sign(hash, privBytes, { lowS: true });
        } else {
          sig = await secp256k1.signAsync(hash, privBytes, { lowS: true });
        }
        const sigHex = sig.toCompactHex();
        r = await fetch(`${API_WRITE}/api/swap/execute`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            ...payload, trader_thr: address, canonical_v1_address: address,
            action: 'swap', nonce, timestamp: ts,
            signature: sigHex, public_key: bytesToHex(pubBytes),
          }),
        });
      } else {
        throw new Error('wallet_locked');
      }

      d = await r.json().catch(() => ({}));
      if (r.ok && d.status === 'success') {
        setSwapOk(`✅ Swapped! Received ${Number(d.amount_out).toLocaleString(undefined, {maximumFractionDigits:8})} ${tokenOut}`);
        btn.textContent = 'Swap Now';
        btn.disabled = false;
        lastQuote = null;
        document.getElementById('quoteBox').innerHTML = '<span style="color:var(--muted)">Enter amount to see quote</span>';
      } else {
        throw new Error(d.message || d.error || 'swap_failed');
      }
    } catch (e) {
      setSwapErr(e.message === 'wallet_locked' ? 'Unlock wallet with biometric/passkey to approve this action.' : (e.message || 'Swap failed'));
      btn.disabled = false; btn.textContent = 'Swap Now';
    }
  });
}

// ─── Pools ────────────────────────────────────────────────────────────────────

const HISTORY_FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'sent', label: '📤 Sent' },
  { key: 'received', label: '📥 Received' },
  { key: 'thr_transfer', label: 'THR' },
  { key: 'token_transfer', label: 'Tokens' },
  { key: 'swap', label: 'Swaps' },
  { key: 'liquidity', label: '💧 Liquidity' },
  { key: 'evm_sends', label: '🔄 EVM Transfers' },
  { key: 'pledge', label: 'Pledges' },
  { key: 'crosschain', label: 'Cross-Chain' },
  { key: 'bridge', label: 'Bridge' },
  { key: 'mining_reward', label: 'Mining' },
];

// Event types that belong to "pledge" filter category
const _PLEDGE_EVENT_TYPES = new Set([
  'pledge', 'pledge_usdt_bnb_confirmed',
]);

// Event types that belong to "deposits" filter category
const _DEPOSIT_FILTER_TYPES = new Set([
  'pool_external_deposit_detected',
  'pool_add_liquidity_external_tx_confirmed',
  'crosschain_deposit_detected',
  'crosschain_deposit_confirmed',
  'bridge_deposit_detected',
  'token_receive',
  'evm_token_receive',
]);

// Event types that belong to "liquidity" filter category
const _LIQUIDITY_FILTER_TYPES = new Set([
  'pool_deposit',
  'pool_external_deposit_detected',
  'pool_withdraw_intent',
  'pool_withdraw',
  'pool_out',
  'pool_seed',
  'pool_add_liquidity',
  'pool_add_liquidity_lp_minted',
]);

// Event types that belong to "crosschain" filter category
const _CROSSCHAIN_FILTER_TYPES = new Set([
  'pool_add_liquidity_intent_created',
  'pool_add_liquidity_external_tx_confirmed',
  'crosschain_deposit_detected',
  'crosschain_transfer_received',
  'crosschain_transfer_sent',
  'crosschain_withdraw',
  'crosschain_withdrawal_requested',
  'crosschain_withdrawal_fee_charged',
  'bridge_deposit_detected',
  'bridge',
]);

// Map from app network ID to chain IDs stored in wallet history events
const HISTORY_CHAIN_MAP = {
  thronos: ['thronos'],
  bnb:     ['bsc'],
  arbitrum:['arbitrum'],
  base:    ['base'],
  ethereum:['eth'],
  bitcoin: ['btc'],
};

// Explorer base URLs for history events (no RPC, display only)
const EXPLORER_BASES = {
  thronos:  { tx: 'https://api.thronoschain.org/viewer?tx={txid}', label: 'Thronos' },
  bsc:      { tx: 'https://bscscan.com/tx/{txid}',  label: 'BscScan' },
  arbitrum: { tx: 'https://arbiscan.io/tx/{txid}',  label: 'Arbiscan' },
  base:     { tx: 'https://basescan.org/tx/{txid}', label: 'BaseScan' },
  eth:      { tx: 'https://etherscan.io/tx/{txid}', label: 'Etherscan' },
  btc:      { tx: 'https://blockstream.info/tx/{txid}', label: 'Blockstream' },
};

function _parseTxDate(ts) {
  if (ts === undefined || ts === null || ts === '') return null;
  if (typeof ts === 'number') return new Date(ts > 1e12 ? ts : ts * 1000);
  const s = String(ts).trim();
  if (/^\d+$/.test(s)) {
    const n = Number(s);
    return new Date(n > 1e12 ? n : n * 1000);
  }
  const d = new Date(s.replace(' UTC', 'Z').replace(' ', 'T'));
  if (!isNaN(d.getTime())) return d;
  const d2 = new Date(s);
  return isNaN(d2.getTime()) ? null : d2;
}

const _EVENT_TYPE_LABELS = {
  thr_transfer:                             '💎 THR Transfer',
  token_transfer:                           '🪙 Token Transfer',
  token_send:                               '📤 Sent',
  token_receive:                            '📥 Received',
  evm_token_send:                           '📤 EVM Send',
  evm_token_receive:                        '📥 EVM Received',
  internal_transfer:                        '🔄 Internal Transfer',
  transfer:                                 '🔄 Transfer',
  pool_add_liquidity_intent_created:        '💧 LP Intent Created',
  pool_add_liquidity_external_tx_confirmed: '✅ External Deposit Confirmed',
  pool_add_liquidity_lp_minted:             '🌱 LP Shares Minted',
  pool_deposit:                             '💧 Pool Deposit',
  pool_external_deposit_detected:           '🌉 External Pool Deposit',
  pool_withdraw_intent:                     '⏳ Withdrawal Intent',
  pool_out:                                 '↩ Pool Withdrawal',
  pool_seed:                                '💧 Pool Seeded',
  pool_withdraw:                            '↩ Pool Withdrawal',
  pool_add_liquidity:                       '💧 Add Liquidity',
  swap:                                     '🔄 Swap',
  pledge:                                   '🔒 Pledge',
  pledge_usdt_bnb_confirmed:                '💵 USDT Pledge Confirmed',
  crosschain_deposit_detected:              '📥 Cross-chain Deposit',
  crosschain_deposit_confirmed:             '✅ Cross-chain Confirmed',
  crosschain_transfer_received:             '📥 Cross-chain Received',
  crosschain_transfer_sent:                 '📤 Cross-chain Sent',
  crosschain_withdraw:                      '🔄 Cross-chain Withdrawal',
  crosschain_withdrawal_requested:          '📤 Withdrawal Requested',
  crosschain_withdrawal_fee_charged:        '🔥 Withdrawal Fee',
  bridge_deposit_detected:                  '⚡ Bridge Deposit',
  bridge:                                   '⚡ Bridge',
  external_withdrawal_request:              '📤 External Withdrawal',
  crosschain_withdrawal_request:            '📤 External Withdrawal',
  gateway_payout:                           '💰 Gateway Payout',
  gateway_withdrawal:                       '📤 Gateway Withdrawal',
  mining_reward:                            '⛏️ Mining Reward',
  staking_reward:                           '🏦 Staking Reward',
  music_tip:                                '🎵 Music Tip',
  music_purchase:                           '🎵 Music Purchase',
  ai_credit:                                '🤖 AI Credit',
  ai_payment:                               '🤖 AI Payment',
  iot_event:                                '📡 IoT Event',
  iot_payment:                              '📡 IoT Payment',
  l2e_reward:                               '🎓 L2E Reward',
  t2e_reward:                               '📋 T2E Reward',
  nft_mint:                                 '🖼 NFT Mint',
  nft_transfer:                             '🖼 NFT Transfer',
  nft_sale:                                 '🖼 NFT Sale',
  parking_payment:                          '🅿 Parking Payment',
  parking_refund:                           '🅿 Parking Refund',
  vault_deposit:                            '🔐 Vault Deposit',
  vault_withdraw:                           '🔐 Vault Withdrawal',
  mint:                                     '🌱 Mint',
  burn:                                     '🔥 Burn',
  fee:                                      '💸 Fee',
};

function _shortAddr(a) { return a && a.length > 12 ? a.slice(0,6) + '…' + a.slice(-4) : (a || ''); }

function _renderHistoryRow(tx) {
  const kind = tx.event_type || tx.kind || tx.type || tx.category || 'transfer';
  const icon = tx.icon || '';
  const label = tx.event_name || tx.category_label || _EVENT_TYPE_LABELS[kind] || kind.replace(/_/g, ' ');
  const direction = tx._direction || tx.direction || (kind === 'swap' ? 'swap' : 'out');
  const symbol = (tx.asset_symbol || tx.asset || tx.symbol || 'THR').toUpperCase();
  const amount = tx.display_amount !== undefined ? tx.display_amount : (tx.amount_in !== undefined ? tx.amount_in : tx.amount);
  const date = _parseTxDate(tx.timestamp);
  const dateStr = date ? date.toLocaleString() : (tx.timestamp || '—');
  const status = tx.status || (tx.reject_reason ? 'failed' : 'confirmed');
  const statusColor = status === 'failed' || status === 'rejected' ? '#ff6b6b' : (status === 'pending' ? '#ffb347' : '#00ff66');
  const domainLabel = tx.domain && tx.domain !== 'unknown' && tx.domain !== 'thr' ? tx.domain : '';

  let amountHtml;
  if (kind === 'swap' && tx.amount_out !== undefined) {
    const symOut = (tx.symbol_out || '').toUpperCase();
    amountHtml = `<span style="color:#ff6b6b">-${Number(amount || 0).toLocaleString(undefined,{maximumFractionDigits:8})} ${symbol}</span>
      <span style="color:var(--muted)"> → </span>
      <span style="color:#00ff66">+${Number(tx.amount_out).toLocaleString(undefined,{maximumFractionDigits:8})} ${symOut}</span>`;
  } else if (kind === 'liquidity' && Array.isArray(tx.amounts)) {
    amountHtml = tx.amounts.map(a => `<span style="color:#fff">${Number(a.amount || a).toLocaleString(undefined,{maximumFractionDigits:8})} ${(a.symbol || '').toUpperCase()}</span>`).join(' / ');
  } else {
    const sign = direction === 'in' ? '+' : (direction === 'out' ? '-' : '');
    const color = direction === 'in' ? '#00ff66' : (direction === 'out' ? '#ff6b6b' : '#fff');
    amountHtml = `<span style="color:${color}">${sign}${Number(amount || 0).toLocaleString(undefined,{maximumFractionDigits:8})} ${symbol}</span>`;
  }

  const counterparty = tx.to || tx.from || tx.counterparty || '';
  const cpLabel = direction === 'in' ? 'From' : (direction === 'out' ? 'To' : '');
  const cpHtml = counterparty && cpLabel ? `<div style="font-size:.7rem;color:var(--muted);">${cpLabel}: <span style="font-family:'Courier New',monospace;color:#b08cf8">${_shortAddr(counterparty)}</span></div>` : '';

  const feeHtml = tx.fee_burned ? `<div style="font-size:.72rem;color:var(--muted)">Fee: ${Number(tx.fee_burned).toLocaleString(undefined,{maximumFractionDigits:8})} THR</div>` : '';
  const noteHtml = tx.note ? `<div style="font-size:.72rem;color:var(--muted);margin-top:2px">${tx.note}</div>` : '';
  const networkLabel = tx.network_label || (tx.chain ? tx.chain.toUpperCase() : '');
  const netBadge = networkLabel ? `<span style="font-size:.68rem;background:#1a1040;border:1px solid #2a2050;border-radius:4px;padding:1px 5px;color:var(--muted)">${networkLabel}</span>` : '';
  const domainBadge = domainLabel ? `<span style="font-size:.68rem;background:#0d1a10;border:1px solid #1a3020;border-radius:4px;padding:1px 5px;color:#7cc88f">${domainLabel}</span>` : '';

  const links = [];
  const chain = tx.chain || '';
  const expBase = EXPLORER_BASES[chain];

  if (tx.internal_txid || tx.tx_id || tx.txid) {
    const txid = tx.internal_txid || tx.tx_id || tx.txid;
    const thrUrl = `https://api.thronoschain.org/viewer?tx=${encodeURIComponent(txid)}`;
    links.push(`<a href="${thrUrl}" target="_blank" rel="noopener" style="font-size:.68rem;color:#b08cf8;text-decoration:none">Thronos ↗</a>`);
  }

  if (tx.external_txid && expBase) {
    const url = expBase.tx.replace('{txid}', tx.external_txid);
    links.push(`<a href="${url}" target="_blank" rel="noopener" style="font-size:.68rem;color:#b08cf8;text-decoration:none">${expBase.label} ↗</a>`);
  } else if (tx.explorer_url) {
    links.push(`<a href="${tx.explorer_url}" target="_blank" rel="noopener" style="font-size:.68rem;color:#b08cf8;text-decoration:none">Explorer ↗</a>`);
  } else if (tx.explorer_link) {
    links.push(`<a href="${tx.explorer_link}" target="_blank" rel="noopener" style="font-size:.68rem;color:#b08cf8;text-decoration:none">View ↗</a>`);
  }
  const linkHtml = links.length ? `<div style="display:flex;gap:6px">${links.join('')}</div>` : '';

  const dirIcon = direction === 'in' ? '📥' : (direction === 'out' ? '📤' : '🔄');
  const displayLabel = icon ? `${icon} ${label}` : `${dirIcon} ${label}`;

  return `<div class="card" style="padding:10px 12px;margin-bottom:8px">
    <div style="display:flex;justify-content:space-between;align-items:flex-start">
      <div style="flex:1;min-width:0">
        <div style="font-size:.85rem;font-weight:700;color:#fff">${displayLabel}</div>
        <div style="font-size:.72rem;color:var(--muted)">${dateStr}</div>
        ${cpHtml}
        <div style="display:flex;gap:4px;margin-top:3px;flex-wrap:wrap">${netBadge}${domainBadge}</div>
      </div>
      <div style="text-align:right;font-size:.85rem;font-weight:700;flex-shrink:0;margin-left:8px">${amountHtml}</div>
    </div>
    <div style="display:flex;justify-content:space-between;align-items:center;margin-top:6px">
      <div>${feeHtml}${noteHtml}</div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:flex-end">
        <span style="font-size:.7rem;color:${statusColor};text-transform:capitalize">${status}</span>
        ${linkHtml}
      </div>
    </div>
  </div>`;
}

async function showHistory(address) {
  _currentSurface = 'history';
  address = address || getActiveAddr();
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  // Restore active network from persisted selection
  const savedNet = LS.get(`thr_network_${address}`) || 'thronos';

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span style="font-weight:700;color:#fff">📋 Transaction History</span>
        <span></span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;padding:8px 0">
        <span style="font-size:.7rem;text-transform:uppercase;letter-spacing:1px;color:var(--muted)">Network</span>
        <select id="histNetSel" class="input" style="flex:1;margin:0;padding:5px 8px;font-size:.8rem;width:auto;background:#0d0a1a;border:1px solid #2a2050;color:#b08cf8">
          ${HOME_NETWORKS.map(n => `<option value="${n.id}" ${n.id === savedNet ? 'selected' : ''}>${n.icon} ${n.label}</option>`).join('')}
        </select>
      </div>
      <div id="historyFilters" style="display:flex;gap:6px;overflow-x:auto;padding:4px 0 8px;white-space:nowrap"></div>
      <div id="historyBody" style="margin-top:4px">
        <p style="color:var(--muted);text-align:center;padding:20px">Loading history…</p>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);

  let allTx = [];
  let activeFilter = 'all';
  let activeNetwork = savedNet;

  function renderFilters() {
    const el = document.getElementById('historyFilters');
    if (!el) return;
    el.innerHTML = HISTORY_FILTERS.map(f => `
      <button class="btn ${f.key === activeFilter ? 'btn--primary' : 'btn--ghost'}" data-filter="${f.key}" style="padding:5px 10px;font-size:.73rem;flex-shrink:0">${f.label}</button>
    `).join('');
    el.querySelectorAll('button[data-filter]').forEach(btn => {
      btn.addEventListener('click', () => { activeFilter = btn.dataset.filter; renderFilters(); renderList(); });
    });
  }

  function _detectDirection(tx, walletAddr) {
    if (tx.direction) return tx.direction;
    const norm = (walletAddr || '').toUpperCase();
    const from = (tx.from || tx.sender || '').toUpperCase();
    const to = (tx.to || tx.recipient || '').toUpperCase();
    if (to && to === norm) return 'in';
    if (from && from === norm) return 'out';
    const kind = (tx.event_type || tx.kind || '').toLowerCase();
    if (kind.includes('receive') || kind.includes('deposit') || kind.includes('reward') || kind.includes('payout') || kind.includes('_in')) return 'in';
    if (kind.includes('send') || kind.includes('withdraw') || kind.includes('_out') || kind.includes('burn') || kind.includes('fee')) return 'out';
    if (kind === 'swap') return 'swap';
    return '';
  }

  function renderList() {
    const el = document.getElementById('historyBody');
    if (!el) return;
    let filtered = allTx;
    if (activeFilter !== 'all') {
      const et = tx => tx.event_type || tx.kind || tx.type || tx.category || '';
      if (activeFilter === 'sent') {
        filtered = allTx.filter(tx => tx._direction === 'out');
      } else if (activeFilter === 'received') {
        filtered = allTx.filter(tx => tx._direction === 'in');
      } else if (activeFilter === 'pledge') {
        filtered = allTx.filter(tx => _PLEDGE_EVENT_TYPES.has(et(tx)));
      } else if (activeFilter === 'liquidity') {
        filtered = allTx.filter(tx =>
          _LIQUIDITY_FILTER_TYPES.has(et(tx)) ||
          (tx.domain === 'liquidity')
        );
      } else if (activeFilter === 'crosschain') {
        filtered = allTx.filter(tx =>
          _CROSSCHAIN_FILTER_TYPES.has(et(tx)) ||
          (tx.chain && tx.chain.toLowerCase() !== 'thronos')
        );
      } else if (activeFilter === 'evm_sends') {
        filtered = allTx.filter(tx => {
          const typ = et(tx).toLowerCase();
          return typ.startsWith('evm_') || typ === 'token_send' || typ === 'token_receive';
        });
      } else if (activeFilter === 'bridge') {
        filtered = allTx.filter(tx => et(tx).toLowerCase().includes('bridge'));
      } else {
        filtered = allTx.filter(tx => et(tx) === activeFilter || (tx.domain || '') === activeFilter);
      }
    }
    const netChains = HISTORY_CHAIN_MAP[activeNetwork] || [];
    if (netChains.length) {
      filtered = filtered.filter(tx => {
        const c = (tx.chain || '').toLowerCase();
        if (!c) return activeNetwork === 'thronos';
        return netChains.includes(c);
      });
    }
    if (!filtered.length) {
      const netLabel = HOME_NETWORKS.find(n => n.id === activeNetwork)?.label || activeNetwork;
      el.innerHTML = `<p style="color:var(--muted);text-align:center;padding:20px">No transactions on ${netLabel}.</p>`;
      return;
    }
    const sorted = [...filtered].sort((a, b) => {
      const da = _parseTxDate(a.timestamp), db = _parseTxDate(b.timestamp);
      return (db ? db.getTime() : 0) - (da ? da.getTime() : 0);
    });
    el.innerHTML = sorted.map(_renderHistoryRow).join('');
  }

  function _walletHistoryChain(value) {
    const chain = String(value || 'thronos').toLowerCase();
    return ({ bnb: 'bsc', binance: 'bsc', binance_smart_chain: 'bsc', bitcoin: 'btc', ethereum: 'eth', arb: 'arbitrum', thr: 'thronos' })[chain] || chain;
  }

  function _walletHistoryPriority(raw) {
    const type = String(raw.original_event_type || raw.event_type || raw.kind || raw.type || '').toLowerCase();
    const chain = _walletHistoryChain(raw.chain);
    const status = String(raw.status || '').toLowerCase();
    if (type === 'pool_add_liquidity_lp_minted') return 130;
    if (type === 'pool_add_liquidity') return 120;
    if (type === 'pool_add_liquidity_external_tx_confirmed') return chain === 'thronos' ? 100 : 120;
    if (type === 'pool_add_liquidity_intent_created') return status === 'pending' ? 5 : 15;
    if (type === 'crosschain_withdrawal_failed') return 140;
    if (type === 'crosschain_withdrawal_confirmed' || type === 'crosschain_withdraw') return 130;
    if (type === 'crosschain_withdrawal_broadcasted') return 110;
    if (type === 'crosschain_withdrawal_signed') return 95;
    if (type === 'crosschain_withdrawal_fee_charged') return 50;
    if (type === 'crosschain_withdrawal_requested') return 10;
    if (status === 'failed' || status === 'manual_review') return 125;
    if (status === 'confirmed' || status === 'sent' || status === 'credited') return 80;
    return 20;
  }

  // Collapse lifecycle/source duplicates within one chain, but keep the two
  // sides of a cross-chain action separate because they are different chain events.
  function _dedupeUnifiedWalletHistory(events) {
    const groups = new Map();
    for (const raw of events || []) {
      if (!raw || typeof raw !== 'object') continue;
      const type = String(raw.original_event_type || raw.event_type || raw.kind || raw.type || '').toLowerCase();
      const domain = String(raw.domain || '').toLowerCase();
      const chain = _walletHistoryChain(raw.chain);
      const link = raw.intent_id || raw.internal_txid || raw.pool_event_id || '';
      const isPool = type.startsWith('pool_add_liquidity') || type === 'pool_add_liquidity' || domain === 'liquidity';
      const withdrawalId = raw.withdrawal_id || '';
      const bridgeId = raw.bridge_id || raw.correlation_id || '';
      const hash = String(raw.tx_hash || (chain !== 'thronos' ? raw.external_txid : '') || '').toLowerCase();
      const asset = String(raw.asset || raw.token || raw.asset_symbol || '').toUpperCase();
      const direction = String(raw.direction || '').toLowerCase();
      let key = '';
      if (isPool && link) {
        key = chain + '|pool|' + String(raw.pool_id || '') + '|' + String(link);
      } else if (withdrawalId && type.includes('withdraw')) {
        key = chain + '|withdrawal|' + String(withdrawalId);
      } else if (bridgeId && (type.includes('bridge') || type.includes('crosschain'))) {
        key = chain + '|bridge|' + String(bridgeId);
      } else if (hash) {
        const log = raw.log_index ?? raw.logIndex ?? '';
        key = chain + '|tx|' + hash + '|' + (log !== '' ? String(log) : asset + '|' + direction);
      } else {
        const id = raw.id || raw.event_id || raw.tx_id || raw.internal_txid || '';
        key = id ? chain + '|id|' + String(id)
          : chain + '|fallback|' + type + '|' + String(raw.timestamp || '') + '|' + asset + '|' + Number(raw.amount || 0).toFixed(8) + '|' + String(raw.external_from || raw.from || '') + '|' + String(raw.external_to || raw.to || '');
      }

      const existing = groups.get(key);
      if (!existing) {
        groups.set(key, raw);
        continue;
      }
      const currentWins = _walletHistoryPriority(raw) > _walletHistoryPriority(existing);
      const winner = currentWins ? raw : existing;
      const loser = currentWins ? existing : raw;
      groups.set(key, {
        ...loser,
        ...winner,
        meta: { ...(loser.meta || {}), ...(winner.meta || {}) },
        metadata: { ...(loser.metadata || {}), ...(winner.metadata || {}) },
      });
    }

    return Array.from(groups.values()).map((raw) => {
      const eventType = raw.original_event_type || raw.event_type || raw.kind || raw.type || 'transfer';
      return {
        ...raw,
        event_type: eventType,
        kind: eventType,
        asset_symbol: raw.asset || raw.asset_symbol || raw.token || 'THR',
        tx_hash: raw.tx_hash || (raw.chain && _walletHistoryChain(raw.chain) !== 'thronos' ? raw.external_txid : '') || '',
        hash: raw.tx_hash || raw.id || '',
        from: raw.external_from || raw.from || raw.sender || '',
        to: raw.external_to || raw.to || raw.recipient || '',
        chain: _walletHistoryChain(raw.chain),
      };
    });
  }

  async function loadHistory() {
    const el = document.getElementById('historyBody');
    if (el) el.innerHTML = '<p style="color:var(--muted);text-align:center;padding:20px">Loading history…</p>';
    try {
      let historyPayload = null;
      try {
        const response = await fetch(`${API_BASE}/api/wallet/history/normalized?address=${encodeURIComponent(address)}&limit=500&category=all&domain=all&chain=all`);
        if (response.ok) {
          const payload = await response.json();
          if (payload?.ok) historyPayload = payload;
        }
      } catch {}

      let sourceEvents = [];
      if (historyPayload) {
        // This endpoint is the canonical aggregate across wallet, pool, pledge,
        // bridge, and chain-ledger sources. Do not append the legacy feeds on
        // success: doing so recreates duplicates for the same economic action.
        sourceEvents = historyPayload.history || historyPayload.events || [];
      } else {
        // Compatibility fallback only when the normalized endpoint is unavailable.
        const [legacyTx, v1Res] = await Promise.allSettled([
          fetchHistory(address),
          fetch(`${API_BASE}/api/wallet/history/${encodeURIComponent(address)}?limit=200`).then(r => r.json()).catch(() => null),
        ]);
        const legacy = legacyTx.status === 'fulfilled' ? (legacyTx.value || []) : [];
        const v1 = (v1Res.status === 'fulfilled' && v1Res.value?.ok) ? (v1Res.value.history || []) : [];
        sourceEvents = [
          ...v1.map(e => ({ ...e, kind: e.event_type || e.kind || 'transfer', asset_symbol: e.asset || e.asset_symbol })),
          ...legacy,
        ];
      }

      // Fetch BTC on-chain transactions from Blockstream (non-blocking)
      const btcAddr = localStorage.getItem(`thr_btc_address_${address}`) || '';
      if (btcAddr) {
        try {
          const btcTxs = await _fetchBtcTxHistory(btcAddr);
          if (btcTxs.length) sourceEvents = [...sourceEvents, ...btcTxs];
        } catch {}
      }

      allTx = _dedupeUnifiedWalletHistory(sourceEvents)
        .map(tx => ({ ...tx, _direction: _detectDirection(tx, address) }));
      renderList();
    } catch (e) {
      const el2 = document.getElementById('historyBody');
      if (el2) el2.innerHTML = `<p style="color:#ff6b6b;text-align:center;padding:20px">Error: ${e.message}</p>`;
    }
  }

  document.getElementById('histNetSel')?.addEventListener('change', (e) => {
    activeNetwork = e.target.value;
    LS.set(`thr_network_${address}`, activeNetwork);
    renderList();
  });

  renderFilters();
  await loadHistory();
}

async function showPools() {
  const address = getActiveAddr();
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span style="font-weight:700;color:#fff">💧 Liquidity Pools</span>
        <span></span>
      </div>
      <div id="poolsBody" style="margin-top:10px">
        <p style="color:var(--muted);text-align:center;padding:20px">Loading pools…</p>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);

  try {
    const [pr, posr, pythiaRes, pythiaPosRes] = await Promise.all([
      fetch(`${API_BASE}/api/v1/pools`).then(r => r.json()).catch(() => ({})),
      fetch(`${API_BASE}/api/v1/pools/positions/${encodeURIComponent(address)}`).then(r => r.json()).catch(() => ({})),
      fetch(`${API_BASE}/api/pools/status`).then(r => r.json()).catch(() => ({})),
      fetch(`${API_BASE}/api/pools/positions?address=${encodeURIComponent(address)}`).then(r => r.json()).catch(() => ({})),
    ]);

    const pools = pr.pools || [];
    const positions = posr.positions || [];
    const posMap = {};
    positions.forEach(p => { posMap[p.pool_id] = p; });

    const pythiaPools    = pythiaRes.pools || [];
    const pythiaPositions = (pythiaPosRes.pool_positions || []).filter(p => (p.lp_shares || p.deposited_external || 0) > 0);

    const el = document.getElementById('poolsBody');
    if (!el) return;

    // ── Pythia AMM Pools section ────────────────────────────────────────────
    let pythiaHtml = '';
    if (pythiaPools.length) {
      // Determine effective safety mode from server response — reflects real env config
      const modeAll = (pythiaPools.find(p => p.safety_mode)?.safety_mode) || 'accounting_only';
      const modeBanner = {
        live:              { color: '#00ff88', bg: 'rgba(0,255,136,0.08)', border: '#00ff8844', icon: '🟢', text: 'Live pools — on-chain deposits are watched and credited to LP shares.' },
        test_mode:         { color: '#ffa500', bg: 'rgba(255,165,0,0.08)', border: '#ffa50044', icon: '⚠️', text: 'Test mode — admin mock credit enabled (POOL_TEST_MODE=1). Not for production.' },
        accounting_only:   { color: '#ffa500', bg: 'rgba(255,165,0,0.08)', border: '#ffa50044', icon: '⚠️', text: 'Accounting pools — no on-chain fund movement. Safety mode: accounting_only.' },
      }[modeAll] || { color: '#888', bg: 'rgba(255,255,255,0.05)', border: '#33333344', icon: 'ℹ️', text: `Safety mode: ${modeAll}` };

      pythiaHtml = `
        <div style="font-size:.75rem;text-transform:uppercase;letter-spacing:1px;color:#00c8ff;margin:10px 0 6px">⚙️ Pythia AMM Pools</div>
        <div style="background:${modeBanner.bg};border:1px solid ${modeBanner.border};border-radius:6px;padding:8px 10px;font-size:.72rem;color:${modeBanner.color};margin-bottom:8px">
          ${modeBanner.icon} ${modeBanner.text}
        </div>
        ${pythiaPools.map(p => {
          const extRes = Number(p.external_reserve || 0).toFixed(4);
          const thrRes = Number(p.thr_reserve || 0).toFixed(4);
          const tvl    = `$${Number(p.tvl_usd || 0).toFixed(2)}`;
          const myPos  = pythiaPositions.find(pp => pp.pool_id === p.pool_id);
          const mode   = p.safety_mode || 'accounting_only';
          const modeColor = mode === 'live' ? '#00ff88' : '#ffa500';
          const modeLabel = mode === 'live' ? 'LIVE' : mode;
          // Real-pool stats (APY, last swap, 24h vol, fee) — parity with JAM/THR display
          const apyPct    = Number(p.apy_pct || 0).toFixed(1);
          const baseApy   = Number(p.base_apy || 0).toFixed(1);
          const apyColor  = Number(p.apy_pct || 0) > 0 ? '#00ff66' : '#666';
          const baseApyColor = Number(p.base_apy || 0) > 0 ? '#b08cf8' : '#666';
          const lastPrice = Number(p.last_swap_price || 0);
          const lastPriceStr = lastPrice > 0 ? `1 THR ≈ ${lastPrice.toFixed(4)} ${p.external_asset}` : '—';
          const vol24    = Number(p.volume_24h_usd || 0);
          const vol24Str = vol24 > 0 ? `$${vol24.toFixed(2)}` : '—';
          const feePct   = ((Number(p.fee_bps || 30)) / 100).toFixed(1);
          return `<div class="card" style="padding:12px;margin-bottom:8px;border:1px solid #00c8ff33">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
              <div style="font-size:.95rem;font-weight:700;color:#00c8ff">${p.pair}</div>
              <div style="display:flex;align-items:center;gap:8px">
                <div style="font-size:.85rem;color:${apyColor};font-weight:700" title="Dynamic APY from trading fees">APY ${apyPct}%</div>
                ${Number(p.base_apy || 0) > 0 ? `<div style="font-size:.7rem;color:${baseApyColor};font-weight:600" title="Standard base APY">+${baseApy}%</div>` : ''}
                <div style="font-size:.65rem;color:${modeColor};font-weight:600">${modeLabel}</div>
              </div>
            </div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:5px;font-size:.75rem;color:var(--muted);margin-bottom:6px">
              <div>Reserves ${p.external_asset}: <span style="color:#fff">${extRes}</span></div>
              <div>Reserves THR: <span style="color:#fff">${thrRes}</span></div>
              <div>TVL: <span style="color:#fff">${tvl}</span></div>
              <div>Fee: <span style="color:#fff">${feePct}%</span></div>
              <div>24h Volume: <span style="color:#fff">${vol24Str}</span></div>
              <div>Last swap: <span style="color:#fff">${lastPriceStr}</span></div>
              <div>Chain: <span style="color:#fff">${p.chain}</span></div>
              <div>Worker: <span style="color:#fff">${p.worker || 'pythia_amm_worker'}</span></div>
            </div>
            ${myPos ? `<div style="background:#001a2a;border-radius:6px;padding:6px 8px;font-size:.75rem;color:#00c8ff;margin-bottom:8px">
              My position: ${Number(myPos.deposited_internal || 0).toFixed(4)} THR · ${Number(myPos.deposited_external || 0).toFixed(4)} ${p.external_asset}
            </div>` : ''}
            <div style="display:flex;gap:6px">
              <button class="btn btn--ghost" style="flex:1;padding:7px;font-size:.75rem" onclick="showPythiaDeposit('${p.pool_id}','${p.pair}','${p.external_asset}')">💧 Add</button>
              <button class="btn btn--ghost" style="flex:1;padding:7px;font-size:.75rem" onclick="showPythiaQuote('${p.chain}','${p.external_asset}')">🔁 Swap</button>
              <button class="btn btn--ghost" style="flex:1;padding:7px;font-size:.75rem" onclick="showPythiaWithdrawIntent('${p.pool_id}','${p.pair}','${p.external_asset}')">📋 Intent</button>
            </div>
          </div>`;
        }).join('')}
      `;
    }

    if (!pools.length && !pythiaPools.length) {
      el.innerHTML = '<p style="color:var(--muted);text-align:center;padding:20px">No pools available yet.</p>';
      return;
    }

    // User positions summary
    let posHtml = '';
    if (positions.length) {
      posHtml = `<div class="card" style="padding:12px;margin-bottom:10px">
        <div style="font-size:.9rem;font-weight:700;color:#b08cf8;margin-bottom:8px">My Positions</div>
        ${positions.map(p => `
          <div style="display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid #1a1040;font-size:.82rem">
            <span style="color:#fff">${p.token_a || '?'}/${p.token_b || '?'}</span>
            <span style="color:var(--accent)">${Number(p.share_percent || 0).toFixed(2)}% share</span>
          </div>
        `).join('')}
      </div>`;
    }

    el.innerHTML = pythiaHtml + posHtml + (pools.length ? '' : '') + pools.map(pool => {
      const a = pool.token_a || '?';
      const b = pool.token_b || '?';
      const ra = Number(pool.reserves_a || 0);
      const rb = Number(pool.reserves_b || 0);
      const apy = (pool.apy_estimate !== undefined && pool.apy_estimate !== null) ? `${Number(pool.apy_estimate).toFixed(1)}%` : 'N/A';
      const vol = pool.volume_24h ? `${Number(pool.volume_24h).toLocaleString(undefined, {maximumFractionDigits:2})} ${a}` : '—';
      const myPos = posMap[pool.id];

      return `<div class="card" style="padding:12px;margin-bottom:8px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
          <div style="font-size:1rem;font-weight:700;color:#fff">${a} / ${b}</div>
          <div style="font-size:.78rem;color:#00ff66;font-weight:700">APY ${apy}</div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:.78rem;color:var(--muted);margin-bottom:8px">
          <div>Reserves ${a}: <span style="color:#fff">${ra.toLocaleString(undefined,{maximumFractionDigits:4})}</span></div>
          <div>Reserves ${b}: <span style="color:#fff">${rb.toLocaleString(undefined,{maximumFractionDigits:4})}</span></div>
          <div>24h Volume: <span style="color:#fff">${vol}</span></div>
          <div>Fee: <span style="color:#fff">${pool.fee_bps ? pool.fee_bps/100 + '%' : '0.3%'}</span></div>
        </div>
        ${myPos ? `<div style="background:#1a1040;border-radius:6px;padding:6px 8px;font-size:.78rem;color:#b08cf8;margin-bottom:8px">My share: ${Number(myPos.share_percent || 0).toFixed(2)}%</div>` : ''}
        <div style="display:flex;gap:8px">
          <button class="btn btn--primary" style="flex:1;padding:8px;font-size:.8rem" onclick="showSwap('${a}')">🔄 Swap</button>
          <button class="btn btn--ghost" style="flex:1;padding:8px;font-size:.8rem" onclick="showAddLiquidity('${pool.id}','${a}','${b}')">+ Add Liquidity</button>
        </div>
      </div>`;
    }).join('');
  } catch (e) {
    const el = document.getElementById('poolsBody');
    if (el) el.innerHTML = `<p style="color:#ff6b6b;text-align:center;padding:20px">Error: ${e.message}</p>`;
  }
}

// ─── Pythia AMM PWA helpers ────────────────────────────────────────────────

async function showPythiaDeposit(poolId, pair, extAsset) {
  const address = getActiveAddr();
  if (!address) { showUnlock(); return; }
  const side  = prompt(`Side: internal (THR) or external (${extAsset})?`, 'internal');
  if (!side || !['internal','external'].includes(side.trim().toLowerCase())) return;
  const asset  = side.trim().toLowerCase() === 'internal' ? 'THR' : extAsset;
  const amount = parseFloat(prompt(`Amount of ${asset} to deposit (accounting only):`));
  if (!amount || amount <= 0) return;
  try {
    const r = await fetch(`${API_BASE}/api/pools/deposit`, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ address, pool_id: poolId, side: side.trim().toLowerCase(), asset, amount }),
    });
    const d = await r.json();
    alert(d.ok
      ? `✅ Deposit recorded\npool_event_id: ${d.pool_event_id}\nasset_origin: ${d.asset_origin_chain}\nsettlement: ${d.settlement_chain}\n\n⚠️ Accounting only.`
      : `❌ ${d.error || 'Failed'}`);
    if (d.ok) showPools();
  } catch (e) { alert(`❌ ${e.message}`); }
}

async function showPythiaWithdrawIntent(poolId, pair, extAsset) {
  const address = getActiveAddr();
  if (!address) { showUnlock(); return; }
  const side  = prompt(`Side: internal (THR) or external (${extAsset})?`, 'internal');
  if (!side || !['internal','external'].includes(side.trim().toLowerCase())) return;
  const asset  = side.trim().toLowerCase() === 'internal' ? 'THR' : extAsset;
  const amount = parseFloat(prompt(`Amount of ${asset} to withdraw intent (queued, no payout yet):`));
  if (!amount || amount <= 0) return;
  try {
    const r = await fetch(`${API_BASE}/api/pools/withdraw-intent`, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({ address, pool_id: poolId, side: side.trim().toLowerCase(), asset, amount }),
    });
    const d = await r.json();
    alert(d.ok
      ? `✅ Intent queued\npool_event_id: ${d.pool_event_id}\nstatus: ${d.status}\n\n⚠️ No payout yet.`
      : `❌ ${d.error || 'Failed'}`);
    if (d.ok) showPools();
  } catch (e) { alert(`❌ ${e.message}`); }
}

async function showPythiaQuote(chain, token) {
  const amount = parseFloat(prompt(`Amount of ${token} to withdraw (quote only, no payout):`));
  if (!amount || amount <= 0) return;
  try {
    const p = new URLSearchParams({ address: getActiveAddr() || '', amount: String(amount), token, dest_chain: chain });
    const r = await fetch(`${API_BASE}/api/v1/withdrawal/quote?${p}`);
    const d = await r.json();
    const liq = d.pool_liquidity || {};
    const src = liq.liquidity_source || 'none';
    const srcLabel = src === 'pool_liquidity_ledger' ? 'Pythia AMM ledger' : src;
    alert(
      `Withdrawal Quote\n` +
      `Status: ${d.withdrawal_available ? '✅ Available' : '❌ Not available'}\n` +
      `${!d.withdrawal_available ? 'Reasons: ' + (d.disabled_reasons||[]).join(', ') + '\n' : ''}` +
      `Liquidity source: ${srcLabel}\n` +
      `Ledger reserve: ${liq.ledger_usdt_reserve ?? '—'} ${token}\n` +
      `Effective reserve: ${liq.effective_usdt_reserve ?? '—'}\n` +
      `Max drawable: ${liq.effective_max_drawable ?? '—'}\n` +
      `Amount net: ${(d.quote||{}).amount_net ?? '—'}`
    );
  } catch (e) { alert(`❌ ${e.message}`); }
}

// ─── Withdraw USDT/USDC from Thronos pool ──────────────────────────────────

async function showWithdraw(address) {
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  let poolInfo   = null;
  let chainsInfo = null;    // { chains: [{id, label, tokens}], max_withdraw_usdt }
  let submitting = false;

  // ── helpers ──────────────────────────────────────────────────────────────

  // Build chain <option> html filtered to those that support the selected token
  const chainOpts = (selectedToken, selectedChain) => {
    if (!chainsInfo?.chains?.length) return '<option value="">No chains available</option>';
    return chainsInfo.chains
      .filter(c => c.tokens.includes(selectedToken))
      .map(c => `<option value="${c.id}" ${c.id === selectedChain ? 'selected' : ''}>${c.label}</option>`)
      .join('');
  };

  // Build token <option> html for chains that have any supported token
  const tokenOpts = (selectedToken) => {
    if (!chainsInfo?.chains?.length) return '';
    const tokens = [...new Set(chainsInfo.chains.flatMap(c => c.tokens))].sort();
    return tokens.map(t => `<option value="${t}" ${t === selectedToken ? 'selected' : ''}>${t}</option>`).join('');
  };

  const renderPage = (err, state = {}) => {
    const usdt_reserve  = poolInfo ? Number(poolInfo.usdt_reserve  || 0).toFixed(2) : '…';
    const thr_price     = poolInfo ? `$${Number(poolInfo.thr_price_usd || 0).toFixed(4)}` : '…';
    const pledge_count  = poolInfo ? poolInfo.pledge_count   : '…';
    const next_at       = poolInfo ? poolInfo.next_level_at  : '…';
    const max_wd        = poolInfo ? Number(poolInfo.max_withdraw_usdt || 0).toFixed(2) : '150.00';
    const curToken      = state.token  || 'USDT';
    const curChain      = state.chain  || (chainsInfo?.chains?.[0]?.id ?? 'bsc');
    const hasChainsConfigured = chainsInfo?.chains?.length > 0;

    render(`
      <div class="screen">
        <div class="header">
          <button class="btn--icon" id="wdBackBtn">←</button>
          <span style="font-weight:700;color:#fff">💰 Withdraw</span>
          <span></span>
        </div>

        <!-- Pool info -->
        <div class="card" style="padding:10px 12px;margin-bottom:8px;background:#0d0a1a;border:1px solid #2a2050">
          <div style="font-size:.65rem;text-transform:uppercase;letter-spacing:1px;color:#b08cf8;margin-bottom:4px">THR/USDT Pool</div>
          <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:4px;font-size:.75rem">
            <div><span style="color:var(--muted)">Reserve </span><span style="color:#fff">${usdt_reserve} USDT</span></div>
            <div style="text-align:center"><span style="color:var(--muted)">THR </span><span style="color:#00ff66;font-weight:700">${thr_price}</span></div>
            <div style="text-align:right"><span style="color:var(--muted)">Max </span><span style="color:#b08cf8;font-weight:700">$${max_wd}</span></div>
          </div>
        </div>

        ${!hasChainsConfigured ? `
          <div class="card" style="padding:16px;text-align:center">
            <div style="font-size:1.4rem;margin-bottom:8px">🔧</div>
            <div style="color:#ff6b6b;font-size:.85rem;font-weight:600;margin-bottom:4px">No Withdrawal Chains Configured</div>
            <div style="color:var(--muted);font-size:.78rem">The operator hasn't enabled any outbound chains yet.<br>Contact support for assistance.</div>
          </div>
        ` : `
          <div class="card" style="padding:12px">
            <div style="font-size:.65rem;text-transform:uppercase;letter-spacing:1px;color:#b08cf8;margin-bottom:10px">Withdraw to External Wallet</div>

            <!-- V1: wallet session must be unlocked (PIN / biometric / passkey) -->
            ${window.walletSession && !window.walletSession.isLocked?.() ? `
              <div style="background:#0a1a0a;border:1px solid #00ff6640;border-radius:8px;padding:7px 10px;margin-bottom:10px;font-size:.75rem;color:#00ff66">
                ✓ Wallet unlocked — withdrawal will be signed
              </div>
            ` : `
              <div style="background:#1a0d30;border:1px solid #b08cf840;border-radius:8px;padding:7px 10px;margin-bottom:10px;font-size:.75rem;color:#ffb81c">
                🔐 Unlock wallet with PIN or biometric to withdraw
              </div>
            `}

            <!-- Token selector (only tokens available on configured chains) -->
            <label style="font-size:.75rem;color:var(--muted)">Token</label>
            <select id="wdToken" class="input" style="margin-bottom:8px">${tokenOpts(curToken)}</select>

            <!-- Chain selector (filtered by selected token) -->
            <label style="font-size:.75rem;color:var(--muted)">Destination Chain</label>
            <select id="wdChain" class="input" style="margin-bottom:8px">${chainOpts(curToken, curChain)}</select>

            <!-- External EVM wallet address -->
            <label style="font-size:.75rem;color:var(--muted)">External Wallet (EVM)</label>
            <input id="wdDest" class="input" placeholder="0x…" autocomplete="off"
              style="margin-bottom:8px;font-family:monospace;font-size:.75rem">

            <!-- Amount -->
            <label style="font-size:.75rem;color:var(--muted)">Amount (max $${max_wd})</label>
            <div style="display:flex;gap:6px;margin-bottom:8px">
              <input id="wdAmount" class="input" type="number" min="1" max="${max_wd}" step="0.01"
                placeholder="e.g. 50" style="flex:1;margin-bottom:0">
              <button class="btn btn--ghost" style="padding:6px 10px;font-size:.75rem;white-space:nowrap" id="wdMaxBtn">MAX</button>
            </div>

            <!-- Live fee preview -->
            <div id="wdFeeRow" style="font-size:.75rem;color:var(--muted);margin-bottom:10px;min-height:18px"></div>

            ${err ? `<div style="color:#ff6b6b;font-size:.8rem;margin-bottom:8px;padding:6px 8px;background:#ff6b6b10;border-radius:6px">${escHtml(err)}</div>` : ''}

            <button class="btn btn--primary" id="wdSubmitBtn" style="width:100%;padding:11px;font-size:.9rem;font-weight:700">
              Withdraw
            </button>
            <div style="font-size:.67rem;color:var(--muted);margin-top:6px;text-align:center">
              Flat 0.20 USDT/USDC fee · ~5 min
            </div>
          </div>
        `}
      </div>
    `);

    document.getElementById('wdBackBtn').addEventListener('click', showWallet);
    if (!hasChainsConfigured) return;

    // Token change → rebuild chain options (token/chain compatibility)
    const rebuildChainOpts = () => {
      const tok = document.getElementById('wdToken')?.value || 'USDT';
      const chainSel = document.getElementById('wdChain');
      if (chainSel) chainSel.innerHTML = chainOpts(tok, chainSel.value);
    };
    document.getElementById('wdToken')?.addEventListener('change', () => { rebuildChainOpts(); updateFeeRow(); });

    const updateFeeRow = () => {
      const amount  = parseFloat(document.getElementById('wdAmount')?.value || 0);
      const token   = document.getElementById('wdToken')?.value || 'USDT';
      const feeRow  = document.getElementById('wdFeeRow');
      if (!feeRow) return;
      if (!amount || amount <= 0) { feeRow.textContent = ''; return; }
      const flatFee = 0.20;
      if (amount <= flatFee) {
        feeRow.innerHTML = `<span style="color:#ff6b6b">Amount must exceed ${flatFee} ${token} fee</span>`;
        return;
      }
      const net = (amount - flatFee).toFixed(4);
      feeRow.innerHTML = `You receive <b style="color:#00ff66">${net} ${token}</b> · Fee: 0.20 ${token}`;
    };
    document.getElementById('wdAmount')?.addEventListener('input', updateFeeRow);

    document.getElementById('wdMaxBtn')?.addEventListener('click', () => {
      const inp = document.getElementById('wdAmount');
      if (inp) { inp.value = parseFloat(max_wd).toFixed(2); updateFeeRow(); }
    });

    document.getElementById('wdSubmitBtn')?.addEventListener('click', async () => {
      if (submitting) return;

      const amount    = parseFloat(document.getElementById('wdAmount')?.value || 0);
      const token     = document.getElementById('wdToken')?.value || 'USDT';
      const destChain = document.getElementById('wdChain')?.value || curChain;
      const destAddr  = (document.getElementById('wdDest')?.value || '').trim().toLowerCase();
      const maxWd     = parseFloat(max_wd);

      if (!amount || amount <= 0) return renderPage('Enter a valid amount.', { token, chain: destChain });
      if (amount <= 0.20) return renderPage('Amount must exceed 0.20 fee.', { token, chain: destChain });
      if (amount > maxWd) return renderPage(`Max withdrawal is $${max_wd}.`, { token, chain: destChain });
      if (!/^0x[0-9a-f]{40}$/i.test(destAddr)) return renderPage('Enter a valid EVM wallet address (0x…).', { token, chain: destChain });

      const ws = window.walletSession;
      if (!ws || !ws.buildWalletActionIntent || !ws.signWalletActionIntent) {
        return renderPage('Unlock wallet with PIN or biometric to withdraw.', { token, chain: destChain });
      }
      if (ws.isLocked && ws.isLocked()) {
        return renderPage('Wallet is locked. Unlock with PIN or biometric first.', { token, chain: destChain });
      }

      const wdApproved = await requireTxApproval({
        action: 'Withdraw',
        address,
        lines: [
          { label: 'Amount', value: `${amount} ${token}` },
          { label: 'Chain', value: destChain },
          { label: 'To', value: destAddr },
        ],
      });
      if (!wdApproved) return;

      submitting = true;
      document.getElementById('wdSubmitBtn').textContent = 'Signing…';
      document.getElementById('wdSubmitBtn').disabled = true;

      try {
        const payload = { amount: String(amount), token, dest_chain: destChain, dest_address: destAddr };
        const intent = await ws.buildWalletActionIntent(
          'crosschain_withdraw',
          { from_thr: address, wallet_id: address, chain: destChain, asset: token, amount: String(amount), recipient: destAddr },
          payload
        );
        const { signature, public_key } = await ws.signWalletActionIntent(intent);

        document.getElementById('wdSubmitBtn').textContent = 'Processing…';

        const resp = await fetch(`${API_WRITE}/api/wallet/v1/withdraw`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ intent, signature, public_key, payload }),
        }).then(r => r.json());

        if (resp.ok) {
          render(`
            <div class="screen">
              <div class="header">
                <button class="btn--icon" id="wdDoneBack">←</button>
                <span style="font-weight:700;color:#fff">Withdrawal Submitted</span>
                <span></span>
              </div>
              <div class="card" style="padding:20px;text-align:center;margin-top:16px">
                <div style="font-size:2rem;margin-bottom:10px">✅</div>
                <div style="font-size:1rem;font-weight:700;color:#00ff66;margin-bottom:6px">Pending</div>
                <div style="font-size:.78rem;color:var(--muted);margin-bottom:14px">
                  ID: <span style="color:#b08cf8;font-family:monospace">${resp.withdraw_id}</span>
                </div>
                <div style="display:grid;gap:5px;font-size:.8rem;text-align:left;background:#0d0a1a;border-radius:8px;padding:12px;margin-bottom:14px">
                  ${[
                    ['Token',           resp.token],
                    ['Requested',       `${resp.amount} ${resp.token}`],
                    ['You receive',     `${resp.amount_net} ${resp.token}`],
                    ['Fee',             `${resp.flat_fee} ${resp.token}`],
                    ['Chain',           resp.dest_chain_label || resp.dest_chain],
                    ['External wallet', `${destAddr.slice(0,10)}…${destAddr.slice(-6)}`],
                  ].map(([k,v]) => `
                    <div style="display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid #ffffff08">
                      <span style="color:var(--muted)">${k}</span>
                      <span style="color:${k==='You receive'?'#00ff66':k==='Fee'?'#b08cf8':'#fff'};font-weight:${k==='You receive'?700:400}">${escHtml(String(v))}</span>
                    </div>`).join('')}
                </div>
                <div style="color:var(--muted);font-size:.75rem">~${resp.estimated_minutes || 5} min delivery</div>
              </div>
            </div>
          `);
          document.getElementById('wdDoneBack').addEventListener('click', showWallet);
        } else {
          submitting = false;
          const errMsg = {
            signed_wallet_action_required: 'Wallet signing required. Unlock with PIN or biometric.',
            payload_hash_mismatch:         'Signing error — please try again.',
            chain_not_configured:          `Chain not available. Available: ${(resp.available || []).join(', ') || '—'}`,
            token_not_supported_on_chain:  `${resp.token || 'Token'} is not supported on that chain.`,
            insufficient_pool_liquidity:   `Pool liquidity too low. Available: $${resp.available_usdt?.toFixed(2)}`,
            amount_too_small:              `Amount must exceed the 0.20 ${token} fee.`,
            exceeds_max_withdrawal:        `Max withdrawal is $${resp.max_withdrawal}.`,
          }[resp.error] || resp.error || 'Withdrawal failed. Please try again.';
          renderPage(errMsg, { token, chain: destChain });
        }
      } catch (e) {
        submitting = false;
        renderPage(e.message || 'Network error. Please try again.', { token: curToken, chain: curChain });
      }
    });
  };

  // ── Load data ─────────────────────────────────────────────────────────────
  render(`<div class="screen"><div style="text-align:center;padding:60px;color:var(--muted)">Loading…</div></div>`);
  try {
    const [pi, ci] = await Promise.all([
      fetch(`${API_BASE}/api/v1/pool/thr-usdt`).then(r => r.json()).catch(() => null),
      fetch(`${API_BASE}/api/v1/withdraw/chains`).then(r => r.json()).catch(() => null),
    ]);
    poolInfo   = pi?.ok ? pi : null;
    chainsInfo = ci?.ok ? ci : null;
  } catch {}
  renderPage(null);
}

async function showAddLiquidity(poolId, tokenA, tokenB, poolMeta) {
  const address = getActiveAddr();

  // Cross-chain: THR + USDT/USDC handled by pending-intent endpoint
  const isCrossChain = tokenA === 'THR' && (tokenB === 'USDT' || tokenB === 'USDC');

  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000000aa;z-index:999;display:flex;align-items:flex-end;justify-content:center;overflow-y:auto;';

  // Load pool info (reserves + ratio) + external chains in parallel
  let poolInfo = null;
  let externalChains = [];
  try {
    const [poolRes, availRes] = await Promise.allSettled([
      fetch(`${API_BASE}/api/v1/pools`).then(r => r.json()).catch(() => null),
      isCrossChain ? fetch(`${API_BASE}/api/v1/pools/available`).then(r => r.json()).catch(() => null) : Promise.resolve(null),
    ]);
    if (poolRes.status === 'fulfilled') {
      poolInfo = (poolRes.value?.pools || []).find(p => p.id === poolId) || poolMeta || null;
    }
    if (availRes.status === 'fulfilled' && availRes.value?.ok) {
      externalChains = (availRes.value.pools || []).find(p => p.pool_id === poolId)?.external_chains || [];
    }
  } catch {}

  const resA = Number(poolInfo?.reserves_a || 0);
  const resB = Number(poolInfo?.reserves_b || 0);
  const poolRatio = resA > 0 && resB > 0 ? resB / resA : null;

  function fmtNum(v) {
    if (!v) return '—';
    const n = Number(v);
    if (n >= 1000) return n.toLocaleString(undefined, { maximumFractionDigits: 4 });
    if (n >= 1) return n.toFixed(6);
    return n.toFixed(8);
  }

  const reservesHtml = resA > 0 ? `
    <div style="background:#0d0a1a;border-radius:8px;padding:10px 12px;margin-bottom:12px;font-size:.78rem">
      <div style="display:flex;justify-content:space-between;margin-bottom:4px">
        <span style="color:var(--muted)">Pool Reserves</span>
        <span style="color:var(--muted)">Ratio</span>
      </div>
      <div style="display:flex;justify-content:space-between">
        <span style="color:#fff">${fmtNum(resA)} ${tokenA} / ${fmtNum(resB)} ${tokenB}</span>
        <span style="color:#b08cf8">1 ${tokenA} = ${poolRatio ? fmtNum(poolRatio) : '—'} ${tokenB}</span>
      </div>
    </div>` : '';

  function chainOptions() {
    if (!externalChains.length) return `<option value="">— no chains available —</option>`;
    return externalChains.map(c =>
      `<option value="${c.chain}" data-contract="${c.token_contract}" data-decimals="${c.decimals}" data-label="${c.label}">${c.label} (${c.token_standard})</option>`
    ).join('');
  }

  overlay.innerHTML = `
    <div style="background:#13112a;border-radius:16px 16px 0 0;width:100%;max-width:480px;padding:20px 20px 32px;margin-top:auto">
      <div style="font-size:1rem;font-weight:700;color:#fff;margin-bottom:12px">💧 Add Liquidity: ${tokenA}/${tokenB}</div>

      ${reservesHtml}

      ${isCrossChain ? `
      <label style="font-size:.82rem;color:var(--muted)">External Chain for ${tokenB}</label>
      <select id="liqChain" class="input" style="margin-bottom:10px">
        ${chainOptions()}
      </select>
      <label style="font-size:.82rem;color:var(--muted)">Your EVM Address (holding ${tokenB})</label>
      <input type="text" id="liqEvm" class="input" placeholder="0x..." style="margin-bottom:10px;font-family:monospace;font-size:.8rem">
      ` : ''}

      <label style="font-size:.82rem;color:var(--muted)">${tokenA} Amount</label>
      <input type="number" id="liqA" class="input" placeholder="0.00" min="0" step="0.000001" inputmode="decimal" style="margin-bottom:6px">

      <label style="font-size:.82rem;color:var(--muted)">${tokenB} Amount</label>
      <input type="number" id="liqB" class="input" placeholder="0.00" min="0" step="0.000001" inputmode="decimal" style="margin-bottom:6px">

      <div id="liqQuote" style="font-size:.78rem;color:#b08cf8;margin-bottom:10px;min-height:18px;padding:0 2px"></div>
      ${isCrossChain ? `<div style="font-size:.75rem;color:#ffb81c;margin-bottom:10px;padding:8px;background:#ffb81c10;border-radius:6px;border:1px solid #ffb81c30">⚠️ Gas required on external chain to send ${tokenB} to vault.</div>` : ''}


      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <button id="liqCancel" class="btn btn--ghost" style="padding:12px">Cancel</button>
        <button id="liqAdd" class="btn btn--primary" style="padding:12px">${isCrossChain ? 'Create Intent' : 'Add Liquidity'}</button>
      </div>
      <div id="liqErr" style="margin-top:10px;color:#ff6b6b;font-size:.82rem;display:none"></div>
      <div id="liqOk" style="margin-top:10px;color:#00ff66;font-size:.82rem;display:none"></div>
    </div>`;
  document.body.appendChild(overlay);

  // Auto-calculate paired amount from pool ratio when either field changes
  let quoteTimer = null;

  function applyLocalRatio(changedSide) {
    if (!poolRatio) return;
    const aEl = overlay.querySelector('#liqA');
    const bEl = overlay.querySelector('#liqB');
    if (!aEl || !bEl) return;
    if (changedSide === 'a') {
      const v = parseFloat(aEl.value);
      if (v > 0) bEl.value = (v * poolRatio).toFixed(6);
    } else {
      const v = parseFloat(bEl.value);
      if (v > 0) aEl.value = (v / poolRatio).toFixed(6);
    }
  }

  async function updateQuote(changedSide) {
    applyLocalRatio(changedSide);
    const amtA = parseFloat(overlay.querySelector('#liqA')?.value || '');
    const quoteEl = overlay.querySelector('#liqQuote');
    if (!amtA || amtA <= 0) { if (quoteEl) quoteEl.textContent = ''; return; }
    try {
      const q = await fetch(`${API_BASE}/api/v1/pools/quote-add-liquidity?pool_id=${poolId}&amount_a=${amtA}`).then(r => r.json()).catch(() => null);
      if (q?.ok) {
        const liqBEl = overlay.querySelector('#liqB');
        if (liqBEl) liqBEl.value = q.amount_b;
        const tolMin = q.amount_b ? (q.amount_b * 0.98).toFixed(6) : '—';
        const tolMax = q.amount_b ? (q.amount_b * 1.02).toFixed(6) : '—';
        if (quoteEl) quoteEl.innerHTML =
          `Required: <strong>${q.amount_b} ${tokenB}</strong> (±2%: ${tolMin}–${tolMax})<br>` +
          `Est. LP shares: <strong>${q.lp_shares_estimate}</strong> · Your pool share: <strong>${q.share_pct}%</strong>`;
      }
    } catch {}
  }

  overlay.querySelector('#liqA')?.addEventListener('input', () => {
    clearTimeout(quoteTimer);
    quoteTimer = setTimeout(() => updateQuote('a'), 400);
  });
  overlay.querySelector('#liqB')?.addEventListener('input', () => {
    clearTimeout(quoteTimer);
    quoteTimer = setTimeout(() => updateQuote('b'), 400);
  });

  overlay.querySelector('#liqCancel').addEventListener('click', () => overlay.remove());

  overlay.querySelector('#liqAdd').addEventListener('click', async () => {
    const amtA = parseFloat(overlay.querySelector('#liqA').value);
    const amtB = parseFloat(overlay.querySelector('#liqB').value);
    const errEl = overlay.querySelector('#liqErr');
    const okEl = overlay.querySelector('#liqOk');
    errEl.style.display = 'none';

    if (!amtA || amtA <= 0 || !amtB || amtB <= 0) {
      errEl.textContent = 'Enter valid amounts for both tokens';
      errEl.style.display = '';
      return;
    }

    const btn = overlay.querySelector('#liqAdd');
    btn.disabled = true; btn.textContent = isCrossChain ? 'Creating Intent…' : 'Adding…';

    try {
      if (isCrossChain) {
        const chainSel = overlay.querySelector('#liqChain');
        const selOpt = chainSel?.selectedOptions[0];
        const chain = selOpt?.value || '';
        const tokenContract = selOpt?.dataset?.contract || '';
        const decimals = parseInt(selOpt?.dataset?.decimals || '18', 10);
        const evmAddress = (overlay.querySelector('#liqEvm')?.value || '').trim();

        if (!chain) { throw new Error('Select an external chain'); }
        if (!evmAddress) { throw new Error(`Enter your EVM address holding ${tokenB}`); }

        const ws = window.walletSession;
        if (!ws || !ws.buildWalletActionIntent) throw new Error('Unlock wallet with PIN or biometric to approve this action.');
        if (ws.isLocked && ws.isLocked()) throw new Error('Unlock wallet with PIN or biometric to approve this action.');

        const liqPayload = { pool_id: poolId, amount_a: amtA, amount_b: amtB, chain, token_contract: tokenContract, decimals, provider_thr: address, evm_address: evmAddress };
        const liqIntent = await ws.buildWalletActionIntent(
          'crosschain_add_liquidity',
          { from_thr: address, wallet_id: address, chain, asset: poolId, amount: String(amtA) },
          liqPayload
        );
        const { signature, public_key } = await ws.signWalletActionIntent(liqIntent);

        const r = await fetch(`${API_WRITE}/api/v1/pools/add-liquidity`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ intent: liqIntent, signature, public_key, payload: liqPayload }),
        });
        const d = await r.json().catch(() => ({}));
        if (r.ok && d.ok) {
          const chainLabel = selOpt?.dataset?.label || chain;
          okEl.innerHTML = `✅ Intent created.<br><br>Send <strong>${amtB} ${tokenB}</strong> to:<br>` +
            `<code style="font-size:.7rem;word-break:break-all;display:block;background:#1a1a2e;padding:8px;border-radius:4px;margin:8px 0">${d.vault_address}</code>` +
            `on ${chainLabel}.<br><br><small style="color:var(--muted)">Intent: ${d.intent_id}<br>Expires: ${new Date(d.expires_at * 1000).toLocaleString()}</small>`;
          okEl.style.display = '';
          setTimeout(() => overlay.remove(), 10000);
        } else {
          if (d.error === 'ratio_mismatch') {
            throw new Error(`${d.message || 'Ratio mismatch'}`);
          }
          throw new Error(d.message || d.error || 'Create intent failed');
        }
      } else {
        // Internal pool path (WBTC/L2E pairs) — signed intent required
        const ws = window.walletSession;
        if (!ws || !ws.buildWalletActionIntent) throw new Error('Unlock wallet with biometric/passkey to approve this action.');
        if (ws.isLocked && ws.isLocked()) throw new Error('Unlock wallet with biometric/passkey to approve this action.');
        const liqPayload = { pool_id: poolId, amount_a: amtA, amount_b: amtB };
        const liqIntent = await ws.buildWalletActionIntent(
          'pool_deposit_intent',
          { from_thr: address, wallet_id: address, chain: 'thronos', asset: poolId, amount: String(amtA) },
          liqPayload
        );
        const { signature, public_key } = await ws.signWalletActionIntent(liqIntent);
        const liqBody = { intent: liqIntent, signature, public_key, payload: liqPayload };
        const r = await fetch(`${API_WRITE}/api/wallet/v1/add_liquidity`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(liqBody),
        });
        const d = await r.json().catch(() => ({}));
        if (r.ok && (d.ok || d.status === 'success')) {
          okEl.textContent = '✅ Liquidity added!';
          okEl.style.display = '';
          setTimeout(() => overlay.remove(), 2000);
        } else {
          if (d.error === 'ratio_mismatch') throw new Error(d.message || 'Ratio mismatch');
          throw new Error(d.message || d.error || 'failed');
        }
      }
    } catch (e) {
      errEl.textContent = e.message || (isCrossChain ? 'Create intent failed' : 'Add liquidity failed');
      errEl.style.display = '';
      btn.disabled = false; btn.textContent = isCrossChain ? 'Create Intent' : 'Add Liquidity';
    }
  });
}

// ─── Epoch & Halving ────────────────────────────────────────────────────────────

async function showEpoch() {
  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span style="font-weight:700;color:#fff">⏳ Epoch & Halving</span>
        <span></span>
      </div>
      <div id="epochArea" style="padding:4px 0;color:var(--muted);font-size:.85rem">Loading…</div>
    </div>
  `);
  document.getElementById('backBtn').addEventListener('click', showWallet);

  const area = document.getElementById('epochArea');
  try {
    const [epochRes, schedRes, statsRes] = await Promise.allSettled([
      fetch(`${API_BASE}/api/mining/current-epoch`).then((r) => r.json()),
      fetch(`${API_BASE}/api/mining/halving-schedule`).then((r) => r.json()),
      fetch(`${API_BASE}/api/mining/ecosystem-stats`).then((r) => r.json()),
    ]);
    const epoch = epochRes.status === 'fulfilled' ? epochRes.value : null;
    const halvings = schedRes.status === 'fulfilled' ? (schedRes.value.halvings || []) : [];
    const stats = statsRes.status === 'fulfilled' ? statsRes.value : null;

    const halvingRows = halvings.slice(0, 8).map((h) => `
      <div style="display:flex;justify-content:space-between;align-items:center;background:rgba(255,255,255,.04);
                  border:1px solid rgba(255,255,255,.08);border-radius:10px;padding:10px 12px;margin-bottom:6px">
        <div>
          <div style="font-weight:700;color:#fff;font-size:.88rem">Epoch ${h.epoch}</div>
          <div style="font-size:.74rem;color:var(--muted)">${new Date(h.halving_date).toLocaleDateString()}</div>
        </div>
        <div style="text-align:right">
          <div style="font-size:.82rem;color:#ddd">${h.reward_before} → ${h.reward_after}</div>
          <div style="font-size:.74rem;color:var(--muted)">${Number(h.supply_at_halving).toLocaleString()} THR</div>
        </div>
      </div>
    `).join('');

    area.innerHTML = `
      <div style="text-align:center;background:linear-gradient(135deg,#221600,#140f00,#0d0d1a);
                  border:1px solid rgba(255,215,0,.4);border-radius:18px;padding:20px;margin-bottom:14px">
        <div style="font-size:.74rem;letter-spacing:2px;color:rgba(255,215,0,.7);font-weight:700">CURRENT EPOCH</div>
        <div style="font-size:2.6rem;font-weight:800;color:#FFD700;margin-top:4px">${epoch?.epoch ?? '—'}</div>
        <div style="font-size:.74rem;color:var(--muted);margin-top:4px">Block ${epoch?.current_block?.toLocaleString() ?? '—'} · range ${epoch?.block_range ?? '—'}</div>
        <div style="display:flex;justify-content:center;gap:28px;margin-top:14px">
          <div><div style="font-weight:700;color:#fff">${epoch?.current_reward ?? '—'}</div><div style="font-size:.72rem;color:var(--muted)">Reward/Block</div></div>
          <div><div style="font-weight:700;color:#fff">${epoch?.blocks_until_halving?.toLocaleString() ?? '—'}</div><div style="font-size:.72rem;color:var(--muted)">Blocks to Halving</div></div>
        </div>
        <div style="font-size:.8rem;color:#ccc;margin-top:12px">
          Est. halving: ${epoch?.halving_date_estimate ? new Date(epoch.halving_date_estimate).toLocaleDateString() : '—'}
        </div>
      </div>

      <div style="background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.08);border-radius:14px;padding:14px;margin-bottom:14px">
        <div style="display:flex;justify-content:space-between;margin-bottom:6px"><span style="color:var(--muted);font-size:.82rem">Circulating Supply</span><span style="font-weight:700;color:#fff;font-size:.82rem">${epoch?.supply_circulating?.toLocaleString() ?? '—'} THR</span></div>
        <div style="display:flex;justify-content:space-between;margin-bottom:6px"><span style="color:var(--muted);font-size:.82rem">Max Supply</span><span style="font-weight:700;color:#fff;font-size:.82rem">${(epoch?.supply_max ?? 21000001).toLocaleString()} THR</span></div>
        ${stats ? `
        <div style="display:flex;justify-content:space-between;margin-bottom:6px"><span style="color:var(--muted);font-size:.82rem">Halving Interval</span><span style="font-weight:700;color:#fff;font-size:.82rem">${stats.halving_interval_months} months</span></div>
        <div style="display:flex;justify-content:space-between"><span style="color:var(--muted);font-size:.82rem">Full Circulation (est.)</span><span style="font-weight:700;color:#fff;font-size:.82rem">~${stats.estimated_full_circulation_years} years</span></div>
        ` : ''}
      </div>

      <div style="font-size:.72rem;font-weight:700;color:var(--muted);letter-spacing:2px;margin-bottom:8px;text-transform:uppercase">Halving Schedule</div>
      ${halvingRows || '<p style="color:var(--muted);font-size:.82rem">No schedule data available.</p>'}
    `;
  } catch (e) {
    area.innerHTML = `<p style="color:#ff6b6b;font-size:.85rem">Failed to load epoch data.</p>`;
  }
}

// ─── Create Token ──────────────────────────────────────────────────────────────

async function showCreateToken() {
  const address = getActiveAddr();
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span style="font-weight:700;color:#fff">🪙 Create Token</span>
        <span></span>
      </div>
      <div style="padding:4px 0">
        <p style="color:var(--muted);font-size:.8rem;margin-bottom:14px">
          Launch your own experimental token on the Thronos network. The full supply is minted to your address.
        </p>
        <label style="font-size:.82rem;color:var(--muted)">Token Name</label>
        <input type="text" id="tokName" class="input" placeholder="e.g. My Awesome Token" style="margin-bottom:10px">
        <label style="font-size:.82rem;color:var(--muted)">Symbol (1-8 chars, A-Z0-9)</label>
        <input type="text" id="tokSymbol" class="input" placeholder="e.g. MAT" maxlength="8" style="margin-bottom:10px;text-transform:uppercase">
        <label style="font-size:.82rem;color:var(--muted)">Total Supply</label>
        <input type="number" id="tokSupply" class="input" placeholder="1000000" min="0" step="1" inputmode="decimal" style="margin-bottom:10px">
        <label style="font-size:.82rem;color:var(--muted)">Decimals (0-18)</label>
        <input type="number" id="tokDecimals" class="input" placeholder="8" min="0" max="18" step="1" value="8" style="margin-bottom:14px">
        <button id="tokCreateBtn" class="btn btn--primary" style="width:100%;padding:13px">Create Token</button>
        <div id="tokErr" style="margin-top:10px;color:#ff6b6b;font-size:.82rem;display:none"></div>
        <div id="tokOk" style="margin-top:10px;color:#00ff66;font-size:.82rem;display:none"></div>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);
  document.getElementById('tokCreateBtn').addEventListener('click', async () => {
    const name = document.getElementById('tokName').value.trim();
    const symbol = document.getElementById('tokSymbol').value.trim().toUpperCase();
    const supply = parseFloat(document.getElementById('tokSupply').value);
    const decimals = parseInt(document.getElementById('tokDecimals').value, 10);
    const errEl = document.getElementById('tokErr');
    const okEl = document.getElementById('tokOk');
    errEl.style.display = 'none'; okEl.style.display = 'none';

    if (!name || !symbol || !supply || supply <= 0) {
      errEl.textContent = 'Fill in name, symbol and a positive supply';
      errEl.style.display = '';
      return;
    }
    const ws = window.walletSession;
    if (ws && ws.isLocked && ws.isLocked()) {
      errEl.textContent = 'Unlock wallet with biometric/passkey to approve this action.';
      errEl.style.display = ''; return;
    }

    const tokenApproved = await requireTxApproval({
      action: 'Create Token',
      address,
      lines: [
        { label: 'Name', value: name },
        { label: 'Symbol', value: symbol },
        { label: 'Supply', value: supply.toLocaleString() },
        { label: 'Decimals', value: String(isNaN(decimals) ? 8 : decimals) },
      ],
    });
    if (!tokenApproved) return;

    const btn = document.getElementById('tokCreateBtn');
    btn.disabled = true; btn.textContent = 'Creating…';
    try {
      const effDecimals = isNaN(decimals) ? 8 : decimals;
      if (!ws || !ws.buildWalletActionIntent) {
        errEl.textContent = 'Unlock wallet with biometric/passkey to approve this action.'; errEl.style.display = ''; btn.disabled = false; btn.textContent = 'Create Token'; return;
      }
      const tokPayload = { name, symbol, total_supply: supply, decimals: effDecimals };
      const tokIntent = await ws.buildWalletActionIntent(
        'token_create',
        { from_thr: address, wallet_id: address, chain: 'thronos', asset: symbol, amount: String(supply) },
        tokPayload
      );
      const { signature, public_key } = await ws.signWalletActionIntent(tokIntent);
      const tokBody = { intent: tokIntent, signature, public_key, payload: tokPayload };
      btn.textContent = 'Creating…';
      const r = await fetch(`${API_WRITE}/api/wallet/v1/create_token`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(tokBody),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && (d.ok || d.status === 'success')) {
        okEl.textContent = `✅ Token ${symbol} created! Full supply credited to your wallet.`;
        okEl.style.display = '';
        btn.textContent = 'Created';
      } else {
        throw new Error(d.message || d.error || 'failed');
      }
    } catch (e) {
      errEl.textContent = e.message === 'wallet_locked' ? 'Unlock wallet with biometric/passkey to approve this action.' : (e.message || 'Token creation failed');
      errEl.style.display = '';
      btn.disabled = false; btn.textContent = 'Create Token';
    }
  });
}

// ─── NFTs ──────────────────────────────────────────────────────────────────────

async function showNFTs() {
  const address = getActiveAddr();
  if (!address || !unlocked.has(address)) { showUnlock(); return; }

  render(`
    <div class="screen">
      <div class="header">
        <button class="btn--icon" id="backBtn">←</button>
        <span style="font-weight:700;color:#fff">🖼️ NFTs</span>
        <button class="btn--icon" id="mintBtn" title="Mint NFT">＋</button>
      </div>
      <div id="nftBody" style="margin-top:10px">
        <p style="color:var(--muted);text-align:center;padding:20px">Loading NFTs…</p>
      </div>
    </div>
  `);

  document.getElementById('backBtn').addEventListener('click', showWallet);
  document.getElementById('mintBtn').addEventListener('click', showMintNFT);

  try {
    const r = await fetch(`${API_BASE}/api/v1/nfts`);
    const d = await r.json().catch(() => ({}));
    const nfts = d.nfts || [];
    const el = document.getElementById('nftBody');
    if (!el) return;

    if (!nfts.length) {
      el.innerHTML = '<p style="color:var(--muted);text-align:center;padding:20px">No NFTs minted yet. Tap + to mint the first one.</p>';
      return;
    }

    el.innerHTML = nfts.slice().reverse().map(nft => {
      const isMine = (nft.owner || '').toUpperCase() === address;
      const img = nft.image_url
        ? `<img src="${nft.image_url}" style="width:100%;aspect-ratio:1;object-fit:cover;border-radius:8px;margin-bottom:8px">`
        : `<div style="width:100%;aspect-ratio:1;border-radius:8px;margin-bottom:8px;background:#1a1040;display:flex;align-items:center;justify-content:center;font-size:2rem">🖼️</div>`;
      return `<div class="card" style="padding:12px;margin-bottom:10px">
        ${img}
        <div style="font-size:.95rem;font-weight:700;color:#fff">${escHtml(nft.name || 'Untitled')}</div>
        <div style="font-size:.76rem;color:var(--muted);margin:2px 0 8px">${escHtml(nft.description || '')}</div>
        <div style="display:flex;justify-content:space-between;font-size:.78rem;color:var(--muted);margin-bottom:8px">
          <span>Owner: ${isMine ? 'You' : shortAddr(nft.owner || '')}</span>
          <span>${nft.price ? nft.price + ' THR' : 'Not for sale'}</span>
        </div>
        ${(!isMine && nft.for_sale && nft.price > 0)
          ? `<button class="btn btn--primary" style="width:100%;padding:9px;font-size:.82rem" onclick="buyNFT('${nft.id}')">Buy for ${nft.price} THR</button>`
          : ''}
      </div>`;
    }).join('');
  } catch (e) {
    const el = document.getElementById('nftBody');
    if (el) el.innerHTML = `<p style="color:#ff6b6b;text-align:center;padding:20px">Error: ${e.message}</p>`;
  }
}

async function buyNFT(nftId) {
  const address = getActiveAddr();
  const ws = window.walletSession;
  if (ws && ws.isLocked && ws.isLocked()) {
    alert('Unlock wallet with biometric/passkey to approve this action.'); return;
  }
  const approved = await requireTxApproval({
    action: 'Buy NFT',
    address,
    lines: [{ label: 'NFT', value: nftId }],
  });
  if (!approved) return;
  try {
    if (!ws || !ws.buildWalletActionIntent) { alert('Unlock wallet with biometric/passkey to approve this action.'); return; }
    const buyPayload = { nft_id: nftId };
    const buyIntent = await ws.buildWalletActionIntent(
      'nft_buy',
      { from_thr: address, wallet_id: address, chain: 'thronos', asset: nftId },
      buyPayload
    );
    const { signature, public_key } = await ws.signWalletActionIntent(buyIntent);
    const buyBody = { intent: buyIntent, signature, public_key, payload: buyPayload };
    const r = await fetch(`${API_WRITE}/api/wallet/v1/nfts/buy`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(buyBody),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok && (d.ok || d.status === 'success')) {
      alert('✅ NFT purchased!');
      showNFTs();
    } else {
      throw new Error(d.message || d.error || 'failed');
    }
  } catch (e) {
    alert('Buy failed: ' + (e.message === 'wallet_locked' ? 'Unlock wallet with biometric/passkey to approve this action.' : e.message));
  }
}

function showMintNFT() {
  const address = getActiveAddr();
  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:#000000aa;z-index:999;display:flex;align-items:flex-end;justify-content:center;';
  overlay.innerHTML = `
    <div style="background:#13112a;border-radius:16px 16px 0 0;width:100%;max-width:480px;padding:20px 20px 32px;max-height:88vh;overflow-y:auto">
      <div style="font-size:1rem;font-weight:700;color:#fff;margin-bottom:14px">🖼️ Mint NFT</div>
      <label style="font-size:.82rem;color:var(--muted)">Image (optional)</label>
      <input type="file" id="nftImg" accept="image/png,image/jpeg,image/gif,image/webp" style="margin-bottom:10px;width:100%;color:var(--muted)">
      <label style="font-size:.82rem;color:var(--muted)">Name</label>
      <input type="text" id="nftName" class="input" placeholder="NFT name" style="margin-bottom:10px">
      <label style="font-size:.82rem;color:var(--muted)">Description</label>
      <input type="text" id="nftDesc" class="input" placeholder="Optional description" style="margin-bottom:10px">
      <label style="font-size:.82rem;color:var(--muted)">Price (THR, 0 = not for sale)</label>
      <input type="number" id="nftPrice" class="input" placeholder="0" min="0" step="0.01" inputmode="decimal" style="margin-bottom:10px">
      <label style="font-size:.82rem;color:var(--muted)">Royalties % (0-50)</label>
      <input type="number" id="nftRoyalty" class="input" placeholder="10" min="0" max="50" step="1" value="10" style="margin-bottom:14px">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <button id="nftCancel" class="btn btn--ghost" style="padding:12px">Cancel</button>
        <button id="nftMintBtn" class="btn btn--primary" style="padding:12px">Mint</button>
      </div>
      <div id="nftErr" style="margin-top:10px;color:#ff6b6b;font-size:.82rem;display:none"></div>
      <div id="nftOk" style="margin-top:10px;color:#00ff66;font-size:.82rem;display:none"></div>
    </div>`;
  document.body.appendChild(overlay);
  overlay.querySelector('#nftCancel').addEventListener('click', () => overlay.remove());

  const readFileAsDataUrl = (file) => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });

  overlay.querySelector('#nftMintBtn').addEventListener('click', async () => {
    const name = overlay.querySelector('#nftName').value.trim();
    const description = overlay.querySelector('#nftDesc').value.trim();
    const price = parseFloat(overlay.querySelector('#nftPrice').value) || 0;
    const royalties = parseInt(overlay.querySelector('#nftRoyalty').value, 10) || 0;
    const file = overlay.querySelector('#nftImg').files[0];
    const errEl = overlay.querySelector('#nftErr');
    const okEl = overlay.querySelector('#nftOk');
    errEl.style.display = 'none'; okEl.style.display = 'none';

    if (!name) { errEl.textContent = 'Enter a name'; errEl.style.display = ''; return; }
    const ws = window.walletSession;
    if (ws && ws.isLocked && ws.isLocked()) {
      errEl.textContent = 'Unlock wallet with biometric/passkey to approve this action.';
      errEl.style.display = ''; return;
    }

    const mintApproved = await requireTxApproval({
      action: 'Mint NFT',
      address,
      lines: [
        { label: 'Name', value: name },
        { label: 'Price', value: `${price} THR` },
        { label: 'Royalties', value: `${royalties}%` },
      ],
    });
    if (!mintApproved) return;

    const btn = overlay.querySelector('#nftMintBtn');
    btn.disabled = true; btn.textContent = 'Minting…';
    try {
      let image_data_url = '';
      if (file) image_data_url = await readFileAsDataUrl(file);
      if (!ws || !ws.buildWalletActionIntent) {
        errEl.textContent = 'Unlock wallet with biometric/passkey to approve this action.'; errEl.style.display = ''; btn.disabled = false; btn.textContent = 'Mint'; return;
      }
      const mintPayload = { name, description, category: 'art', price, royalties };
      const mintIntent = await ws.buildWalletActionIntent(
        'nft_mint',
        { from_thr: address, wallet_id: address, chain: 'thronos', asset: 'NFT', amount: String(price) },
        mintPayload
      );
      const { signature, public_key } = await ws.signWalletActionIntent(mintIntent);
      const mintBody = { intent: mintIntent, signature, public_key, payload: mintPayload, image_data_url };
      btn.textContent = 'Minting…';
      const r = await fetch(`${API_WRITE}/api/wallet/v1/nfts/mint`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(mintBody),
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && (d.ok || d.status === 'success')) {
        okEl.textContent = '✅ NFT minted!';
        okEl.style.display = '';
        setTimeout(() => { overlay.remove(); showNFTs(); }, 1500);
      } else {
        throw new Error(d.message || d.error || 'failed');
      }
    } catch (e) {
      errEl.textContent = e.message || 'Mint failed';
      errEl.style.display = '';
      btn.disabled = false; btn.textContent = 'Mint';
    }
  });
}

// ─── Auto-update toast ───────────────────────────────────────────────────────

let _updateToastShown = false;
function _showUpdateToast() {
  if (_updateToastShown) return;
  _updateToastShown = true;
  const toast = document.createElement('div');
  toast.style.cssText = 'position:fixed;bottom:16px;left:16px;right:16px;z-index:20000;background:linear-gradient(135deg,#1a1040,#0d0a1a);border:1px solid #7c5cbf;border-radius:12px;padding:14px 16px;display:flex;align-items:center;justify-content:space-between;gap:12px;box-shadow:0 8px 32px rgba(0,0,0,.6);';
  toast.innerHTML = `
    <div style="color:#e8e0ff;font-size:.88rem;flex:1">
      <div style="font-weight:700;margin-bottom:2px">Update available</div>
      <div style="color:#b08cf8;font-size:.78rem">Tap refresh to get the latest version</div>
    </div>
    <button id="updateRefreshBtn" style="background:#7c5cbf;border:none;color:#fff;padding:8px 18px;border-radius:8px;font-weight:700;font-size:.85rem;cursor:pointer;flex-shrink:0">Refresh</button>
    <button id="updateDismissBtn" style="background:none;border:none;color:#666;font-size:1.1rem;cursor:pointer;padding:4px 6px;flex-shrink:0">✕</button>`;
  document.body.appendChild(toast);
  toast.querySelector('#updateRefreshBtn').addEventListener('click', () => location.reload());
  toast.querySelector('#updateDismissBtn').addEventListener('click', () => toast.remove());
}

// ─── Extra CSS for new components (injected once) ────────────────────────────

function injectExtraStyles() {
  if (document.getElementById('pwa-extra-css')) return;
  const s = document.createElement('style');
  s.id = 'pwa-extra-css';
  s.textContent = `
    .token-row {
      display: flex; align-items: center; gap: 12px;
      padding: 12px 0; border-bottom: 1px solid var(--border);
    }
    .token-row:last-child { border-bottom: none; }
    .token-icon { font-size: 1.3rem; width: 28px; text-align: center; }
    .token-sym { font-weight: 600; flex: 1; }
    .token-bal { color: var(--text); font-size: .95rem; font-weight: 500; }
    .acc-card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: var(--radius); padding: 14px 16px;
      display: flex; align-items: center; gap: 12px; cursor: pointer;
      transition: border-color .15s;
    }
    .acc-card--active { border-color: var(--accent); }
    .acc-card:active { background: var(--card2); }
    .acc-card__info { flex: 1; }
    .acc-card__label { font-weight: 600; font-size: .95rem; }
    .acc-card__addr { color: var(--muted); font-size: .8rem; font-family: monospace; margin-top: 2px; }
    .acc-card__del { color: var(--muted); font-size: .9rem; }
    .acc-badge {
      display: inline-block; background: var(--success-bg); color: var(--success-text);
      font-size: .72rem; padding: 2px 7px; border-radius: 99px; margin-top: 4px;
    }
  `;
  document.head.appendChild(s);
}

// ─── EVM Asset Actions (PWA) ──────────────────────────────────────────────────

// Minimal RLP encoder — EIP-155 compatible
const _pwaRlp = (() => {
  const h2b = h => { h = h.replace(/^0x/,''); if(h.length%2)h='0'+h; const a=new Uint8Array(h.length/2); for(let i=0;i<a.length;i++)a[i]=parseInt(h.slice(i*2,i*2+2),16); return a; };
  const cat = (...arrs) => { const r=new Uint8Array(arrs.reduce((s,a)=>s+a.length,0)); let o=0; for(const a of arrs){r.set(a,o);o+=a.length;} return r; };
  const bn2b = n => { if(n===0n||n===0)return new Uint8Array(0); let h=(typeof n==='bigint'?n:BigInt(n)).toString(16); if(h.length%2)h='0'+h; return h2b(h); };
  const lenHdr = (len,base) => { if(len<56)return new Uint8Array([base+len]); const lb=bn2b(BigInt(len)); return cat(new Uint8Array([base+55+lb.length]),lb); };
  const enc = v => {
    if(Array.isArray(v)){const inner=cat(...v.map(enc));return cat(lenHdr(inner.length,0xc0),inner);}
    let bytes=v instanceof Uint8Array?v:(typeof v==='string'&&v.startsWith('0x')?h2b(v):bn2b(typeof v==='bigint'?v:BigInt(v)));
    if(bytes.length===1&&bytes[0]<0x80)return bytes;
    return cat(lenHdr(bytes.length,0x80),bytes);
  };
  return { encode:enc, hexToBytes:h2b, cat, bn2b };
})();

function _pwaEncodeErc20Transfer(toAddress, amount, decimals) {
  const sel = 'a9059cbb';
  const addrPad = toAddress.replace(/^0x/,'').toLowerCase().padStart(64,'0');
  const amtPad = BigInt(Math.round(amount * 10 ** decimals)).toString(16).padStart(64,'0');
  return '0x' + sel + addrPad + amtPad;
}

async function _pwaEvmRpc(network, method, params) {
  const rpcKey = {ethereum:'eth',bnb:'bnb',arbitrum:'arb',base:'base',polygon:'poly'}[network];
  const rpc = rpcKey ? _CC_RPC[rpcKey] : null;
  if (!rpc) throw new Error('unknown_network');
  const r = await fetch(rpc, {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({jsonrpc:'2.0', method, params, id: Date.now()}),
    signal: AbortSignal.timeout(10000),
  });
  const d = await r.json();
  if (d.error) throw new Error(d.error.message || JSON.stringify(d.error));
  return d.result;
}

// Sign EVM transaction (EIP-155 legacy) using noble secp256k1 from _loadNobleLibs
async function _pwaEvmSignAndBroadcast({ network, from, to, value=0n, data='0x', gasLimit, gasPrice, nonce }) {
  const chainId = _EVM_CHAIN_IDS[network];
  if (!chainId) throw new Error('unsupported_network');
  if (!_pwaSigningCtx?.privHex) throw new Error('wallet_locked');

  const unsigned = _pwaRlp.encode([
    _pwaRlp.bn2b(BigInt(nonce)),
    _pwaRlp.bn2b(BigInt(gasPrice)),
    _pwaRlp.bn2b(BigInt(gasLimit)),
    _pwaRlp.hexToBytes(to),
    _pwaRlp.bn2b(BigInt(value)),
    _pwaRlp.hexToBytes(data.replace(/^0x/,'')||''),
    _pwaRlp.bn2b(BigInt(chainId)),
    new Uint8Array(0),
    new Uint8Array(0),
  ]);
  const unsignedHex = '0x' + Array.from(unsigned).map(b=>b.toString(16).padStart(2,'0')).join('');

  // Keccak256 via server (hash utility — no keys sent)
  const hashRes = await fetch('/api/wallet/v1/keccak256', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({hex: unsignedHex}),
  });
  const hashData = await hashRes.json();
  if (!hashData.ok) throw new Error('keccak256_failed');
  const txHashHex = hashData.hash.replace(/^0x/,'');

  // Sign with secp256k1 — private key stays in JS memory only.
  // @noble/curves  → .sign()      (synchronous, returns Signature with .recovery)
  // @noble/secp256k1 → .signAsync() (async)
  // Support both to avoid "signAsync is not a function" at runtime.
  const { secp256k1 } = await _loadNobleLibs();
  const privBytes = _pwaRlp.hexToBytes(_pwaSigningCtx.privHex.replace(/^0x/,''));
  let sig;
  if (typeof secp256k1.signAsync === 'function') {
    sig = await secp256k1.signAsync(txHashHex, privBytes, { lowS: true });
  } else if (typeof secp256k1.sign === 'function') {
    sig = secp256k1.sign(txHashHex, privBytes, { lowS: true });
  } else {
    throw new Error('EVM signer unavailable. Wallet build must be updated before sending.');
  }
  const recovery = sig.recovery ?? 0;
  const v = BigInt(chainId) * 2n + 35n + BigInt(recovery);
  const r32 = sig.r.toString(16).padStart(64,'0');
  const s32 = sig.s.toString(16).padStart(64,'0');

  const signed = _pwaRlp.encode([
    _pwaRlp.bn2b(BigInt(nonce)),
    _pwaRlp.bn2b(BigInt(gasPrice)),
    _pwaRlp.bn2b(BigInt(gasLimit)),
    _pwaRlp.hexToBytes(to),
    _pwaRlp.bn2b(BigInt(value)),
    _pwaRlp.hexToBytes(data.replace(/^0x/,'')||''),
    _pwaRlp.bn2b(v),
    _pwaRlp.hexToBytes(r32),
    _pwaRlp.hexToBytes(s32),
  ]);
  const signedHex = '0x' + Array.from(signed).map(b=>b.toString(16).padStart(2,'0')).join('');
  return await _pwaEvmRpc(network, 'eth_sendRawTransaction', [signedHex]);
}

function pwaOpenEvmAssetActions(network, evmAddr, tokenSym) {
  const existing = document.getElementById('pwaEvmActionSheet');
  if (existing) existing.remove();
  const netLabel = {ethereum:'Ethereum',bnb:'BNB Chain',arbitrum:'Arbitrum',base:'Base',polygon:'Polygon'}[network] || network;
  const tokenLabel = tokenSym || 'Assets';
  const hasPool = !!_EVM_POOL_IDS[network];
  const overlay = document.createElement('div');
  overlay.id = 'pwaEvmActionSheet';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.78);z-index:10000;display:flex;align-items:flex-end;justify-content:center;';
  const sheet = document.createElement('div');
  sheet.style.cssText = 'background:#13112a;border:1px solid #2a2050;border-radius:14px 14px 0 0;padding:20px 20px 32px;width:100%;max-width:480px;';
  sheet.innerHTML = `
    <div style="font-size:14px;font-weight:700;color:#b08cf8;margin-bottom:14px;">${escHtml(tokenLabel)} on ${escHtml(netLabel)}</div>
    <button id="pwaEvmSendBtn" disabled style="width:100%;margin-bottom:4px;padding:12px;background:rgba(176,140,248,0.04);border:1px solid #1a1535;border-radius:8px;color:#777;font-size:13px;cursor:wait;text-align:left;opacity:0.55;">💸 Send ${escHtml(tokenLabel)}<span id="pwaEvmSendBtnSub" style="display:block;font-size:10px;color:#888;margin-top:2px;">Verifying signer &amp; address…</span></button>
    <div id="pwaEvmGuardDebug" style="margin-bottom:8px;padding:5px 8px;background:rgba(0,0,0,0.3);border-radius:5px;font-size:10px;font-family:monospace;color:#666;min-height:16px;"></div>
    ${hasPool ? `<button id="pwaEvmDepositBtn" style="width:100%;margin-bottom:8px;padding:12px;background:rgba(0,200,255,0.06);border:1px solid #004466;border-radius:8px;color:#fff;font-size:13px;cursor:pointer;text-align:left;">💧 Deposit to Pool</button>` : ''}
    <button id="pwaEvmCopyBtn" style="width:100%;margin-bottom:8px;padding:12px;background:rgba(0,0,0,0.3);border:1px solid #2a2050;border-radius:8px;color:#aaa;font-size:13px;cursor:pointer;text-align:left;">📋 Copy Address (${evmAddr.slice(0,6)}…${evmAddr.slice(-4)})</button>
    <button id="pwaEvmCancelBtn" style="width:100%;padding:10px;background:none;border:1px solid #333;border-radius:8px;color:#666;font-size:12px;cursor:pointer;">Cancel</button>
  `;
  overlay.appendChild(sheet);
  overlay.addEventListener('click', e => { if(e.target===overlay) overlay.remove(); });
  document.body.appendChild(overlay);

  // Async guard check — enables Send only when all 5 guards pass
  _pwaEvmSendGuard(network, evmAddr).then(guard => {
    const btn = sheet.querySelector('#pwaEvmSendBtn');
    const sub = sheet.querySelector('#pwaEvmSendBtnSub');
    const dbg = sheet.querySelector('#pwaEvmGuardDebug');
    const code = guard.reason || (guard.ok ? 'ok' : 'unknown');
    // Safe console debug — no privHex, only public address
    console.info('[pwa-evm-send-guard]', {
      network,
      displayed: evmAddr,
      derived: guard.derivedAddr || '(not derived)',
      code,
      ok: guard.ok,
    });
    if (!btn) return;
    if (guard.ok) {
      btn.disabled = false;
      btn.style.background = 'rgba(176,140,248,0.12)';
      btn.style.border = '1px solid #b08cf8';
      btn.style.color = '#b08cf8';
      btn.style.cursor = 'pointer';
      btn.style.opacity = '1';
      if (sub) sub.remove();
      if (dbg) { dbg.style.color = '#3a3'; dbg.textContent = 'guard: ok'; }
    } else {
      btn.style.cursor = 'not-allowed';
      btn.style.opacity = '0.38';
      if (sub) sub.textContent = guard.userMsg.split('\n')[0];
      if (dbg) {
        dbg.style.color = '#f88';
        dbg.textContent = 'guard: ' + code +
          (guard.derivedAddr ? ' · derived: ' + guard.derivedAddr.slice(0,10) + '…' : '') +
          ' · displayed: ' + evmAddr.slice(0,10) + '…';
      }
    }
  }).catch(err => {
    const sub = sheet.querySelector('#pwaEvmSendBtnSub');
    const dbg = sheet.querySelector('#pwaEvmGuardDebug');
    console.info('[pwa-evm-send-guard]', { network, displayed: evmAddr, code: 'guard_threw', ok: false, error: String(err) });
    if (sub) sub.textContent = 'Signer check failed.';
    if (dbg) { dbg.style.color = '#f88'; dbg.textContent = 'guard: guard_threw · ' + String(err).slice(0, 60); }
  });

  sheet.querySelector('#pwaEvmSendBtn').addEventListener('click', (e) => {
    if (e.currentTarget.disabled) return;
    overlay.remove();
    pwaOpenEvmSendModal(network, evmAddr, tokenSym);
  });
  if (hasPool) {
    sheet.querySelector('#pwaEvmDepositBtn').addEventListener('click', () => {
      overlay.remove();
      pwaOpenPoolDepositModal(network, evmAddr);
    });
  }
  sheet.querySelector('#pwaEvmCopyBtn').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(evmAddr); } catch {}
    const btn = sheet.querySelector('#pwaEvmCopyBtn');
    if (btn) btn.textContent = '✓ Copied';
  });
  sheet.querySelector('#pwaEvmCancelBtn').addEventListener('click', () => overlay.remove());
}

async function pwaOpenEvmSendModal(network, evmAddr, tokenSym) {
  // ── Run all pre-send guards before rendering any signing UI ─────────────
  const guard = await _pwaEvmSendGuard(network, evmAddr);
  if (!guard.ok) {
    alert(guard.userMsg);
    return;
  }
  // ── Guards passed — safe to open modal ───────────────────────────────────

  const existing = document.getElementById('pwaEvmSendModal');
  if (existing) existing.remove();
  const netLabel = {ethereum:'Ethereum',bnb:'BNB Chain',arbitrum:'Arbitrum',base:'Base',polygon:'Polygon'}[network] || network;
  const nativeSym = {ethereum:'ETH',bnb:'BNB',arbitrum:'ETH',base:'ETH'}[network] || 'ETH';
  const sendSym = tokenSym || nativeSym;

  const overlay = document.createElement('div');
  overlay.id = 'pwaEvmSendModal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.88);z-index:10001;display:flex;align-items:center;justify-content:center;padding:16px;';
  overlay.innerHTML = `
  <div style="background:#13112a;border:1px solid #2a2050;border-radius:12px;padding:20px;width:100%;max-width:420px;font-size:13px;">
    <div style="font-weight:700;color:#b08cf8;margin-bottom:12px;font-size:15px;">💸 Send ${escHtml(sendSym)} on ${escHtml(netLabel)}</div>
    <div style="color:#888;font-size:10px;margin-bottom:12px;">From: <span style="font-family:monospace;color:#aaa">${evmAddr}</span></div>
    <label style="color:#aaa;font-size:11px;">Recipient address (Thronos THR… or external 0x…)</label>
    <input id="pwaEvmSendTo" placeholder="THR… or 0x…" style="width:100%;box-sizing:border-box;margin:4px 0 6px;padding:8px;background:#0d0a1a;border:1px solid #2a2050;border-radius:6px;color:#fff;font-family:monospace;font-size:12px;">
    <div id="pwaRecipientBadge" style="font-size:10px;min-height:14px;margin-bottom:8px;"></div>
    <div id="pwaIntAuthRow" style="display:none;">
      <div id="pwaIntSignerStatus" style="font-size:11px;color:#aaa;margin-bottom:6px;"></div>
      <div id="pwaIntLegacyToggleRow" style="margin-top:2px;">
        <a href="#" id="pwaIntLegacyToggle" style="font-size:10px;color:#555;text-decoration:underline;">Use legacy authorization instead</a>
      </div>
      <div id="pwaIntLegacyRow" style="display:none;margin-top:6px;">
        <label style="color:#888;font-size:10px;">Legacy authorization fallback</label>
        <input id="pwaIntAuthSecret" type="password" placeholder="Your send / pledge secret" autocomplete="off" style="width:100%;box-sizing:border-box;margin:4px 0 10px;padding:8px;background:#0d0a1a;border:1px solid #2a2050;border-radius:6px;color:#fff;font-size:12px;">
      </div>
    </div>
    <label style="color:#aaa;font-size:11px;">Amount (${escHtml(sendSym)})</label>
    <input id="pwaEvmSendAmt" type="number" min="0" step="any" placeholder="0.00" style="width:100%;box-sizing:border-box;margin:4px 0 10px;padding:8px;background:#0d0a1a;border:1px solid #2a2050;border-radius:6px;color:#fff;font-size:13px;">
    <div id="pwaEvmGasEst" style="font-size:10px;color:#888;margin-bottom:10px;min-height:14px;"></div>
    <div style="display:flex;gap:8px;margin-top:4px;">
      <button id="pwaEvmGasBtn" style="flex:1;padding:9px;background:rgba(0,0,0,0.4);border:1px solid #2a2050;color:#8af;border-radius:6px;cursor:pointer;font-size:12px;">Estimate Gas</button>
      <button id="pwaEvmSendConfirmBtn" style="flex:1;padding:9px;background:rgba(176,140,248,0.15);border:1px solid #b08cf8;color:#b08cf8;border-radius:6px;cursor:pointer;font-size:12px;font-weight:700;">Send</button>
    </div>
    <button id="pwaEvmSendCancelBtn" style="width:100%;margin-top:8px;padding:8px;background:none;border:1px solid #333;border-radius:6px;color:#666;font-size:11px;cursor:pointer;">Cancel</button>
    <div id="pwaEvmSendResult" style="margin-top:10px;font-size:11px;min-height:14px;"></div>
    <div style="margin-top:12px;padding:8px;background:rgba(255,200,0,0.04);border:1px solid #332200;border-radius:6px;font-size:10px;color:#887766;">
      ⚠ External sends use your Thronos secp256k1 key (EIP-155). Internal transfers use server-side ledger — no chain fee needed. Private key never leaves your device.
    </div>
  </div>`;
  overlay.addEventListener('click', e => { if(e.target===overlay) overlay.remove(); });
  document.body.appendChild(overlay);

  overlay.querySelector('#pwaEvmSendCancelBtn').addEventListener('click', () => overlay.remove());

  // ── Recipient resolver ───────────────────────────────────────────────────
  let _recipientResolved = null;  // cached resolve-recipient result
  async function _resolveRecipient(addr) {
    const badge   = overlay.querySelector('#pwaRecipientBadge');
    const authRow = overlay.querySelector('#pwaIntAuthRow');
    const gasBtn  = overlay.querySelector('#pwaEvmGasBtn');
    if (!addr) { _recipientResolved = null; if (badge) badge.textContent = ''; if (authRow) authRow.style.display='none'; return; }
    if (badge) badge.textContent = '…';
    try {
      const resp = await fetch('/api/wallet/resolve-recipient', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ recipient: addr, asset: tokenSym || sendSym, chain: network }),
      });
      const r = await resp.json();
      _recipientResolved = r;
      if (r.settlement_mode === 'internal') {
        // Show internal balance so user knows what's available before entering amount
        const fromThr = window.walletSession?.getAddress?.() || '';
        let balNote = '';
        if (fromThr) {
          try {
            const chainNorm = { bnb: 'bsc', ethereum: 'eth' }[network] || network;
            const assetStr  = (tokenSym || sendSym).toUpperCase();
            const bResp = await fetch(`/api/wallet/internal-balance?thr_address=${encodeURIComponent(fromThr)}&asset=${encodeURIComponent(assetStr)}&chain=${encodeURIComponent(chainNorm)}`);
            const bData = await bResp.json();
            if (bData.ok) balNote = ` | Available: ${bData.balance} ${assetStr} (${bData.balance_source === 'bootstrap_existing_wallet_balance' ? 'from history' : 'ledger'})`;
          } catch (_) {}
        }
        if (badge) { badge.style.color='#6f8'; badge.textContent=`🏠 Internal Thronos transfer — THR fee, no chain gas needed.${balNote}`; }
        if (authRow) authRow.style.display='block';
        if (gasBtn)  gasBtn.style.display='none';
        // Update signer status text based on wallet state
        const signerStatus = overlay.querySelector('#pwaIntSignerStatus');
        if (signerStatus) {
          const ws = window.walletSession;
          if (ws && !ws.isLocked() && ws.hasRuntimeSigningMaterial()) {
            signerStatus.style.color = '#6f8';
            signerStatus.textContent = '🔐 Confirm with wallet signer (biometric / passkey)';
          } else if (ws && ws.isBound()) {
            signerStatus.style.color = '#fa8';
            signerStatus.textContent = '🔒 Wallet locked — unlock with PIN to sign internal transfer';
          } else {
            signerStatus.style.color = '#888';
            signerStatus.textContent = 'No signing key bound — use legacy authorization below';
            const legacyRow = overlay.querySelector('#pwaIntLegacyRow');
            if (legacyRow) legacyRow.style.display = 'block';
          }
        }
        // Wire legacy toggle once
        const legacyToggle = overlay.querySelector('#pwaIntLegacyToggle');
        if (legacyToggle && !legacyToggle.dataset.wired) {
          legacyToggle.dataset.wired = '1';
          legacyToggle.addEventListener('click', e => {
            e.preventDefault();
            const legacyRow = overlay.querySelector('#pwaIntLegacyRow');
            if (legacyRow) legacyRow.style.display = legacyRow.style.display === 'none' ? 'block' : 'none';
          });
        }
      } else if (r.settlement_mode === 'external_chain') {
        if (badge) { badge.style.color='#8af'; badge.textContent=`🌐 External chain send on ${netLabel} — requires native gas.`; }
        if (authRow) authRow.style.display='none';
        if (gasBtn)  gasBtn.style.display='';
      } else {
        if (badge) { badge.style.color='#f88'; badge.textContent='⚠ Recipient not recognized.'; }
        if (authRow) authRow.style.display='none';
        _recipientResolved = null;
      }
    } catch (e) {
      if (badge) { badge.style.color='#f88'; badge.textContent='Recipient lookup failed — proceeding as external.'; }
      _recipientResolved = null;
    }
  }
  const toInput = overlay.querySelector('#pwaEvmSendTo');
  if (toInput) {
    toInput.addEventListener('blur', () => _resolveRecipient(toInput.value.trim()));
    toInput.addEventListener('change', () => _resolveRecipient(toInput.value.trim()));
  }

  overlay.querySelector('#pwaEvmGasBtn').addEventListener('click', async () => {
    const gasEl = overlay.querySelector('#pwaEvmGasEst');
    if (gasEl) gasEl.textContent = 'Estimating…';
    const toAddr = (overlay.querySelector('#pwaEvmSendTo')?.value || '').trim();
    const amt = parseFloat(overlay.querySelector('#pwaEvmSendAmt')?.value || '0');
    if (!toAddr || !amt) { if (gasEl) gasEl.textContent = 'Enter recipient and amount first.'; return; }
    try {
      const tokenCfg = (_EVM_TOKENS[network] || {})[tokenSym];
      const [gasPriceHex, nonceHex] = await Promise.all([
        _pwaEvmRpc(network, 'eth_gasPrice', []),
        _pwaEvmRpc(network, 'eth_getTransactionCount', [evmAddr, 'pending']),
      ]);
      const gasPrice = BigInt(gasPriceHex);
      const nonce = parseInt(nonceHex, 16);
      let gasLimit = 21000n;
      if (tokenCfg) {
        const data = _pwaEncodeErc20Transfer(toAddr, amt, tokenCfg.decimals);
        try {
          const gasHex = await _pwaEvmRpc(network, 'eth_estimateGas', [{from:evmAddr, to:tokenCfg.contract, data, value:'0x0'}]);
          gasLimit = BigInt(gasHex) * 12n / 10n;
        } catch { gasLimit = 80000n; }
      }
      const nativeSym2 = {ethereum:'ETH',bnb:'BNB',arbitrum:'ETH',base:'ETH'}[network] || 'ETH';
      const feeEth = Number(gasPrice * gasLimit) / 1e18;
      if (gasEl) gasEl.textContent = `Gas fee ≈ ${feeEth.toFixed(6)} ${nativeSym2} · Nonce: ${nonce}`;
      overlay.dataset.gasPrice = gasPrice.toString();
      overlay.dataset.gasLimit = gasLimit.toString();
      overlay.dataset.nonce = nonce;
    } catch (err) {
      if (gasEl) gasEl.textContent = `Gas estimate failed: ${err.message}`;
    }
  });

  overlay.querySelector('#pwaEvmSendConfirmBtn').addEventListener('click', async () => {
    const resultEl = overlay.querySelector('#pwaEvmSendResult');
    const toAddr = (overlay.querySelector('#pwaEvmSendTo')?.value || '').trim();
    const amt = parseFloat(overlay.querySelector('#pwaEvmSendAmt')?.value || '0');
    if (!toAddr) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Enter a recipient address.</span>'; return; }
    if (!amt || amt <= 0) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Enter a valid amount.</span>'; return; }

    // Resolve recipient if not yet resolved
    if (!_recipientResolved) await _resolveRecipient(toAddr);

    // ── Internal Thronos transfer ─────────────────────────────────────────
    if (_recipientResolved?.settlement_mode === 'internal') {
      const fromThr = window.walletSession?.getAddress?.() || '';
      if (!fromThr) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Cannot resolve your Thronos address — unlock wallet first.</span>'; return; }

      const ws = window.walletSession;
      const legacySecret = (overlay.querySelector('#pwaIntAuthSecret')?.value || '').trim();
      const legacyVisible = (overlay.querySelector('#pwaIntLegacyRow')?.style.display !== 'none') && legacySecret;
      const canSign = ws && !ws.isLocked() && ws.hasRuntimeSigningMaterial();

      if (!canSign && !legacyVisible) {
        if (ws && ws.isBound() && ws.isLocked()) {
          if (resultEl) resultEl.innerHTML = '<span style="color:#fa8">Wallet is locked. Unlock with PIN or use legacy authorization.</span>'; return;
        }
        if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Provide authorization to proceed.</span>'; return;
      }

      if (resultEl) resultEl.innerHTML = '<span style="color:#8af">Processing internal transfer…</span>';

      const assetStr  = (tokenSym || sendSym).toUpperCase();
      const chainNorm = { bnb: 'bsc', ethereum: 'eth' }[network] || network;

      let postBody;
      if (canSign) {
        // Signed intent path (primary)
        const nonce = crypto.randomUUID ? crypto.randomUUID() : (Math.random().toString(36).slice(2) + Date.now());
        const intent = {
          type: 'thronos_internal_transfer',
          version: '1',
          from_thr: fromThr,
          recipient: toAddr,
          asset: assetStr,
          asset_origin_chain: chainNorm,
          amount: String(amt),
          fee_asset: 'THR',
          nonce: String(nonce),
          created_at: new Date().toISOString(),
        };
        try {
          const { signature, public_key } = await ws.signInternalTransferIntent(intent);
          postBody = { intent, signature, public_key };
        } catch (signErr) {
          if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Signing failed: ${signErr.message}. Use legacy authorization below.</span>`;
          return;
        }
      } else {
        // Legacy fallback
        postBody = {
          from_thr: fromThr, recipient: toAddr,
          asset: assetStr, asset_origin_chain: chainNorm, amount: amt,
          auth_secret: legacySecret,
        };
      }

      try {
        const r = await fetch('/api/wallet/internal-transfer', {
          method: 'POST', headers: {'Content-Type':'application/json'},
          body: JSON.stringify(postBody),
        });
        const res = await r.json();
        if (res.ok) {
          if (resultEl) resultEl.innerHTML = `<span style="color:#6f8">✓ Internal transfer confirmed — ID: ${res.transfer_id}</span>`;
          setTimeout(() => overlay.remove(), 2500);
        } else {
          if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Transfer failed: ${res.error || 'unknown error'}</span>`;
        }
      } catch (e) {
        if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Transfer error: ${e.message}</span>`;
      }
      return;
    }

    // ── External chain send — original EVM signing flow ───────────────────
    // Re-run all guards at click time — wallet state may have changed since modal opened
    const guardCheck = await _pwaEvmSendGuard(network, evmAddr);
    if (!guardCheck.ok) {
      if (resultEl) resultEl.innerHTML = `<span style="color:#f88">${guardCheck.userMsg.replace(/\n/g,'<br>')}</span>`;
      return;
    }
    if (!toAddr.match(/^0x[0-9a-fA-F]{40}$/)) {
      if (resultEl) resultEl.innerHTML = '<span style="color:#f88">External sends require a 0x EVM address.</span>'; return;
    }
    const gasPrice = overlay.dataset.gasPrice ? BigInt(overlay.dataset.gasPrice) : null;
    const gasLimit = overlay.dataset.gasLimit ? BigInt(overlay.dataset.gasLimit) : null;
    const nonce    = overlay.dataset.nonce    ? parseInt(overlay.dataset.nonce)   : null;
    if (!gasPrice || !gasLimit || nonce === null) {
      if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Click "Estimate Gas" first.</span>'; return;
    }

    // ── Biometric/passkey confirmation before broadcast — REQUIRED ──────────
    const evmApproved = await requireTxApproval({
      action: 'External Send',
      address: _pwaSigningCtx?.address || '',
      lines: [
        { label: 'Amount', value: `${amt} ${tokenSym || sendSym}` },
        { label: 'To', value: toAddr },
        { label: 'Network', value: network },
      ],
    });
    if (!evmApproved) {
      if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Send cancelled — biometric approval required.</span>';
      return;
    }

    if (resultEl) resultEl.innerHTML = '<span style="color:#8af">Signing and broadcasting…</span>';
    try {
      const tokenCfg = (_EVM_TOKENS[network] || {})[tokenSym];
      let txHash;
      if (tokenCfg) {
        const data = _pwaEncodeErc20Transfer(toAddr, amt, tokenCfg.decimals);
        txHash = await _pwaEvmSignAndBroadcast({ network, from:evmAddr, to:tokenCfg.contract, value:0n, data, gasLimit, gasPrice, nonce });
      } else {
        const weiAmt = BigInt(Math.round(amt * 1e18));
        txHash = await _pwaEvmSignAndBroadcast({ network, from:evmAddr, to:toAddr, value:weiAmt, data:'0x', gasLimit, gasPrice, nonce });
      }
      if (resultEl) resultEl.innerHTML = `<span style="color:#56ff9a">✓ Broadcast! TX: <span style="font-family:monospace;font-size:9px;">${txHash}</span></span>`;
      // Record in normalized history (fire-and-forget)
      const thrAddr = _pwaSigningCtx?.address || '';
      if (thrAddr) {
        const chainNorm = {bnb:'bsc',base:'base',arbitrum:'arbitrum',ethereum:'eth'}[network] || network;
        fetch('/api/wallet/evm-tx/record', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({address:thrAddr, chain:chainNorm, asset:tokenSym||'', to:toAddr, amount:amt, tx_hash:txHash, status:'submitted', direction:'out'}),
        }).catch(() => {});
      }
    } catch (err) {
      if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Error: ${err.message}</span>`;
    }
  });
}

async function pwaOpenPoolDepositModal(network, evmAddr) {
  const existing = document.getElementById('pwaPoolDepositModal');
  if (existing) existing.remove();
  const poolId = _EVM_POOL_IDS[network];
  if (!poolId) { alert('No pool configured for this network.'); return; }

  const overlay = document.createElement('div');
  overlay.id = 'pwaPoolDepositModal';
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,0.88);z-index:10001;display:flex;align-items:center;justify-content:center;padding:16px;';
  overlay.innerHTML = `
  <div style="background:#0d1520;border:1px solid #004488;border-radius:12px;padding:20px;width:100%;max-width:420px;font-size:13px;">
    <div style="font-weight:700;color:#00c8ff;margin-bottom:4px;font-size:15px;">💧 Deposit to Pythia Pool</div>
    <div style="color:#888;font-size:10px;margin-bottom:8px;">Pool: <b>${escHtml(poolId)}</b> · Both sides required (AMM)</div>
    <div id="pwaPoolRatioArea" style="margin-bottom:10px;color:#8af;font-size:10px;">Loading pool ratio…</div>
    <div id="pwaPoolVaultArea" style="margin-bottom:12px;color:#aaa;font-size:11px;">Loading vault address…</div>
    <label style="color:#aaa;font-size:11px;" id="pwaPoolExtLabel">External amount (USDT)</label>
    <input id="pwaPoolDepositAmt" type="number" min="0" step="any" placeholder="0.00" style="width:100%;box-sizing:border-box;margin:4px 0 10px;padding:8px;background:#071220;border:1px solid #004488;border-radius:6px;color:#fff;font-size:13px;">
    <label style="color:#aaa;font-size:11px;">THR amount (auto-calculated from pool ratio)</label>
    <input id="pwaPoolDepositThrAmt" type="number" min="0" step="any" placeholder="0.00" readonly style="width:100%;box-sizing:border-box;margin:4px 0 10px;padding:8px;background:#0a0f18;border:1px solid #234;color:#aaa;font-size:13px;">
    <button id="pwaPoolBroadcastBtn" style="width:100%;padding:10px;background:rgba(0,200,255,0.16);border:1px solid #00c8ff;color:#00c8ff;border-radius:6px;cursor:pointer;font-size:13px;font-weight:700;">🔐 Add liquidity — biometric confirm</button>
    <button id="pwaPoolConfirmBtn" style="width:100%;margin-top:6px;padding:8px;background:none;border:1px solid #234;color:#78a;border-radius:6px;cursor:pointer;font-size:11px;">I sent externally — record intent only</button>
    <button id="pwaPoolCancelBtn" style="width:100%;margin-top:8px;padding:8px;background:none;border:1px solid #333;border-radius:6px;color:#666;font-size:11px;cursor:pointer;">Cancel</button>
    <div id="pwaPoolDepositResult" style="margin-top:10px;font-size:11px;min-height:14px;"></div>
    <div style="margin-top:12px;padding:8px;background:rgba(0,200,255,0.04);border:1px solid #002244;border-radius:6px;font-size:10px;color:#557799;">
      📌 Adding liquidity requires <b>both sides</b>: your external (USDT/USDC) plus proportional THR at the current pool ratio. The USDT/USDC is broadcast to the Pythia vault on-chain; the THR is debited internally on Thronos. LP shares appear after the on-chain watcher confirms.
    </div>
  </div>`;
  overlay.addEventListener('click', e => { if(e.target===overlay) overlay.remove(); });
  document.body.appendChild(overlay);

  overlay.querySelector('#pwaPoolCancelBtn').addEventListener('click', () => overlay.remove());

  // Fetch vault address + pool ratio (both sides required for AMM add-liq)
  let poolRatio = null;
  try {
    const r = await fetch(`/api/pools/tvl?pool_id=${encodeURIComponent(poolId)}`);
    const d = await r.json();
    const vaultEl = overlay.querySelector('#pwaPoolVaultArea');
    const ratioEl = overlay.querySelector('#pwaPoolRatioArea');
    const extLabelEl = overlay.querySelector('#pwaPoolExtLabel');
    const asset = {bnb:'USDT', base:'USDC'}[network] || 'tokens';
    if (extLabelEl) extLabelEl.textContent = `External amount (${asset})`;

    // Pool ratio for auto-calculating THR side
    const extRes = Number(d.external_reserve || 0);
    const thrRes = Number(d.thr_reserve || 0);
    if (extRes > 0 && thrRes > 0) {
      poolRatio = thrRes / extRes; // THR per 1 external
      overlay.dataset.poolRatio = String(poolRatio);
      if (ratioEl) ratioEl.textContent = `Current pool ratio: 1 ${asset} ↔ ${poolRatio.toFixed(4)} THR`;
    } else if (ratioEl) {
      // Empty pool → first depositor sets the ratio
      ratioEl.textContent = 'Pool is empty — first liquidity sets the ratio. Enter both amounts manually.';
      const thrInput = overlay.querySelector('#pwaPoolDepositThrAmt');
      if (thrInput) { thrInput.readOnly = false; thrInput.style.background = '#071220'; thrInput.style.color = '#fff'; thrInput.style.borderColor = '#004488'; }
    }

    if (vaultEl) {
      const vault = d.pool_vault || d.evm_bsc_address || d.evm_base_address || '';
      if (vault) {
        overlay.dataset.vaultAddr = vault;
        overlay.dataset.asset = asset.toUpperCase();
        vaultEl.innerHTML = `<div style="color:#aaa;">Send <b style="color:#56ff9a">${escHtml(asset)}</b> to Pythia vault:</div>`
          + `<div style="font-family:monospace;font-size:10px;background:#071220;padding:6px;border-radius:4px;margin-top:4px;color:#00c8ff;word-break:break-all;">${vault}</div>`
          + `<button id="pwaPoolCopyVault" style="margin-top:4px;padding:3px 10px;background:none;border:1px solid #004488;color:#8af;border-radius:3px;font-size:10px;cursor:pointer;">Copy address</button>`;
        overlay.querySelector('#pwaPoolCopyVault')?.addEventListener('click', async () => {
          try { await navigator.clipboard.writeText(vault); } catch {}
          const btn = overlay.querySelector('#pwaPoolCopyVault');
          if (btn) btn.textContent = '✓ Copied';
        });
      } else {
        vaultEl.textContent = 'Vault address not configured yet.';
      }
    }
  } catch {
    const vaultEl = overlay.querySelector('#pwaPoolVaultArea');
    if (vaultEl) vaultEl.textContent = 'Could not load vault address.';
  }

  // Auto-calculate THR amount as user types external amount
  overlay.querySelector('#pwaPoolDepositAmt')?.addEventListener('input', (e) => {
    const extAmt = parseFloat(e.target.value || '0');
    const ratio = parseFloat(overlay.dataset.poolRatio || '0');
    const thrInput = overlay.querySelector('#pwaPoolDepositThrAmt');
    if (ratio > 0 && extAmt > 0 && thrInput) {
      thrInput.value = (extAmt * ratio).toFixed(6);
    }
  });

  overlay.querySelector('#pwaPoolConfirmBtn').addEventListener('click', async () => {
    const resultEl = overlay.querySelector('#pwaPoolDepositResult');
    const amt = parseFloat(overlay.querySelector('#pwaPoolDepositAmt')?.value || '0');
    if (!amt || amt <= 0) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Enter a valid amount.</span>'; return; }
    const thrAddr = _pwaSigningCtx?.address || '';
    if (!thrAddr) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Wallet not connected.</span>'; return; }
    const asset = overlay.dataset.asset || ({bnb:'USDT', base:'USDC'}[network] || 'USDT');
    const vaultAddr = overlay.dataset.vaultAddr || '';
    if (resultEl) resultEl.innerHTML = '<span style="color:#8af">Recording deposit intent…</span>';
    try {
      // Intent only — no accounting change. Shares are credited only after
      // pool_deposit_watcher confirms the on-chain transfer.
      const r = await fetch('/api/wallet/pool-deposit-intent', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({address:thrAddr, pool_id:poolId, asset, amount:amt, vault_address:vaultAddr}),
      });
      const d = await r.json();
      if (d.ok) {
        if (resultEl) resultEl.innerHTML = `<span style="color:#56ff9a">✓ Deposit intent of ${amt} ${asset} registered (intent: ${d.intent_id}). Shares are credited only after the on-chain transfer is confirmed by the pool watcher.</span>`;
      } else {
        if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Error: ${d.error || 'intent_failed'}</span>`;
      }
    } catch (err) {
      if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Error: ${err.message}</span>`;
    }
  });

  // ── In-app broadcast path — sign & send from this wallet, biometric-gated ──
  overlay.querySelector('#pwaPoolBroadcastBtn').addEventListener('click', async () => {
    const resultEl = overlay.querySelector('#pwaPoolDepositResult');
    const amt = parseFloat(overlay.querySelector('#pwaPoolDepositAmt')?.value || '0');
    const thrAmt = parseFloat(overlay.querySelector('#pwaPoolDepositThrAmt')?.value || '0');
    if (!amt || amt <= 0) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Enter a valid external amount.</span>'; return; }
    if (!thrAmt || thrAmt <= 0) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">THR amount is required — AMM add-liquidity needs both sides.</span>'; return; }
    const thrAddr = _pwaSigningCtx?.address || '';
    if (!thrAddr) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Wallet not connected.</span>'; return; }
    const asset = overlay.dataset.asset || ({bnb:'USDT', base:'USDC'}[network] || 'USDT');
    const vaultAddr = overlay.dataset.vaultAddr || '';
    if (!vaultAddr) { if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Vault address not loaded — cannot broadcast.</span>'; return; }

    // Re-run send guard: ensure signer key matches displayed EVM address
    const guardCheck = await _pwaEvmSendGuard(network, evmAddr);
    if (!guardCheck.ok) {
      if (resultEl) resultEl.innerHTML = `<span style="color:#f88">${guardCheck.userMsg.replace(/\n/g,'<br>')}</span>`;
      return;
    }

    // ── Biometric / passkey confirmation — REQUIRED ──
    const poolApproved = await requireTxApproval({
      action: 'Pool Deposit',
      address: thrAddr,
      lines: [
        { label: 'External', value: `${amt} ${asset}` },
        { label: 'THR', value: String(thrAmt) },
        { label: 'Pool', value: poolId },
      ],
    });
    if (!poolApproved) {
      if (resultEl) resultEl.innerHTML = '<span style="color:#f88">Deposit cancelled — biometric approval required.</span>';
      return;
    }

    if (resultEl) resultEl.innerHTML = '<span style="color:#8af">Estimating gas…</span>';
    try {
      const tokenCfg = (_EVM_TOKENS[network] || {})[asset];
      if (!tokenCfg) { if (resultEl) resultEl.innerHTML = `<span style="color:#f88">No token config for ${asset} on ${network}.</span>`; return; }

      const [gasPriceHex, nonceHex] = await Promise.all([
        _pwaEvmRpc(network, 'eth_gasPrice', []),
        _pwaEvmRpc(network, 'eth_getTransactionCount', [evmAddr, 'pending']),
      ]);
      const gasPrice = BigInt(gasPriceHex);
      const nonceVal = parseInt(nonceHex, 16);
      const data = _pwaEncodeErc20Transfer(vaultAddr, amt, tokenCfg.decimals);
      let gasLimit = 80000n;
      try {
        const gasHex = await _pwaEvmRpc(network, 'eth_estimateGas', [{from:evmAddr, to:tokenCfg.contract, data, value:'0x0'}]);
        gasLimit = BigInt(gasHex) * 12n / 10n;
      } catch {}

      if (resultEl) resultEl.innerHTML = '<span style="color:#8af">Signing and broadcasting to vault…</span>';
      const txHash = await _pwaEvmSignAndBroadcast({ network, from:evmAddr, to:tokenCfg.contract, value:0n, data, gasLimit, gasPrice, nonce:nonceVal });
      if (resultEl) resultEl.innerHTML = `<span style="color:#56ff9a">✓ Broadcast! TX: <span style="font-family:monospace;font-size:9px;">${txHash}</span><br>Recording intent…</span>`;

      // Record intent with tx_hash so the pool_deposit_watcher can match this
      // event and credit LP shares to `thrAddr` once confirmed on-chain.
      try {
        const chainNorm = {bnb:'bsc',base:'base',arbitrum:'arbitrum',ethereum:'eth'}[network] || network;
        const r = await fetch('/api/wallet/pool-deposit-intent', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({
            address: thrAddr, pool_id: poolId, asset, amount: amt,
            vault_address: vaultAddr, tx_hash: txHash, sender_address: evmAddr,
          }),
        });
        const d = await r.json().catch(() => ({}));
        if (d.ok) {
          if (resultEl) resultEl.innerHTML = `<span style="color:#56ff9a">✓ Deposit broadcast + intent recorded (${d.intent_id}). LP shares will appear once the on-chain watcher confirms.</span>`;
        }
      } catch {}

      // Also register in normalized wallet history (fire-and-forget)
      try {
        const chainNorm = {bnb:'bsc',base:'base',arbitrum:'arbitrum',ethereum:'eth'}[network] || network;
        fetch('/api/wallet/evm-tx/record', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({address:thrAddr, chain:chainNorm, asset, to:vaultAddr, amount:amt, tx_hash:txHash, status:'submitted', direction:'out'}),
        }).catch(() => {});
      } catch {}

      // ── THR side (internal debit) — submit proportional THR deposit ──
      // Real AMM: LP requires BOTH sides. USDT/USDC broadcast to vault above,
      // THR debited from user's Thronos balance and credited to pool thr_reserve.
      try {
        if (resultEl) resultEl.innerHTML = `<span style="color:#8af">Debiting proportional THR (${thrAmt})…</span>`;
        const r = await fetch('/api/pools/deposit', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ address: thrAddr, pool_id: poolId, side: 'internal', asset: 'THR', amount: thrAmt }),
        });
        const d = await r.json().catch(() => ({}));
        if (r.ok && d.ok) {
          if (resultEl) resultEl.innerHTML = `<span style="color:#56ff9a">✓ Both sides submitted!<br>External: ${amt} ${asset} (tx ${txHash.slice(0,10)}…)<br>THR: ${thrAmt} debited internally.<br>LP shares appear once watcher confirms USDT on-chain.</span>`;
        } else if (d.error === 'insufficient_thr_balance') {
          if (resultEl) resultEl.innerHTML = `<span style="color:#fa8">USDT sent on-chain ✓ but THR debit failed: insufficient balance (${d.balance} < ${d.required}). Please deposit the missing THR side manually via internal transfer once your balance is topped up.</span>`;
        } else {
          if (resultEl) resultEl.innerHTML = `<span style="color:#fa8">USDT sent on-chain ✓ but THR side failed: ${d.error || d.message || 'unknown'}. Retry the THR deposit manually.</span>`;
        }
      } catch (err) {
        if (resultEl) resultEl.innerHTML = `<span style="color:#fa8">USDT sent on-chain ✓ but THR side error: ${err.message}</span>`;
      }
    } catch (err) {
      if (resultEl) resultEl.innerHTML = `<span style="color:#f88">Error: ${err.message}</span>`;
    }
  });
}

// ─── Boot ─────────────────────────────────────────────────────────────────────

async function boot() {
  if ('serviceWorker' in navigator) {
    const reg = await navigator.serviceWorker.register('/wallet-pwa/sw.js', { scope: '/wallet-pwa/' }).catch(() => null);
    if (reg) {
      reg.addEventListener('updatefound', () => {
        const nw = reg.installing;
        if (!nw) return;
        nw.addEventListener('statechange', () => {
          if (nw.state === 'activated' && navigator.serviceWorker.controller) {
            _showUpdateToast();
          }
        });
      });
      // Check for SW updates now and every 10 minutes
      reg.update().catch(() => {});
      setInterval(() => reg.update().catch(() => {}), 10 * 60 * 1000);
      // Installed mobile PWAs suspend timers in the background. Check again
      // when the wallet is brought to the foreground.
      document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') reg.update().catch(() => {});
      });
    }
    navigator.serviceWorker.addEventListener('controllerchange', () => {
      if (document.visibilityState === 'visible') _showUpdateToast();
    });
  }
  injectExtraStyles();

  const accs = getAccounts();
  if (!accs.length) { showImport(); return; }

  const active = getActiveAddr() || accs[0].address;
  setActiveAddr(active);
  await showUnlock();
}

// Expose functions referenced by inline onclick="" HTML attributes — those
// attributes execute in the global scope, but this file is loaded as an ES
// module, so top-level function declarations are NOT added to `window` by
// default. Without this, clicking these buttons throws a silent
// "X is not defined" ReferenceError and appears to do nothing.
window.showBridge = showBridge;
window.showSwap = showSwap;
window.showAddLiquidity = showAddLiquidity;
window._approveWcRequest = _approveWcRequest;
window._rejectWcRequest = _rejectWcRequest;
window.buyNFT = buyNFT;
window.pwaOpenEvmAssetActions = pwaOpenEvmAssetActions;
window.pwaOpenEvmSendModal = pwaOpenEvmSendModal;
window.pwaOpenPoolDepositModal = pwaOpenPoolDepositModal;
window.showFaceIdSetup = showFaceIdSetup;
window.showPools = typeof showPools === 'function' ? showPools : () => {};

// ─── 3FA Push Notification Registration & Approval Handling ─────────────────

const VAPID_PUBLIC_KEY = localStorage.getItem('thr_vapid_public') || '';

async function register3FADevice() {
  const addr = getActiveAddr();
  if (!addr || !('serviceWorker' in navigator) || !('PushManager' in window)) return;

  try {
    const reg = await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    if (!sub && VAPID_PUBLIC_KEY) {
      const key = Uint8Array.from(atob(VAPID_PUBLIC_KEY.replace(/-/g,'+').replace(/_/g,'/')), c => c.charCodeAt(0));
      sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    }
    if (!sub) return;

    const deviceId = localStorage.getItem('thr_device_id') || crypto.randomUUID();
    localStorage.setItem('thr_device_id', deviceId);

    const biometric = !!(navigator.credentials && navigator.credentials.create);

    await fetch('/api/3fa/device/register', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({
        wallet: addr,
        device_id: deviceId,
        device_name: navigator.userAgent.slice(0, 60),
        push_subscription: sub.toJSON(),
        biometric_capable: biometric,
      }),
    });
  } catch (_) { /* silent — 3FA registration is optional */ }
}

async function handle3FAApproval(approvalId, action) {
  const addr = getActiveAddr();
  const deviceId = localStorage.getItem('thr_device_id') || '';
  if (!addr || !deviceId) return;

  if (action === 'deny') {
    const resp = await fetch('/api/3fa/approval/deny', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ approval_id: approvalId, device_id: deviceId }),
    });
    return resp.json();
  }

  const approved = await requireTxApproval({
    action: '3FA Approval',
    address: addr,
    lines: [{ label: 'Approval ID', value: approvalId }],
  });
  if (!approved) return { ok: false, error: 'biometric_denied' };

  const resp = await fetch('/api/3fa/approval/approve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify({ approval_id: approvalId, device_id: deviceId }),
  });
  return resp.json();
}

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('message', async (e) => {
    if (e.data && e.data.type === '3fa_action') {
      const { approval_id, user_action } = e.data;
      if (user_action === 'approve' || user_action === 'deny') {
        await handle3FAApproval(approval_id, user_action);
      } else {
        const details = e.data.details || {};
        const tfaLines = [];
        if (details.action) tfaLines.push({ label: 'Action', value: details.action });
        if (details.amount) tfaLines.push({ label: 'Amount', value: `${details.amount} THR` });
        if (details.to) tfaLines.push({ label: 'To', value: details.to });
        tfaLines.push({ label: 'Approval ID', value: approval_id });

        const approved = await requireTxApproval({
          action: details.action || 'Transaction',
          lines: tfaLines,
        });
        await handle3FAApproval(approval_id, approved ? 'approve' : 'deny');
      }
    }
  });

  const params = new URLSearchParams(location.search);
  const tfa3 = params.get('3fa');
  const tfaAction = params.get('action');
  if (tfa3) {
    setTimeout(() => handle3FAApproval(tfa3, tfaAction || 'open'), 500);
  }
}

window.register3FADevice = register3FADevice;
window.handle3FAApproval = handle3FAApproval;

boot();
