import { secp256k1 } from '@noble/curves/secp256k1';
import { bytesToHex, hexToBytes } from '@noble/hashes/utils';

const byId = (id) => document.getElementById(id);
const result = byId('result');
const encoder = new TextEncoder();
const BACKUP_CONTEXT = encoder.encode('thronos-legacy-testnet-pilot/wallet-backup/v1');
let policy;
let activeWallet;
let activeInvite;

function fromB64(value) {
  return Uint8Array.from(atob(value.replaceAll('-', '+').replaceAll('_', '/')), (x) => x.charCodeAt(0));
}

function toB64(buffer) {
  return btoa(String.fromCharCode(...new Uint8Array(buffer))).replaceAll('+', '-')
    .replaceAll('/', '_').replace(/=+$/, '');
}

function credentialJson(credential) {
  if (typeof credential.toJSON === 'function') return credential.toJSON();
  const response = credential.response;
  const fields = ['clientDataJSON', 'attestationObject', 'authenticatorData', 'signature', 'userHandle'];
  const encoded = Object.fromEntries(fields.filter((key) => response[key])
    .map((key) => [key, toB64(response[key])]));
  return { id: credential.id, rawId: toB64(credential.rawId), type: credential.type,
    response: encoded, clientExtensionResults: credential.getClientExtensionResults() };
}

function optionsFromJson(options) {
  options.challenge = fromB64(options.challenge);
  if (options.user) options.user.id = fromB64(options.user.id);
  for (const list of [options.allowCredentials, options.excludeCredentials]) {
    for (const item of list ?? []) item.id = fromB64(item.id);
  }
  return options;
}

async function api(path, { invite, data } = {}) {
  const headers = {};
  if (invite) headers.Authorization = 'Bearer ' + invite;
  if (data !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch('/api/' + path, {
    method: data === undefined ? 'GET' : 'POST',
    headers, body: data === undefined ? undefined : JSON.stringify(data),
  });
  const reply = await response.json();
  if (!response.ok) throw new Error(reply.error ?? 'request_failed');
  return reply;
}

function formatThr(microunits) {
  return new Intl.NumberFormat('el-GR', {maximumFractionDigits: 6}).format(microunits / 1e6) + ' THR test';
}

async function refresh() {
  const status = await api('policy');
  policy = status.policy;
  const items = {
    'Κατάσταση': {draft: 'Προσχέδιο', active: 'Ενεργή', frozen: 'Σε αναστολή'}[status.state],
    'Βεβαίωση': status.notary_approved ? 'Επαληθευμένη' : 'Εκκρεμεί',
    'Μερίδια': '60% / 40%',
    'Τέλη ενεργοποίησης': policy.activation_fees.BTC_TEST_SAT + ' test sat + ' +
      formatThr(policy.activation_fees.THR_TEST),
  };
  byId('policy').replaceChildren(...Object.entries(items).flatMap(([label, value]) => {
    const term = document.createElement('dt');
    const desc = document.createElement('dd');
    term.textContent = label;
    desc.textContent = value;
    return [term, desc];
  }));
  byId('pledge-label').textContent =
    'Αποδέχομαι δέσμευση ' + formatThr(policy.wallet_pledge_microunits) + ' από το δικό μου μερίδιο.';
}

async function backupKey(password, salt) {
  if (password.length < 12) throw new Error('Χρειάζονται τουλάχιστον 12 χαρακτήρες για το αντίγραφο.');
  const material = await crypto.subtle.importKey('raw', encoder.encode(password), 'PBKDF2', false, ['deriveKey']);
  return crypto.subtle.deriveKey({name: 'PBKDF2', salt, iterations: 600_000, hash: 'SHA-256'},
    material, {name: 'AES-GCM', length: 256}, false, ['encrypt', 'decrypt']);
}

async function walletFor(invite) {
  if (activeInvite === invite && activeWallet) return activeWallet;
  activeWallet?.fill(0);
  activeWallet = undefined;
  activeInvite = invite;
  const password = byId('password').value;
  const backup = byId('restore').files[0];
  if (backup) {
    if (backup.size > 4096) throw new Error('Μη έγκυρο αντίγραφο wallet.');
    const stored = JSON.parse(await backup.text());
    if (stored.format !== 'thronos-legacy-test-wallet-v1') throw new Error('Λάθος μορφή αντιγράφου.');
    const salt = fromB64(stored.salt);
    const iv = fromB64(stored.iv);
    const ciphertext = fromB64(stored.data);
    if (salt.length !== 16 || iv.length !== 12 || ciphertext.length !== 48) throw new Error('Λάθος μέγεθος αντιγράφου.');
    const key = await backupKey(password, salt);
    const decrypted = new Uint8Array(await crypto.subtle.decrypt(
      {name: 'AES-GCM', iv, additionalData: BACKUP_CONTEXT}, key, ciphertext));
    if (!secp256k1.utils.isValidPrivateKey(decrypted)) throw new Error('Μη έγκυρο δοκιμαστικό κλειδί.');
    activeWallet = decrypted;
    return activeWallet;
  }
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const key = await backupKey(password, salt);
  const secret = secp256k1.utils.randomPrivateKey();
  const encrypted = await crypto.subtle.encrypt({name: 'AES-GCM', iv, additionalData: BACKUP_CONTEXT}, key, secret);
  const blob = new Blob([JSON.stringify({format: 'thronos-legacy-test-wallet-v1',
    salt: toB64(salt), iv: toB64(iv), data: toB64(encrypted)})], {type: 'application/json'});
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = 'thronos-test-wallet-backup.json';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
  activeWallet = secret;
  return secret;
}

function binder(id, action) {
  byId(id).addEventListener('click', async () => {
    const buttons = [...document.querySelectorAll('button')];
    buttons.forEach((button) => { button.disabled = true; });
    result.textContent = 'Ο έλεγχος εκτελείται…';
    try {
      const reply = await action();
      result.textContent = JSON.stringify(reply, null, 2);
    } catch (error) {
      result.textContent = error.message;
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  });
}

binder('activate', async () => {
  const reply = await api('activate', {invite: byId('owner').value.trim(),
    data: {accept_test_fees: policy.activation_fees}});
  await refresh();
  return reply;
});

binder('approve', async () => {
  const file = byId('attestation').files[0];
  if (!file || file.size > 16000) throw new Error('Επίλεξε το δοκιμαστικό αρχείο βεβαίωσης.');
  const reply = await api('attest', {data: JSON.parse(await file.text())});
  await refresh();
  return reply;
});

binder('register', async () => {
  if (!window.isSecureContext || !window.PublicKeyCredential) throw new Error('Το WebAuthn χρειάζεται HTTPS ή localhost.');
  const invite = byId('heir').value.trim();
  const session = await api('register/options', {invite, data: {}});
  const credential = await navigator.credentials.create({publicKey: optionsFromJson(session.options)});
  return api('register/finish', {invite, data: {challenge_id: session.challenge_id,
    credential: credentialJson(credential)}});
});

binder('receipt', () => api('me', {invite: byId('heir').value.trim()}));

binder('claim', async () => {
  if (!window.isSecureContext || !window.PublicKeyCredential) throw new Error('Το WebAuthn χρειάζεται HTTPS ή localhost.');
  if (!byId('consent').checked) throw new Error('Επιβεβαίωσε τη δέσμευση από το μερίδιό σου.');
  const invite = byId('heir').value.trim();
  const me = await api('me', {invite});
  if (me.claim) return {receipt: me.claim, existing: true};
  if (!me.registered) throw new Error('Καταχώρισε πρώτα το δικό σου passkey.');
  await refresh();
  const privateKey = await walletFor(invite);
  const public_key = bytesToHex(secp256k1.getPublicKey(privateKey, true));
  const session = await api('claim/options', {invite,
    data: {public_key, accept_pledge: policy.wallet_pledge_microunits}});
  if (session.receipt) return session;
  const credential = await navigator.credentials.get({publicKey: optionsFromJson(session.options)});
  const wallet_signature = secp256k1.sign(hexToBytes(session.wallet_digest), privateKey, {lowS: true}).toCompactHex();
  return api('claim/finish', {invite, data: {challenge_id: session.challenge_id,
    credential: credentialJson(credential), public_key, wallet_signature}});
});

refresh().catch((error) => { result.textContent = error.message; });
