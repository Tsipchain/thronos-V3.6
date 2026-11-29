import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const pwa = fs.readFileSync(path.join(repo, 'public/wallet-pwa/app.js'), 'utf8');
const sw = fs.readFileSync(path.join(repo, 'public/wallet-pwa/sw.js'), 'utf8');

for (const fragment of [
  "const MUSIC_CACHE_DB = 'thr-wallet-music-v1'",
  'indexedDB.open(MUSIC_CACHE_DB, 1)',
  "crypto.subtle.importKey('raw', raw, { name: 'AES-GCM' }",
  "crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: aad }",
  "crypto.subtle.decrypt(\n    { name: 'AES-GCM', iv: new Uint8Array(item.iv), additionalData: aad }",
  'music_offline_save',
  'music_offline_remove',
  '/api/music/offline/',
  'Download encrypted offline copy',
  'Encrypted on this device',
  'URL.createObjectURL(cachedAudio.blob)',
  'URL.revokeObjectURL(_musicObjectUrl)',
  "tabOffline",
]) {
  assert.ok(pwa.includes(fragment), `wallet PWA must include ${fragment}`);
}

assert.match(pwa, /MUSIC_CACHE_MAX_BYTES\s*=\s*50\s*\*\s*1024\s*\*\s*1024/);
assert.match(pwa, /Object\.keys\(signingPayload\)\.sort\(\)/);
assert.match(pwa, /signature_format:\s*'compact_secp256k1_hex'/);
assert.match(pwa, /fetch\(`\$\{API_WRITE\}\/api\/music\/playlists\/\$\{encodeURIComponent\(address\)\}`/);
assert.match(pwa, /_buildMusicSignedRequest\('music_playlist_create'/);

assert.ok(sw.includes("const CACHE = 'thr-wallet-pwa-v30'"));
assert.ok(sw.includes("if (url.pathname.startsWith('/media/')) return;"));
assert.ok(sw.includes('fetch(request)'));
assert.ok(sw.includes('caches.match(request)'));

console.log('wallet PWA music offline contract: PASS');
