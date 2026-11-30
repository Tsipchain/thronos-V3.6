// Thronos Wallet API Service
// Communicates with the Thronos blockchain backend
// Node 1 (master) primary, Node 2 (replica) fallback

import { CONFIG } from '../constants/config';

const BASE = CONFIG.API_URL;
const BASE_REPLICA = CONFIG.API_URL_REPLICA;

async function request<T = any>(endpoint: string, options?: RequestInit): Promise<T> {
  for (const baseUrl of [BASE, BASE_REPLICA]) {
    try {
      const url = `${baseUrl}${endpoint}`;
      const res = await fetch(url, {
        headers: { 'Content-Type': 'application/json', ...options?.headers },
        ...options,
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({ error: 'Request failed' }));
        throw new Error(err.error || `HTTP ${res.status}`);
      }
      return res.json();
    } catch (err) {
      if (baseUrl === BASE_REPLICA) throw err;
      continue;
    }
  }
  throw new Error('All nodes unreachable');
}

async function requestMultipart<T = any>(endpoint: string, body: FormData): Promise<T> {
  // Multipart upload is a master-only write. Never retry it against the
  // replica, otherwise a primary timeout could turn into an ambiguous write.
  const res = await fetch(`${BASE}${endpoint}`, {
    method: 'POST',
    // Do not set Content-Type here: fetch must add the multipart boundary.
    body,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: 'Request failed' }));
    throw new Error(err.error || `HTTP ${res.status}`);
  }
  return res.json();
}

async function requestPrimary<T = any>(endpoint: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${endpoint}`, {
    headers: { 'Content-Type': 'application/json', ...options?.headers },
    ...options,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: 'Request failed' }));
    throw new Error(err.error || `HTTP ${res.status}`);
  }
  return res.json();
}

// NOTE: Wallet creation is now purely client-side.
// No server-side wallet creation or secret transmission.

export async function getTokenBalances(
  address: string,
  showZero = true,
): Promise<{ address: string; tokens: TokenBalance[]; last_updated: string }> {
  return request(`/api/wallet/tokens/${address}?show_zero=${showZero}`);
}

export interface TokenBalance {
  symbol: string;
  name: string;
  balance: number;
  category?: string;
}

export interface SignedTxEnvelope {
  nonce: string | number;
  timestamp: number;
  from: string;
  to: string;
  amount: number;
  token?: string;
  fee?: number;
  signature: string;
  publicKey: string;
}

export async function sendTHRSigned(params: {
  signedTx: SignedTxEnvelope;
  speed?: 'fast' | 'slow';
}): Promise<{ success: boolean; txHash?: string; error?: string }> {
  return request('/api/v1/tx/send', {
    method: 'POST',
    body: JSON.stringify({ tx: params.signedTx, speed: params.speed || 'fast' }),
  });
}

export async function sendTokenSigned(params: {
  signedTx: SignedTxEnvelope;
}): Promise<{ success: boolean; txHash?: string; error?: string }> {
  return request('/api/v1/tx/send', {
    method: 'POST',
    body: JSON.stringify({ tx: params.signedTx }),
  });
}

export async function getTransactionHistory(address: string, limit = 50, category?: string): Promise<any> {
  const params = new URLSearchParams({ address, limit: String(limit) });
  if (category && category !== 'all') params.set('category', category);
  return request(`/api/wallet/history?${params}`);
}

/**
 * Alias-aware, cross-domain wallet history. Prefer this feed for the wallet UI
 * because it includes pledge, pool, bridge, and external-chain event metadata.
 */
export async function getNormalizedWalletHistory(address: string, limit = 500): Promise<any> {
  const params = new URLSearchParams({
    address,
    limit: String(Math.max(1, Math.min(500, limit))),
    category: 'all',
    domain: 'all',
    chain: 'all',
  });
  return request(`/api/wallet/history/normalized?${params}`);
}

export async function getTransactionsByCategory(address: string, category = 'all', limit = 50): Promise<{ transactions: any[] }> {
  return request(`/api/v1/address/${address}/history?category=${category}&limit=${limit}`);
}

export async function getChainTokens(): Promise<{ tokens: any[] }> {
  return request('/api/tokens/list');
}

export async function getNetworkStatus(): Promise<{ block_height: number; tps: number; peers: number; mempool: number; total_supply: number; chain_height: number; [key: string]: any }> {
  const [status, peersRes, liveRes] = await Promise.allSettled([
    request<any>('/api/v1/status'),
    request<any>('/api/peers/list').catch(() => ({ peers: [] })),
    request<any>('/api/network_stats').catch(() => ({})),
  ]);
  const statusData = status.status === 'fulfilled' ? status.value : {};
  const peersData = peersRes.status === 'fulfilled' ? peersRes.value : {};
  const liveData = liveRes.status === 'fulfilled' ? liveRes.value : {};
  return {
    ...statusData,
    block_height: statusData.chain_height || statusData.block_count || statusData.height || 0,
    tps: statusData.tps || liveData.tps || 0,
    peers: Array.isArray(peersData.peers) ? peersData.peers.length : (peersData.active_peers?.length ?? 0),
    mempool: statusData.mempool || 0,
    total_supply: statusData.total_supply || 0,
    chain_height: statusData.chain_height || 0,
  };
}

export async function getTokenPrices(): Promise<any> {
  return request('/api/token/prices');
}

export async function getPledgeInfo(address: string): Promise<{ pledged_amount: number; rewards: number; apr: number }> {
  return request(`/api/pledge/info/${address}`);
}

export async function pledgeTokensSigned(params: { signedTx: SignedTxEnvelope }): Promise<{ success: boolean; txHash?: string }> {
  return request('/api/pledge/stake', { method: 'POST', body: JSON.stringify({ tx: params.signedTx }) });
}

export async function getSwapQuote(from: string, to: string, amount: number): Promise<{ rate: number; amount_out: number; fee: number }> {
  const data = await request(`/api/swap/quote?token_in=${from}&token_out=${to}&amount_in=${amount}`);
  const amountOut = Number(data.amount_out) || 0;
  const fee = Number(data.fee) || 0;
  const rate = amount > 0 ? amountOut / amount : 0;
  return { rate, amount_out: amountOut, fee };
}

export async function executeSwapSigned(params: { signedTx: SignedTxEnvelope }): Promise<{ success: boolean; txHash?: string; error?: string }> {
  return request('/api/swap/execute', { method: 'POST', body: JSON.stringify({ tx: params.signedTx }) });
}

export async function verifySignature(message: string, signature: string, address: string): Promise<{ valid: boolean }> {
  return request('/api/wallet/verify', { method: 'POST', body: JSON.stringify({ message, signature, address }) });
}

export interface T2EBalance { balance: number; total_earned: number; multiplier: number; projects_completed: number; rank?: string; }
export interface T2EEarning { id: string; type: 'training' | 'rating' | 'contribution' | 'architect' | 'bonus'; amount: number; description: string; timestamp: string; }

export async function getT2EBalance(address: string): Promise<T2EBalance> {
  return request(`/api/t2e/balance/${address}`);
}

export async function getT2EHistory(address: string, limit = 20): Promise<{ earnings: T2EEarning[] }> {
  return request(`/api/architect_t2e_history/${address}?limit=${limit}`);
}

export interface MusicTrack { id: string; title: string; artist_name?: string; artist_address?: string; genre?: string; description?: string; audio_url?: string; cover_url?: string; play_count?: number; tips_total?: number; uploaded_at?: string; published?: boolean; }
export interface MusicPlaylist {
  id: string;
  name: string;
  title?: string;
  owner_address?: string;
  track_ids?: string[];
  track_count: number;
  total_duration?: number;
  created_at: string;
  updated_at?: string;
}
export type MusicWalletAction =
  | 'tip'
  | 'music_artist_profile'
  | 'music_upload'
  | 'music_playlist_create'
  | 'music_playlist_delete'
  | 'music_playlist_add'
  | 'music_playlist_remove'
  | 'music_offline_save'
  | 'music_offline_remove'
  | 'music_session_start'
  | 'music_session_end'
  | 'music_gps_telemetry'
  | 'music_clip_order'
  | 'music_clip_order_status';
export interface MusicArtistSignedRequest {
  canonical_v1_address: string;
  public_key: string;
  bound_key_address?: string | null;
  signature: string;
  signature_format: string;
  action: MusicWalletAction;
  timestamp: string;
  nonce: string;
}

export interface MusicArtistServicePlan {
  plan_id: string;
  service: string;
  billing_period: string;
  availability: string;
  price: { amount: number | null; currency: string; status: string; equivalent_value_quote_required?: boolean };
  payment_options?: Array<{
    asset: string;
    network: string;
    amount: number | null;
    settlement: string;
  }>;
  discounts?: { thc_clip_discount_percent?: number; thc_eligible_subscription_percent?: number };
  benefits?: string[];
  sponsorship?: string;
  entitlements: string[];
  description: string;
}

export interface MusicArtistServiceStatus {
  contract_version: number;
  billing_enabled: boolean;
  billing_status: string;
  profile: {
    visibility: string;
    access_status: string;
    upload_enabled: boolean;
    subscription_status: string;
    plan_id?: string | null;
    current_period_end?: string | null;
  };
  studio: {
    clip_production: string;
    promotion: string;
    event_nft_tickets: string;
    payment_gate: string;
    rig_dispatch: string;
    clip_orders_count: number;
    published_clips_count: number;
  };
}

export interface MusicClipOrderStatus {
  order_id: string;
  track_id: string;
  track_title?: string;
  title: string;
  billing_status: string;
  payment_status: string;
  quote_status: string;
  production_status: string;
  rig_dispatch: string;
  published: boolean;
  created_at?: string;
}

export async function getMusicArtistPlans(): Promise<{
  status: string;
  contract_version: number;
  billing_enabled: boolean;
  currency: string;
  plans: MusicArtistServicePlan[];
  message?: string;
}> {
  return request('/api/v1/music/artist/plans');
}

export async function getMusicArtistProfile(address: string): Promise<{
  status: string;
  artist?: { name?: string; bio?: string };
  tracks?: MusicTrack[];
  stats?: { total_tracks: number; total_plays: number; total_earnings_thr: number };
  services?: MusicArtistServiceStatus;
}> {
  return request(`/api/v1/music/artist/${address}`);
}

export async function getMusicArtistServices(address: string): Promise<{
  status: string;
  artist_address: string;
  services: MusicArtistServiceStatus;
  plans_url?: string;
}> {
  return request(`/api/v1/music/artist/${address}/services`);
}

export async function createMusicArtistClipOrder(params: {
  signed: MusicArtistSignedRequest;
  artistAddress: string;
  trackId: string;
  title: string;
  brief: string;
  notes?: string;
  deliverables?: string[];
  language?: string;
  idempotencyKey: string;
}): Promise<{
  status: string;
  order?: MusicClipOrderStatus & Record<string, unknown>;
  billing_mutated?: boolean;
  rig_dispatched?: boolean;
  message?: string;
  error?: string;
}> {
  return requestPrimary('/api/v1/music/artist/clip-orders', {
    method: 'POST',
    body: JSON.stringify({
      ...params.signed,
      artist_address: params.artistAddress,
      track_id: params.trackId,
      title: params.title,
      brief: params.brief,
      notes: params.notes || '',
      deliverables: params.deliverables || ['16:9', '9:16', 'thumbnail'],
      language: params.language || 'EN/GR',
      idempotency_key: params.idempotencyKey,
    }),
  });
}

export async function getMusicArtistClipOrderStatus(params: {
  signed: MusicArtistSignedRequest;
  artistAddress: string;
}): Promise<{
  status: string;
  artist_address: string;
  billing_enabled: boolean;
  orders: MusicClipOrderStatus[];
}> {
  return request('/api/v1/music/artist/clip-orders/status', {
    method: 'POST',
    body: JSON.stringify({
      ...params.signed,
      artist_address: params.artistAddress,
    }),
  });
}

export async function registerMusicArtist(params: {
  signed: MusicArtistSignedRequest;
  name: string;
  bio?: string;
}): Promise<{ status: string; artist?: any; error?: string }> {
  return requestPrimary('/api/v1/music/register_artist', {
    method: 'POST',
    body: JSON.stringify({ ...params.signed, name: params.name, bio: params.bio || '' }),
  });
}

export async function uploadMusicTrack(params: {
  signed: MusicArtistSignedRequest;
  idempotencyKey: string;
  title: string;
  genre?: string;
  description?: string;
  status?: 'draft' | 'published';
  audio: any;
  cover?: any;
  playlistIds?: string[];
}): Promise<{ ok: boolean; status: string; track?: MusicTrack; error?: string }> {
  if (!params.idempotencyKey.trim()) throw new Error('idempotencyKey is required');
  const form = new FormData();
  const fields: Record<string, string | null | undefined> = {
    ...params.signed,
    artist_address: params.signed.canonical_v1_address,
    idempotency_key: params.idempotencyKey,
    title: params.title,
    genre: params.genre || 'Other',
    description: params.description || '',
    status: params.status || 'draft',
  };
  Object.entries(fields).forEach(([key, value]) => form.append(key, String(value ?? '')));
  form.append('audio', params.audio);
  if (params.cover) form.append('cover', params.cover);
  (params.playlistIds || []).filter(Boolean).forEach((id) => form.append('playlist_ids', id));
  return requestMultipart('/api/v1/music/upload', form);
}

export async function getMusicTracks(address?: string): Promise<{ tracks: MusicTrack[] }> {
  const q = address ? `?address=${address}` : '';
  return request(`/api/v1/music/tracks${q}`);
}

export async function recordPlay(trackId: string, address: string): Promise<{ success: boolean }> {
  return request(`/api/v1/music/play/${trackId}`, { method: 'POST', body: JSON.stringify({ address }) });
}

export async function tipArtist(params: { address: string; track_id: string; artist: string; amount: number }): Promise<{ success: boolean; tx_hash?: string }> {
  return request('/api/v1/music/tip', { method: 'POST', body: JSON.stringify(params) });
}

export async function getMusicPlaylists(address: string): Promise<{ playlists: MusicPlaylist[] }> {
  return request(`/api/music/playlists?address=${address}`);
}

export async function createMusicPlaylist(params: {
  signed: MusicArtistSignedRequest;
  title: string;
  trackIds?: string[];
}): Promise<{ ok: boolean; playlist?: MusicPlaylist; error?: string }> {
  return requestPrimary('/api/music/playlists', {
    method: 'POST',
    body: JSON.stringify({
      ...params.signed,
      address: params.signed.canonical_v1_address,
      title: params.title,
      track_ids: params.trackIds || [],
    }),
  });
}

export async function deleteMusicPlaylist(params: {
  signed: MusicArtistSignedRequest;
  playlistId: string;
}): Promise<{ ok: boolean; error?: string }> {
  return requestPrimary(`/api/music/playlists/${params.signed.canonical_v1_address}/${params.playlistId}`, {
    method: 'DELETE',
    body: JSON.stringify({ ...params.signed, address: params.signed.canonical_v1_address }),
  });
}

export async function addMusicTrackToPlaylist(params: {
  signed: MusicArtistSignedRequest;
  playlistId: string;
  trackId: string;
}): Promise<{ ok: boolean; error?: string }> {
  return requestPrimary('/api/music/playlists/add_track', {
    method: 'POST',
    body: JSON.stringify({
      ...params.signed,
      address: params.signed.canonical_v1_address,
      playlist_id: params.playlistId,
      track_id: params.trackId,
    }),
  });
}

export async function removeMusicTrackFromPlaylist(params: {
  signed: MusicArtistSignedRequest;
  playlistId: string;
  trackId: string;
}): Promise<{ ok: boolean; error?: string }> {
  return requestPrimary(`/api/music/playlists/${params.signed.canonical_v1_address}/${params.playlistId}/remove`, {
    method: 'POST',
    body: JSON.stringify({
      ...params.signed,
      address: params.signed.canonical_v1_address,
      track_id: params.trackId,
    }),
  });
}

export async function saveOfflineTrack(params: {
  signed: MusicArtistSignedRequest;
  trackId: string;
}): Promise<{ ok: boolean; saved_offline?: boolean; error?: string }> {
  return requestPrimary('/api/music/offline/save', {
    method: 'POST',
    body: JSON.stringify({
      ...params.signed,
      address: params.signed.canonical_v1_address,
      track_id: params.trackId,
    }),
  });
}

export async function removeOfflineTrack(params: {
  signed: MusicArtistSignedRequest;
  trackId: string;
}): Promise<{ ok: boolean; error?: string }> {
  return requestPrimary(`/api/music/offline/${params.signed.canonical_v1_address}/${params.trackId}`, {
    method: 'DELETE',
    body: JSON.stringify({ ...params.signed, address: params.signed.canonical_v1_address }),
  });
}

export async function getOfflineTracks(address: string): Promise<{ tracks: MusicTrack[] }> {
  return request(`/api/music/offline/${address}`);
}


export async function startMusicSession(params: {
  signed: MusicArtistSignedRequest;
  address: string;
  tenant_id: string;
  app_id: string;
  device_id: string;
  source: string;
  idempotency_key: string;
  track_id?: string;
  artist_address?: string;
  latitude?: number;
  longitude?: number;
  carplay?: boolean;
  android_auto?: boolean;
}): Promise<{ session_id: string; success: boolean; ok?: boolean }> {
  return request('/api/music/session/start', {
    method: 'POST',
    body: JSON.stringify({ ...params.signed, ...params }),
  });
}

export async function endMusicSession(params: {
  signed: MusicArtistSignedRequest;
  address: string;
  tenant_id: string;
  app_id: string;
  device_id: string;
  source: string;
  session_id: string;
  idempotency_key: string;
  reason?: string;
  tip_amount?: number;
}): Promise<{ success: boolean; session_id?: string; ok?: boolean }> {
  return request('/api/music/session/end', {
    method: 'POST',
    body: JSON.stringify({ ...params.signed, ...params }),
  });
}

export async function submitMusicGpsTelemetry(params: {
  signed: MusicArtistSignedRequest;
  address: string;
  tenant_id: string;
  app_id: string;
  device_id: string;
  source: string;
  session_id: string;
  event_id: string;
  latitude: number;
  longitude: number;
  altitude?: number;
  speed?: number;
  heading?: number;
  timestamp?: string;
}): Promise<{ success: boolean; ok?: boolean }> {
  return request('/api/music/gps_telemetry', {
    method: 'POST',
    body: JSON.stringify({ ...params.signed, ...params }),
  });
}

export async function getMusicEarnings(address: string): Promise<{ stats: { total_tracks: number; total_plays: number; total_earnings_thr: number }; artist?: { name: string; bio?: string }; tracks?: any[] }> {
  return request(`/api/v1/music/artist/${address}`);
}

export async function searchMusic(query: string): Promise<{ tracks: MusicTrack[] }> {
  return request(`/api/music/search?q=${encodeURIComponent(query)}`);
}

export async function getGovernanceProposals(): Promise<{ proposals: any[] }> {
  return request('/api/v1/governance/proposals');
}

export async function voteOnProposalSigned(params: { proposal_id: string; vote: 'yes' | 'no' | 'abstain'; signedVote: SignedTxEnvelope }): Promise<{ success: boolean }> {
  return request('/api/v1/governance/vote', { method: 'POST', body: JSON.stringify({ proposal_id: params.proposal_id, vote: params.vote, tx: params.signedVote }) });
}

export async function getAiSessionHistory(address: string): Promise<{ sessions: any[] }> {
  return request(`/api/ai_session_history?address=${address}`);
}

export async function getGatewayLimits(): Promise<any> {
  return request('/api/gateway/limits');
}

export async function createCheckout(params: { address: string; amount: number; currency: string }): Promise<{ checkout_url: string }> {
  return request('/api/gateway/create-checkout-session', { method: 'POST', body: JSON.stringify(params) });
}

export interface ChainStatus { chain: string; block_height: number; tps: number; latency_ms: number; acic_enabled: boolean; peers: number; status: 'online' | 'degraded' | 'offline'; }

export async function getCrossChainStatus(): Promise<{ chains: ChainStatus[] }> {
  return request('/api/network/chains');
}

export async function getAcicMetrics(): Promise<{ acic_tps: number; acic_latency_ms: number; acic_nodes: number; finality_seconds: number }> {
  return request('/api/network/acic');
}

export async function submitGpsTelemetry(params: { address: string; latitude: number; longitude: number; speed?: number; heading?: number; altitude?: number }): Promise<{ success: boolean }> {
  return request('/api/iot/submit_gps', { method: 'POST', body: JSON.stringify(params) });
}

export async function getLiveTelemetry(address: string): Promise<{ gps: { lat: number; lng: number; speed: number; heading: number }; battery: number; lidar_distance?: number; lane_deviation?: number }> {
  return request(`/api/iot/telemetry/live?address=${address}`);
}

export interface BridgeQuote { from_chain: string; to_chain: string; from_token: string; to_token: string; amount_in: number; amount_out: number; fee: number; estimated_time_min: number; }
export interface BridgeTransfer { id: string; from_chain: string; to_chain: string; from_token: string; to_token: string; amount: number; status: 'pending' | 'processing' | 'completed' | 'failed'; created_at: string; tx_hash?: string; }

export async function getBridgeQuote(params: { from_chain: string; to_chain: string; token: string; amount: number }): Promise<BridgeQuote> {
  const q = new URLSearchParams({ from: params.from_chain, to: params.to_chain, token: params.token, amount: String(params.amount) });
  return request(`/api/bridge/quote?${q}`);
}

export async function executeBridgeSigned(params: { from_chain: string; to_chain: string; signedTx: SignedTxEnvelope }): Promise<{ success: boolean; transfer?: BridgeTransfer; error?: string }> {
  return request('/api/bridge/execute', { method: 'POST', body: JSON.stringify({ from_chain: params.from_chain, to_chain: params.to_chain, tx: params.signedTx }) });
}

export async function getBridgeHistory(address: string): Promise<{ transfers: BridgeTransfer[] }> {
  return request(`/api/bridge/history/${address}`);
}

export async function bridgeBurnSigned(params: { btc_destination: string; signedTx: SignedTxEnvelope }): Promise<{ success: boolean; tx_hash?: string; btc_amount?: number; error?: string }> {
  return request('/api/bridge/burn', { method: 'POST', body: JSON.stringify({ btc_destination: params.btc_destination, tx: params.signedTx }) });
}

export async function getBridgeStats(): Promise<{ total_burned_thr: number; total_locked_btc: number; transaction_count: number; exchange_rate: number }> {
  return request('/api/bridge/stats');
}

export async function submitPledge(params: { btc_address: string; pledge_text: string }): Promise<{ ok: boolean; status?: string; thr_address?: string; secret_seed?: string; pledge_hash?: string; pending_confirmation?: boolean; error?: string }> {
  return request('/api/pledge', { method: 'POST', body: JSON.stringify({ btc_address: params.btc_address, pledge_text: params.pledge_text }) });
}

export async function getPledgeStatus(btc_address: string): Promise<{ ok: boolean; status?: string; thr_address?: string; pledge_hash?: string; pdf_filename?: string; send_secret?: string; pending_confirmation?: boolean }> {
  return request(`/api/pledge/status?btc=${encodeURIComponent(btc_address)}`);
}

export async function getBnbPledgeStatus(bnb_address: string): Promise<{ ok: boolean; status?: string; thr_address?: string; send_secret?: string; pdf_filename?: string; pending_confirmation?: boolean; error?: string }> {
  return request(`/api/pledge/bnb/status?bnb=${encodeURIComponent(bnb_address)}`);
}

export async function pledgeMigrate(params: { send_secret: string; pin: string }): Promise<{ ok: boolean; canonical_v1_address?: string; recovery_kit?: string; pdf_url?: string; error?: string }> {
  return request('/api/wallet/v1/pledge-migrate', { method: 'POST', body: JSON.stringify(params) });
}

export async function getBnbPledgeQuote(): Promise<{ ok: boolean; vault_address?: string; token_contract?: string; chain?: string; min_usdt?: number; usdt_thr_rate?: number }> {
  return request('/api/pledge/bnb/quote');
}

export async function registerBnbAddress(params: { thr_address?: string; bnb_address: string; passphrase?: string }): Promise<{ ok: boolean; thr_address?: string; vault_address?: string; error?: string }> {
  return request('/api/pledge/bnb/register', { method: 'POST', body: JSON.stringify(params) });
}

export async function recoverWallet(params: { pdf_filename?: string; recovery_phrase?: string }): Promise<{ success: boolean; thr_address?: string; send_secret?: string; error?: string }> {
  return request('/recovery', { method: 'POST', body: JSON.stringify(params) });
}

export async function getPhantomTxChain(): Promise<{ transactions: any[]; chain_height: number }> {
  return request('/api/phantom/tx_chain');
}

export async function getPhantomNodeStatus(): Promise<{ nodes_online: number; phantom_height: number; last_sync: string; consensus: string }> {
  return request('/api/phantom/status');
}

export async function getLiquidityPools(): Promise<{ pools: Array<{ id: string; token_a: string; token_b: string; total_liquidity: number; apy: number; volume_24h: number }> }> {
  return request('/api/v1/pools');
}

export interface ThrUsdtPoolInfo {
  ok: boolean;
  pool_exists: boolean;
  pool_id?: string;
  thr_reserve: number;
  usdt_reserve: number;
  thr_price_usd: number;
  usdt_thr_rate: number;
  pledge_count: number;
  next_level_at: number;
  next_price_usd: number;
  max_withdraw_usdt: number;
}

export async function getThrUsdtPoolInfo(): Promise<ThrUsdtPoolInfo> {
  return request('/api/v1/pool/thr-usdt');
}

export interface WithdrawResult {
  ok: boolean;
  withdrawal_id?: string;
  token?: string;
  amount?: number;
  amount_net?: number;
  fee_thr?: number;
  fee_pool_usdt?: number;
  dest_chain?: string;
  dest_address?: string;
  status?: string;
  estimated_minutes?: number;
  error?: string;
  available_usdt?: number;
  required_thr?: number;
  thr_balance?: number;
}

export async function requestWithdrawal(params: {
  address: string;
  send_secret: string;
  amount: number;
  token: 'USDT' | 'USDC';
  dest_chain: string;
  dest_address: string;
}): Promise<WithdrawResult> {
  return request('/api/v1/withdraw', { method: 'POST', body: JSON.stringify(params) });
}

export interface WithdrawChain {
  chain: string;
  label: string;
  tokens: string[];
}

export async function getWithdrawChains(): Promise<{ ok: boolean; chains: WithdrawChain[] }> {
  return request('/api/v1/withdraw/chains');
}

export interface EvmTokenBalanceResult {
  ok: boolean;
  chain?: string;
  address?: string;
  token_contract?: string;
  balance?: number;
  balance_raw?: string;
  error?: string;
  details?: string;
}

export async function getEvmTokenBalance(
  chain: 'bsc' | 'arbitrum' | 'base',
  address: string,
  tokenContract: string,
  decimals: number
): Promise<EvmTokenBalanceResult> {
  try {
    return await request('/api/evm/token-balance', {
      method: 'POST',
      body: JSON.stringify({ chain, address, token_contract: tokenContract, decimals }),
    });
  } catch (err: any) {
    return { ok: false, error: 'request_failed', details: err.message };
  }
}

export async function getLPPositions(address: string): Promise<{ positions: Array<{ pool_id: string; token_a: string; token_b: string; liquidity_share: number; value: number; pending_rewards: number }> }> {
  return request(`/api/v1/pools/positions/${address}`);
}

export async function addLiquidity(params: { from: string; pool_id: string; amount_a: number; amount_b: number; private_key_hex: string }): Promise<{ ok: boolean; status?: string; shares_minted?: number; error?: string }> {
  return request('/api/wallet/v1/add_liquidity', { method: 'POST', body: JSON.stringify({ from: params.from, pool_id: params.pool_id, amount_a: params.amount_a, amount_b: params.amount_b, private_key_hex: params.private_key_hex }) });
}

export interface ExternalChainInfo {
  chain: string;
  label: string;
  token_contract: string;
  decimals: number;
  token_standard: string;
}

export interface AvailablePool {
  pool_id: string;
  name: string;
  token_a: string;
  token_b: string;
  reserves_a: number;
  reserves_b: number;
  total_shares: number;
  pool_ratio: number | null;
  fee_bps: number;
  lp_symbol: string;
  external_chains: ExternalChainInfo[];
}

export async function getAvailablePools(): Promise<{ ok: boolean; pools: AvailablePool[] }> {
  return request('/api/v1/pools/available');
}

export interface AddLiquidityQuote {
  ok: boolean;
  pool_id?: string;
  token_a?: string;
  token_b?: string;
  amount_a?: number;
  amount_b?: number;
  pool_ratio?: number;
  lp_shares_estimate?: number;
  share_pct?: number;
  fee_bps?: number;
  chain_info?: ExternalChainInfo | null;
  gas_warning?: string;
  slippage_tolerance_pct?: number;
  error?: string;
}

export async function quoteAddLiquidity(poolId: string, amountA: number, chain?: string): Promise<AddLiquidityQuote> {
  const params = new URLSearchParams({ pool_id: poolId, amount_a: String(amountA) });
  if (chain) params.set('chain', chain);
  return request(`/api/v1/pools/quote-add-liquidity?${params}`);
}

export interface CrossChainAddLiquidityResult {
  ok: boolean;
  intent_id?: string;
  pool_id?: string;
  token_a?: string;
  token_b?: string;
  amount_a?: number;
  amount_b?: number;
  external_chain?: string;
  vault_address?: string;
  token_contract?: string;
  status?: string;
  expires_at?: number;
  message?: string;
  gas_warning?: string;
  error?: string;
}

export async function addLiquidityCrossChain(params: {
  pool_id: string;
  amount_a: number;
  amount_b: number;
  chain: string;
  token_contract: string;
  decimals: number;
  provider_thr: string;
  evm_address: string;
  auth_secret: string;
  passphrase?: string;
}): Promise<CrossChainAddLiquidityResult> {
  return request('/api/v1/pools/add-liquidity', {
    method: 'POST',
    body: JSON.stringify(params),
  });
}

export async function removeLiquiditySigned(params: { pool_id: string; shares: number; signedTx: SignedTxEnvelope }): Promise<{ success: boolean; amount_a?: number; amount_b?: number; error?: string }> {
  return request('/api/v1/pools/remove_liquidity', { method: 'POST', body: JSON.stringify({ pool_id: params.pool_id, shares: params.shares, tx: params.signedTx }) });
}

export interface HalvingEntry {
  epoch: number;
  halving_date: string;
  block_height: number;
  reward_before: number;
  reward_after: number;
  supply_at_halving: number;
  epoch_duration_hours: number;
  blocks_until_halving: number;
}

export async function getHalvingSchedule(): Promise<{ total_supply: number; block_time_minutes: number; halving_interval_blocks: number; halvings: HalvingEntry[] }> {
  return request('/api/mining/halving-schedule');
}

export interface CurrentEpochInfo {
  epoch: number;
  block_range: string;
  current_block: number;
  blocks_until_halving: number;
  halving_date_estimate: string;
  current_reward: number;
  reward_distribution: Record<string, number>;
  supply_circulating: number;
  supply_max: number;
}

export async function getCurrentEpoch(blockHeight?: number): Promise<CurrentEpochInfo> {
  return request(`/api/mining/current-epoch${blockHeight ? `?block_height=${blockHeight}` : ''}`);
}

export async function getMiningEcosystemStats(): Promise<{
  total_supply_max: number;
  initial_reward: number;
  block_time_minutes: number;
  halving_interval_blocks: number;
  halving_interval_months: number;
  estimated_full_circulation_years: number;
}> {
  return request('/api/mining/ecosystem-stats');
}

export interface ThronosToken {
  id?: string;
  symbol: string;
  name: string;
  decimals: number;
  owner: string;
  total_supply: number;
}

export async function createToken(params: { from: string; name: string; symbol: string; total_supply: number; decimals: number; private_key_hex: string }): Promise<{ ok: boolean; status?: string; token?: ThronosToken; error?: string }> {
  return request('/api/wallet/v1/create_token', { method: 'POST', body: JSON.stringify(params) });
}

export interface ThronosNft {
  id: string;
  name: string;
  description?: string;
  category?: string;
  price: number;
  royalties: number;
  creator: string;
  owner: string;
  image_url?: string;
  for_sale: boolean;
  created_at?: string;
}

export async function getNfts(): Promise<{ nfts: ThronosNft[] }> {
  return request('/api/v1/nfts');
}

export async function mintNft(params: { from: string; name: string; description?: string; category?: string; price?: number; royalties?: number; image_data_url?: string; private_key_hex: string }): Promise<{ ok: boolean; status?: string; nft?: ThronosNft; error?: string }> {
  return request('/api/wallet/v1/nfts/mint', { method: 'POST', body: JSON.stringify(params) });
}

export async function buyNft(params: { from: string; nft_id: string; private_key_hex: string }): Promise<{ ok: boolean; status?: string; nft?: ThronosNft; error?: string }> {
  return request('/api/wallet/v1/nfts/buy', { method: 'POST', body: JSON.stringify(params) });
}

export async function getMiningInfo(address: string): Promise<{ hashrate: number; pending_reward: number; total_mined: number; blocks_found: number; last_payout: string }> {
  return request(`/api/mining/info?address=${address}`);
}

export async function getWalletData(address: string, category = 'all', limit = 50): Promise<any> {
  return request(`/wallet_data/${address}?category=${category}&limit=${limit}`);
}

// ── Pythia AMM Pool helpers (accounting only — no signing, no broadcast) ─────

export interface PythiaPoolStatus {
  pool_id: string;
  pair: string;
  chain: string;
  external_asset: string;
  internal_asset: string;
  external_reserve: number;
  thr_reserve: number;
  tvl_usd: number;
  pool_vault: string | null;
  payout_wallet: string | null;
  gas_wallet: string | null;
  fee_collector: string | null;
  worker: string;
  safety_mode: string;
}

export interface PythiaPoolsStatusResult {
  ok: boolean;
  pools: PythiaPoolStatus[];
  worker: Record<string, any>;
}

export async function getPythiaPoolsStatus(): Promise<PythiaPoolsStatusResult> {
  return request('/api/pools/status');
}

export interface PythiaTvlResult {
  ok: boolean;
  pool_id?: string;
  pair?: string;
  chain?: string;
  external_asset?: string;
  external_reserve?: number;
  thr_reserve?: number;
  tvl_usd?: number;
  pools?: PythiaTvlResult[];
}

export async function getPythiaPoolTvl(poolId?: string): Promise<PythiaTvlResult> {
  const q = poolId ? `?pool_id=${encodeURIComponent(poolId)}` : '';
  return request(`/api/pools/tvl${q}`);
}

export interface PythiaPoolPosition {
  pool_id: string;
  pair: string;
  chain: string;
  external_asset: string;
  internal_asset: string;
  lp_shares: number;
  deposited_external: number;
  deposited_internal: number;
  deposited_at: number;
  last_updated: number;
}

export interface PythiaPoolPositionsResult {
  ok: boolean;
  address: string;
  pool_positions: PythiaPoolPosition[];
}

export async function getPythiaPoolPositions(address: string): Promise<PythiaPoolPositionsResult> {
  return request(`/api/pools/positions?address=${encodeURIComponent(address)}`);
}

export interface PythiaDepositParams {
  address: string;
  pool_id: string;
  side: 'internal' | 'external';
  asset: string;
  amount: number;
}

export interface PythiaDepositResult {
  ok: boolean;
  pool_event_id?: string;
  pool_id?: string;
  pair?: string;
  chain?: string;
  side?: string;
  asset?: string;
  amount?: number;
  status?: string;
  transfer_scope?: string;
  settlement_chain?: string;
  asset_origin_chain?: string;
  fee_asset?: string;
  fee_chain?: string;
  worker?: string;
  error?: string;
}

export async function depositToPythiaPool(params: PythiaDepositParams): Promise<PythiaDepositResult> {
  return request('/api/pools/deposit', {
    method: 'POST',
    body: JSON.stringify(params),
  });
}

export interface PythiaWithdrawIntentParams {
  address: string;
  pool_id: string;
  side: 'internal' | 'external';
  asset: string;
  amount: number;
}

export interface PythiaWithdrawIntentResult {
  ok: boolean;
  pool_event_id?: string;
  pool_id?: string;
  status?: string;
  error?: string;
}

export async function createPythiaPoolWithdrawIntent(params: PythiaWithdrawIntentParams): Promise<PythiaWithdrawIntentResult> {
  return request('/api/pools/withdraw-intent', {
    method: 'POST',
    body: JSON.stringify(params),
  });
}

export interface PythiaWithdrawalQuoteParams {
  address: string;
  amount: number;
  token: 'USDT' | 'USDC';
  dest_chain: 'bsc' | 'base' | 'arbitrum' | 'eth';
  destination_address?: string;
}

export interface PythiaPoolLiquidity {
  pool_vault: string | null;
  pool_vault_status: string;
  legacy_usdt_reserve: number;
  legacy_max_drawable: number;
  ledger_pool_id: string | null;
  ledger_external_reserve: number;
  ledger_usdt_reserve: number;
  ledger_thr_reserve: number;
  effective_usdt_reserve: number;
  effective_max_drawable: number;
  liquidity_source: 'pool_liquidity_ledger' | 'legacy' | 'none';
}

export interface PythiaWithdrawalQuoteResult {
  ok: boolean;
  quote?: Record<string, any>;
  pool_liquidity?: PythiaPoolLiquidity;
  withdrawal_available?: boolean;
  disabled_reasons?: string[];
  payout_wallet?: string | null;
  error?: string;
}

export async function getPythiaWithdrawalQuote(params: PythiaWithdrawalQuoteParams): Promise<PythiaWithdrawalQuoteResult> {
  const p = new URLSearchParams({
    address: params.address,
    amount: String(params.amount),
    token: params.token,
    dest_chain: params.dest_chain,
  });
  if (params.destination_address) p.set('destination_address', params.destination_address);
  return request(`/api/v1/withdrawal/quote?${p}`);
}

export async function getPythiaLiquidityHistory(
  address: string,
  chain?: string,
  source?: string,
  limit = 100,
): Promise<{ ok: boolean; history: any[]; total: number }> {
  const p = new URLSearchParams({ address, domain: 'liquidity', limit: String(limit) });
  if (chain)  p.set('chain', chain);
  if (source) p.set('source', source);
  return request(`/api/wallet/history/normalized?${p}`);
}

// ── Sentinel Mobile API ──────────────────────────────────────────────────

export interface SentinelSignal {
  id: string;
  symbol: string;
  signal: string;
  timeframe: string;
  price: number;
  confidence: number;
  risk: string;
  reason: string;
  strategy: string;
  market_regime: string;
  confluence_score: number;
  model_version: string;
  confirmations: string[];
  entry: number | null;
  tp1: number | null;
  tp2: number | null;
  sl: number | null;
  created_at?: string;
}

export interface SentinelSubscription {
  address: string;
  tier: string;
  rewards_multiplier: number;
  active: boolean;
  verified: boolean;
  expires_at: number | null;
  thr_balance: number;
}

export interface SentinelMilestone {
  id: string;
  title: string;
  status: 'pending' | 'approved' | 'submitted' | 'confirmed' | 'failed';
  amount: number;
  created_at: number;
  confirmed_at?: number;
  tx_hash?: string;
}

export async function getSentinelSignals(
  address: string,
  limit = 20,
): Promise<{ ok: boolean; signals: SentinelSignal[] }> {
  const p = new URLSearchParams({ address, limit: String(limit) });
  return request(`/api/mobile/sentinel/signals?${p}`);
}

export async function getSentinelSubscription(
  address: string,
): Promise<SentinelSubscription> {
  return request(`/api/mobile/sentinel/subscription/${address}`);
}

export async function getSentinelMilestones(
  address: string,
): Promise<{ ok: boolean; milestones: SentinelMilestone[] }> {
  return request(`/api/mobile/sentinel/milestones/${address}`);
}

export async function linkWalletToSentinel(
  address: string,
): Promise<{ ok: boolean; linked: boolean }> {
  return request('/api/mobile/sentinel/wallet/link', {
    method: 'POST',
    body: JSON.stringify({ address }),
  });
}
