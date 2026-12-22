import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const cacheSource = fs.readFileSync(
  path.join(repo, 'thronos-wallet-app/src/services/musicCache.ts'),
  'utf8',
);
const musicSource = fs.readFileSync(
  path.join(repo, 'thronos-wallet-app/src/screens/MusicScreen.tsx'),
  'utf8',
);
const packageJson = JSON.parse(fs.readFileSync(
  path.join(repo, 'thronos-wallet-app/package.json'),
  'utf8',
));
const packageLock = JSON.parse(fs.readFileSync(
  path.join(repo, 'thronos-wallet-app/package-lock.json'),
  'utf8',
));

const requiredCacheFragments = [
  "from '@noble/ciphers/aes'",
  'gcm(key, nonce, associatedData',
  'FileSystem.downloadAsync',
  'FileSystem.EncodingType.Base64',
  'FileSystem.EncodingType.UTF8',
  'getPrivateKey',
  'getAuthSecret',
  'getMnemonic',
  'associatedData',
  'removeCachedMusicTrack',
  'cleanupPlayableMusicUris',
  'MUSIC_CACHE_MAX_BYTES',
];
for (const fragment of requiredCacheFragments) {
  assert.ok(cacheSource.includes(fragment), `music cache must include ${fragment}`);
}

assert.match(cacheSource, /cacheRoot\(\).*documentDirectory/s);
assert.match(cacheSource, /playbackRoot\(\).*cacheDirectory/s);
assert.match(cacheSource, /name\.startsWith\('play-'\)/);
assert.match(cacheSource, /record\.nonce/);
assert.match(cacheSource, /hexToBytes/);
assert.match(cacheSource, /music_cache_file_too_large/);

const requiredScreenFragments = [
  "from '../services/musicCache'",
  'listCachedMusicTracks(wallet.address)',
  'cacheMusicTrack({ address: wallet.address, track, sourceUrl })',
  'getPlayableMusicUri(wallet.address, track.id)',
  'removeCachedMusicTrack(wallet.address, track.id)',
  'Download for offline playback',
  'Saved tracks are encrypted on this device for offline playback.',
];
for (const fragment of requiredScreenFragments) {
  assert.ok(musicSource.includes(fragment), `MusicScreen must include ${fragment}`);
}

assert.equal(packageJson.dependencies['expo-file-system'], '~17.0.1');
assert.equal(packageLock.packages[''].dependencies['expo-file-system'], '~17.0.1');
assert.equal(packageLock.packages['node_modules/expo-file-system'].version, '17.0.1');

console.log('wallet music cache contract: PASS');
