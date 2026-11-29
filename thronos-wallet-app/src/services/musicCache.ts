import AsyncStorage from '@react-native-async-storage/async-storage';
import * as FileSystem from 'expo-file-system';
import { gcm } from '@noble/ciphers/aes';
import { sha256 } from '@noble/hashes/sha256';
import { utf8ToBytes, bytesToHex } from '@noble/ciphers/utils';
import { getAuthSecret, getMnemonic, getPrivateKey } from './wallet';

const CACHE_VERSION = 1;
const CACHE_ROOT_NAME = 'thronos-music-cache-v1/';
const PLAYBACK_ROOT_NAME = 'thronos-music-playback-v1/';
const INDEX_PREFIX = 'thronos_music_cache_index_v1:';
const MAX_AUDIO_BYTES = 50 * 1024 * 1024;
const BASE64_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

export interface MusicCacheTrack {
  id: string;
  title: string;
  artist_name?: string;
  artist_address?: string;
  genre?: string;
  description?: string;
  audio_url?: string;
  cover_url?: string;
  play_count?: number;
  tips_total?: number;
  uploaded_at?: string;
  published?: boolean;
}

export interface MusicCacheRecord {
  version: typeof CACHE_VERSION;
  track: MusicCacheTrack;
  source_url: string;
  cache_uri: string;
  nonce: string;
  extension: string;
  content_type?: string;
  byte_length: number;
  updated_at: number;
}

type CacheIndex = Record<string, MusicCacheRecord>;

let playbackNonce = 0;

function requireDirectory(value: string | null, name: string): string {
  if (!value) throw new Error(`${name}_unavailable`);
  return value;
}

function cacheRoot(): string {
  return `${requireDirectory(FileSystem.documentDirectory, 'document_directory')}${CACHE_ROOT_NAME}`;
}

function playbackRoot(): string {
  return `${requireDirectory(FileSystem.cacheDirectory || FileSystem.documentDirectory, 'cache_directory')}${PLAYBACK_ROOT_NAME}`;
}

function indexKey(address: string): string {
  return `${INDEX_PREFIX}${address.trim().toUpperCase()}`;
}

function stableId(value: string): string {
  return bytesToHex(sha256(utf8ToBytes(value))).slice(0, 48);
}

function extensionFromUrl(url: string): string {
  const path = url.split('?')[0].split('#')[0];
  const match = path.match(/\.([a-z0-9]{2,5})$/i);
  const extension = match?.[1]?.toLowerCase();
  return extension && /^[a-z0-9]+$/.test(extension) ? extension : 'audio';
}

function bytesToBase64(bytes: Uint8Array): string {
  let output = '';
  for (let i = 0; i < bytes.length; i += 3) {
    const a = bytes[i];
    const b = i + 1 < bytes.length ? bytes[i + 1] : 0;
    const c = i + 2 < bytes.length ? bytes[i + 2] : 0;
    const combined = (a << 16) | (b << 8) | c;
    output += BASE64_ALPHABET[(combined >> 18) & 63];
    output += BASE64_ALPHABET[(combined >> 12) & 63];
    output += i + 1 < bytes.length ? BASE64_ALPHABET[(combined >> 6) & 63] : '=';
    output += i + 2 < bytes.length ? BASE64_ALPHABET[combined & 63] : '=';
  }
  return output;
}

function base64ToBytes(value: string): Uint8Array {
  const normalized = value.replace(/\s/g, '');
  if (!normalized || normalized.length % 4 !== 0 || /[^A-Za-z0-9+/=]/.test(normalized)) {
    throw new Error('invalid_base64');
  }
  const padding = normalized.endsWith('==') ? 2 : normalized.endsWith('=') ? 1 : 0;
  const output = new Uint8Array((normalized.length / 4) * 3 - padding);
  let outputIndex = 0;
  for (let i = 0; i < normalized.length; i += 4) {
    const a = BASE64_ALPHABET.indexOf(normalized[i]);
    const b = BASE64_ALPHABET.indexOf(normalized[i + 1]);
    const c = normalized[i + 2] === '=' ? 0 : BASE64_ALPHABET.indexOf(normalized[i + 2]);
    const d = normalized[i + 3] === '=' ? 0 : BASE64_ALPHABET.indexOf(normalized[i + 3]);
    if (a < 0 || b < 0 || c < 0 || d < 0) throw new Error('invalid_base64');
    const combined = (a << 18) | (b << 12) | (c << 6) | d;
    if (outputIndex < output.length) output[outputIndex++] = (combined >> 16) & 255;
    if (outputIndex < output.length) output[outputIndex++] = (combined >> 8) & 255;
    if (outputIndex < output.length) output[outputIndex++] = combined & 255;
  }
  return output;
}

function hexToBytes(value: string): Uint8Array {
  if (!/^[0-9a-f]+$/i.test(value) || value.length % 2 !== 0) {
    throw new Error('invalid_hex');
  }
  const output = new Uint8Array(value.length / 2);
  for (let i = 0; i < output.length; i += 1) {
    output[i] = parseInt(value.slice(i * 2, i * 2 + 2), 16);
  }
  return output;
}

async function ensureDirectories(): Promise<void> {
  await FileSystem.makeDirectoryAsync(cacheRoot(), { intermediates: true });
  await FileSystem.makeDirectoryAsync(playbackRoot(), { intermediates: true });
}

async function readIndex(address: string): Promise<CacheIndex> {
  const raw = await AsyncStorage.getItem(indexKey(address));
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return {};
    return parsed as CacheIndex;
  } catch {
    return {};
  }
}

async function writeIndex(address: string, index: CacheIndex): Promise<void> {
  await AsyncStorage.setItem(indexKey(address), JSON.stringify(index));
}

async function deriveCacheKey(address: string): Promise<Uint8Array> {
  const [privateKey, authSecret, mnemonic] = await Promise.all([
    getPrivateKey(),
    getAuthSecret(),
    getMnemonic(),
  ]);
  const secret = privateKey || authSecret || mnemonic;
  if (!secret) throw new Error('wallet_cache_key_unavailable');
  return sha256(utf8ToBytes(`thronos-music-cache-v${CACHE_VERSION}:${address.toUpperCase()}:${secret}`));
}

function associatedData(address: string, record: Pick<MusicCacheRecord, 'track' | 'source_url'>): Uint8Array {
  return utf8ToBytes(
    `thronos-music-cache-v${CACHE_VERSION}|${address.toUpperCase()}|${record.track.id}|${record.source_url}`,
  );
}

function createNonce(address: string, trackId: string, previousNonce?: string): Uint8Array {
  playbackNonce += 1;
  return sha256(utf8ToBytes(
    `thronos-music-cache-nonce-v${CACHE_VERSION}|${address.toUpperCase()}|${trackId}|${Date.now()}|${playbackNonce}|${previousNonce || ''}`,
  )).slice(0, 12);
}

async function fileExists(uri: string): Promise<boolean> {
  try {
    const info = await FileSystem.getInfoAsync(uri);
    return Boolean(info.exists && !info.isDirectory);
  } catch {
    return false;
  }
}

export async function listCachedMusicTracks(address: string): Promise<MusicCacheRecord[]> {
  await ensureDirectories();
  const index = await readIndex(address);
  const valid: MusicCacheRecord[] = [];
  let changed = false;
  for (const [trackId, record] of Object.entries(index)) {
    if (!record || record.version !== CACHE_VERSION || record.track?.id !== trackId || !(await fileExists(record.cache_uri))) {
      delete index[trackId];
      changed = true;
      continue;
    }
    valid.push(record);
  }
  if (changed) await writeIndex(address, index);
  return valid.sort((a, b) => b.updated_at - a.updated_at);
}

export async function cacheMusicTrack(params: {
  address: string;
  track: MusicCacheTrack;
  sourceUrl: string;
}): Promise<MusicCacheRecord> {
  if (!params.track.id || !params.sourceUrl) throw new Error('music_cache_source_missing');
  await ensureDirectories();

  const index = await readIndex(params.address);
  const previous = index[params.track.id];
  const temporaryDownload = `${playbackRoot()}download-${stableId(`${params.address}:${params.track.id}:${Date.now()}`)}`;
  const cacheUri = `${cacheRoot()}${stableId(`${params.address}:${params.track.id}`)}.enc`;
  const recordBase = {
    track: params.track,
    source_url: params.sourceUrl,
  };

  try {
    const download = await FileSystem.downloadAsync(params.sourceUrl, temporaryDownload, {
      headers: { Accept: 'audio/*' },
    });
    if (download.status < 200 || download.status >= 300) {
      throw new Error(`music_cache_download_http_${download.status}`);
    }

    const info = await FileSystem.getInfoAsync(download.uri, { size: true });
    const byteLength = info.exists && 'size' in info && typeof info.size === 'number' ? info.size : 0;
    if (byteLength < 1) throw new Error('music_cache_empty_download');
    if (byteLength > MAX_AUDIO_BYTES) throw new Error('music_cache_file_too_large');

    const downloadedBase64 = await FileSystem.readAsStringAsync(download.uri, {
      encoding: FileSystem.EncodingType.Base64,
    });
    const clearBytes = base64ToBytes(downloadedBase64);
    if (!clearBytes.length) throw new Error('music_cache_empty_download');

    const key = await deriveCacheKey(params.address);
    const nonce = createNonce(params.address, params.track.id, previous?.nonce);
    const cipherBytes = gcm(key, nonce, associatedData(params.address, recordBase)).encrypt(clearBytes);
    const record: MusicCacheRecord = {
      version: CACHE_VERSION,
      ...recordBase,
      cache_uri: cacheUri,
      nonce: bytesToHex(nonce),
      extension: extensionFromUrl(params.sourceUrl),
      content_type: download.headers?.['Content-Type'] || download.headers?.['content-type'],
      byte_length: clearBytes.length,
      updated_at: Date.now(),
    };

    await FileSystem.writeAsStringAsync(cacheUri, bytesToBase64(cipherBytes), {
      encoding: FileSystem.EncodingType.UTF8,
    });
    index[params.track.id] = record;
    try {
      await writeIndex(params.address, index);
    } catch (error) {
      await FileSystem.deleteAsync(cacheUri, { idempotent: true }).catch(() => {});
      throw error;
    }
    return record;
  } finally {
    await FileSystem.deleteAsync(temporaryDownload, { idempotent: true }).catch(() => {});
  }
}

export async function removeCachedMusicTrack(address: string, trackId: string): Promise<void> {
  const index = await readIndex(address);
  const record = index[trackId];
  if (record?.cache_uri) await FileSystem.deleteAsync(record.cache_uri, { idempotent: true }).catch(() => {});
  delete index[trackId];
  await writeIndex(address, index);
}

export async function getPlayableMusicUri(address: string, trackId: string): Promise<string | null> {
  const index = await readIndex(address);
  const record = index[trackId];
  if (!record || record.version !== CACHE_VERSION || !(await fileExists(record.cache_uri))) return null;

  const encryptedBase64 = await FileSystem.readAsStringAsync(record.cache_uri, {
    encoding: FileSystem.EncodingType.UTF8,
  });
  const encryptedBytes = base64ToBytes(encryptedBase64);
  const key = await deriveCacheKey(address);
  const clearBytes = gcm(key, hexToBytes(record.nonce), associatedData(address, record)).decrypt(encryptedBytes);
  const uri = `${playbackRoot()}play-${stableId(`${address}:${trackId}:${Date.now()}:${playbackNonce += 1}`)}.${record.extension}`;
  await FileSystem.writeAsStringAsync(uri, bytesToBase64(clearBytes), {
    encoding: FileSystem.EncodingType.Base64,
  });
  return uri;
}

export async function releasePlayableMusicUri(uri: string | null | undefined): Promise<void> {
  if (!uri) return;
  await FileSystem.deleteAsync(uri, { idempotent: true }).catch(() => {});
}

export async function cleanupPlayableMusicUris(): Promise<void> {
  const root = playbackRoot();
  await FileSystem.makeDirectoryAsync(root, { intermediates: true });
  const names = await FileSystem.readDirectoryAsync(root).catch(() => [] as string[]);
  await Promise.all(names
    .filter((name) => name.startsWith('play-'))
    .map((name) => FileSystem.deleteAsync(`${root}${name}`, { idempotent: true }).catch(() => {})));
}

export const MUSIC_CACHE_MAX_BYTES = MAX_AUDIO_BYTES;

export const __musicCacheTestables = {
  bytesToBase64,
  base64ToBytes,
  hexToBytes,
  extensionFromUrl,
  stableId,
};
