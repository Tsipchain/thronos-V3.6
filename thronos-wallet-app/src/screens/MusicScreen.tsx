import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  View, Text, StyleSheet, FlatList, TouchableOpacity, ScrollView,
  RefreshControl, ActivityIndicator, Modal, Animated, Dimensions, Platform,
  Image, TextInput, Alert,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';
import * as Location from 'expo-location';
import { Audio } from 'expo-av';
import * as DocumentPicker from 'expo-document-picker';
import { COLORS, SPACING, FONT_SIZES, BORDER_RADIUS } from '../constants/theme';
import { useStore } from '../store/useStore';
import { CONFIG } from '../constants/config';
import { buildWalletV1SignedRequest } from '../services/signing';
import {
  addMusicTrackToPlaylist,
  createMusicPlaylist,
  createMusicArtistClipOrder,
  deleteMusicPlaylist,
  getMusicArtistClipOrderStatus,
  getMusicArtistPlans,
  getMusicArtistProfile,
  getMusicArtistServices,
  registerMusicArtist,
  removeMusicTrackFromPlaylist,
  removeOfflineTrack,
  saveOfflineTrack,
  uploadMusicTrack,
  type MusicArtistServicePlan,
  type MusicArtistServiceStatus,
  type MusicClipOrderStatus,
} from '../services/api';
import {
  cacheMusicTrack,
  cleanupPlayableMusicUris,
  getPlayableMusicUri,
  listCachedMusicTracks,
  removeCachedMusicTrack,
  releasePlayableMusicUri,
} from '../services/musicCache';

const { width: SCREEN_W } = Dimensions.get('window');

// ── Types ────────────────────────────────────────────────────────────────────

interface Track {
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

interface Playlist {
  id: string;
  name?: string;
  title?: string;
  track_count?: number;
  total_duration?: number;
  track_ids?: string[];
  created_at?: string;
}

interface ArtistStats {
  total_tracks: number;
  total_plays: number;
  total_earnings_thr: number;
}

type UploadAsset = {
  uri: string;
  name: string;
  mimeType?: string;
  size?: number;
};

// ── API Helpers ──────────────────────────────────────────────────────────────

async function fetchJSON<T = any>(endpoint: string): Promise<T> {
  const res = await fetch(`${CONFIG.API_URL}${endpoint}`, {
    headers: { 'Content-Type': 'application/json' },
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function postJSON<T = any>(endpoint: string, body: any): Promise<T> {
  const res = await fetch(`${CONFIG.API_URL}${endpoint}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ── Helpers ──────────────────────────────────────────────────────────────────

function formatDuration(s: number | undefined): string {
  if (s == null || isNaN(s)) return '0:00';
  const m = Math.floor(s / 60);
  const sec = s % 60;
  return `${m}:${sec.toString().padStart(2, '0')}`;
}

function formatNumber(n: number | undefined): string {
  if (n == null || isNaN(n)) return '0';
  if (n >= 1000) return `${(n / 1000).toFixed(1)}K`;
  return String(n);
}

function formatArtistPlanPayments(plan: MusicArtistServicePlan): string {
  if (!Array.isArray(plan.payment_options)) return '';
  return plan.payment_options.map((option) => (
    option.amount == null ? `${option.asset} equivalent cross-chain quote` : `${option.asset} ${option.amount}`
  )).join(' / ');
}

function formatArtistPlanBenefits(plan: MusicArtistServicePlan): string {
  const benefits = Array.isArray(plan.benefits) ? [...plan.benefits] : [];
  const discount = plan.discounts?.thc_clip_discount_percent;
  if (discount && !benefits.some((benefit) => benefit.includes(`${discount}%`))) {
    benefits.unshift(`THC videoclip discount ${discount}%`);
  }
  return benefits.join(' · ');
}

function resolveMediaUrl(url?: string): string | undefined {
  if (!url) return undefined;
  if (url.startsWith('http')) return url;
  return `${CONFIG.API_URL}${url.startsWith('/') ? '' : '/'}${url}`;
}

function mergeOfflineTracks(serverTracks: Track[], cachedTracks: Track[]): Track[] {
  const merged = new Map<string, Track>();
  for (const track of cachedTracks) merged.set(track.id, track);
  for (const track of serverTracks) merged.set(track.id, { ...merged.get(track.id), ...track });
  return Array.from(merged.values());
}

// ── Component ────────────────────────────────────────────────────────────────

type TabType = 'tracks' | 'playlists' | 'earnings' | 'offline';

export default function MusicScreen({ navigation }: any) {
  const { wallet } = useStore();
  const [activeTab, setActiveTab] = useState<TabType>('tracks');
  const [tracks, setTracks] = useState<Track[]>([]);
  const [offlineTracks, setOfflineTracks] = useState<Track[]>([]);
  const [cachedTrackIds, setCachedTrackIds] = useState<string[]>([]);
  const [playlists, setPlaylists] = useState<Playlist[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [currentTrack, setCurrentTrack] = useState<Track | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [tipModalVisible, setTipModalVisible] = useState(false);
  const [tipAmount, setTipAmount] = useState(1);
  const [tipTarget, setTipTarget] = useState<Track | null>(null);
  const tipIdempotencyKeyRef = useRef<string | null>(null);
  const [artistStats, setArtistStats] = useState<ArtistStats>({
    total_tracks: 0, total_plays: 0, total_earnings_thr: 0,
  });
  const [artistName, setArtistName] = useState<string>('');
  const [artistStudioVisible, setArtistStudioVisible] = useState(false);
  const [artistFormName, setArtistFormName] = useState('');
  const [artistBio, setArtistBio] = useState('');
  const [uploadTitle, setUploadTitle] = useState('');
  const [uploadGenre, setUploadGenre] = useState('');
  const [uploadDescription, setUploadDescription] = useState('');
  const [uploadStatus, setUploadStatus] = useState<'draft' | 'published'>('draft');
  const [audioAsset, setAudioAsset] = useState<UploadAsset | null>(null);
  const [coverAsset, setCoverAsset] = useState<UploadAsset | null>(null);
  const [uploadIdempotencyKey, setUploadIdempotencyKey] = useState('');
  const [uploading, setUploading] = useState(false);
  const [artistPlans, setArtistPlans] = useState<MusicArtistServicePlan[]>([]);
  const [artistServices, setArtistServices] = useState<MusicArtistServiceStatus | null>(null);
  const [artistTracks, setArtistTracks] = useState<Track[]>([]);
  const [clipOrders, setClipOrders] = useState<MusicClipOrderStatus[]>([]);
  const [clipTrackId, setClipTrackId] = useState('');
  const [clipTitle, setClipTitle] = useState('');
  const [clipBrief, setClipBrief] = useState('');
  const [clipNotes, setClipNotes] = useState('');
  const [clipResult, setClipResult] = useState<string | null>(null);
  const [clipError, setClipError] = useState<string | null>(null);
  const [clipSubmitting, setClipSubmitting] = useState(false);
  const clipIdempotencyRef = useRef<{ fingerprint: string; key: string } | null>(null);
  const [playlistTitle, setPlaylistTitle] = useState('');
  const [playlistTargetTrack, setPlaylistTargetTrack] = useState<Track | null>(null);
  const [playlistPickerVisible, setPlaylistPickerVisible] = useState(false);
  const [playlistDetails, setPlaylistDetails] = useState<Playlist | null>(null);
  const [playlistDetailsVisible, setPlaylistDetailsVisible] = useState(false);
  const [musicAction, setMusicAction] = useState<string | null>(null);

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [gpsEnabled, setGpsEnabled] = useState(false);
  const [isCarMode, setIsCarMode] = useState(false);
  const gpsIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const musicDeviceIdRef = useRef<string | null>(null);
  const sessionContextRef = useRef<{ tenant_id: string; app_id: string; device_id: string; source: string } | null>(null);
  const sessionStartKeyRef = useRef<string | null>(null);
  const sessionEndKeyRef = useRef<string | null>(null);

  const getMusicDeviceId = useCallback(() => {
    if (!musicDeviceIdRef.current) {
      musicDeviceIdRef.current = `native-music-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    }
    return musicDeviceIdRef.current;
  }, []);

  // Real audio state
  const soundRef = useRef<Audio.Sound | null>(null);
  const playbackTempUriRef = useRef<string | null>(null);
  const [trackQueue, setTrackQueue] = useState<Track[]>([]);
  const [queueIdx, setQueueIdx] = useState(-1);
  const [position, setPosition] = useState(0);   // ms
  const [duration, setDuration] = useState(0);   // ms

  // Pulse animation for now-playing indicator
  const pulseAnim = useRef(new Animated.Value(1)).current;

  useEffect(() => {
    if (isPlaying) {
      Animated.loop(
        Animated.sequence([
          Animated.timing(pulseAnim, { toValue: 1.2, duration: 600, useNativeDriver: true }),
          Animated.timing(pulseAnim, { toValue: 1, duration: 600, useNativeDriver: true }),
        ]),
      ).start();
    } else {
      pulseAnim.setValue(1);
    }
  }, [isPlaying]);

  // Audio mode + cleanup on unmount
  useEffect(() => {
    cleanupPlayableMusicUris().catch(() => {});
    Audio.setAudioModeAsync({
      staysActiveInBackground: true,
      playsInSilentModeIOS: true,
      shouldDuckAndroid: true,
      playThroughEarpieceAndroid: false,
    });
    return () => { stopTrack(); };
  }, []);

  // GPS cleanup on unmount
  useEffect(() => {
    return () => {
      if (gpsIntervalRef.current) clearInterval(gpsIntervalRef.current);
    };
  }, []);


  // Start signed Music session; GPS remains evidence-only.
  const startSession = useCallback(async (track?: Track) => {
    if (!wallet.address) return;
    try {
      const { status } = await Location.requestForegroundPermissionsAsync();
      const hasGps = status === 'granted';
      setGpsEnabled(hasGps);
      let coords: { latitude: number; longitude: number } | undefined;
      if (hasGps) {
        const loc = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
        coords = { latitude: loc.coords.latitude, longitude: loc.coords.longitude };
      }
      const source = isCarMode ? (Platform.OS === 'ios' ? 'carplay' : 'android_auto') : 'native';
      const context = {
        tenant_id: 'thronos_music',
        app_id: 'thronos_wallet_native',
        device_id: getMusicDeviceId(),
        source,
      };
      const idempotencyKey = `music-native-start-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
      const signed = await buildWalletV1SignedRequest('music_session_start', {
        ...context,
        idempotency_key: idempotencyKey,
        track_id: track?.id || '',
        artist_address: track?.artist_address || '',
      });
      const res = await postJSON<any>('/api/music/session/start', {
        ...signed,
        address: wallet.address,
        ...context,
        idempotency_key: idempotencyKey,
        track_id: track?.id || '',
        artist_address: track?.artist_address || '',
        ...coords,
        car_context: isCarMode,
        carplay: Platform.OS === 'ios' && isCarMode,
        android_auto: Platform.OS === 'android' && isCarMode,
      });
      if (!res.session_id) throw new Error('Music session start failed');
      setSessionId(res.session_id);
      sessionContextRef.current = context;
      sessionStartKeyRef.current = idempotencyKey;
      sessionEndKeyRef.current = `music-native-end-${res.session_id}`;

      if (hasGps) {
        gpsIntervalRef.current = setInterval(async () => {
          try {
            const loc = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced });
            const eventId = `music-native-gps-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
            const gpsSigned = await buildWalletV1SignedRequest('music_gps_telemetry', {
              ...context,
              session_id: res.session_id,
              event_id: eventId,
            });
            await postJSON('/api/music/gps_telemetry', {
              ...gpsSigned,
              address: wallet.address,
              ...context,
              session_id: res.session_id,
              event_id: eventId,
              latitude: loc.coords.latitude,
              longitude: loc.coords.longitude,
              speed: loc.coords.speed ?? 0,
              heading: loc.coords.heading ?? 0,
              timestamp: new Date().toISOString(),
            });
          } catch { /* telemetry is best-effort */ }
        }, 30000);
      }
    } catch (error) {
      console.warn('Music signed session failed', error);
    }
  }, [wallet.address, isCarMode, getMusicDeviceId]);

  const endSession = useCallback(async () => {
    if (gpsIntervalRef.current) {
      clearInterval(gpsIntervalRef.current);
      gpsIntervalRef.current = null;
    }
    if (!sessionId || !wallet.address || !sessionContextRef.current) return;
    const context = sessionContextRef.current;
    const idempotencyKey = sessionEndKeyRef.current || `music-native-end-${sessionId}`;
    try {
      const signed = await buildWalletV1SignedRequest('music_session_end', {
        ...context,
        session_id: sessionId,
        idempotency_key: idempotencyKey,
      });
      await postJSON('/api/music/session/end', {
        ...signed,
        address: wallet.address,
        ...context,
        session_id: sessionId,
        idempotency_key: idempotencyKey,
        reason: 'stop',
        tip_amount: 0,
      });
      setSessionId(null);
      sessionContextRef.current = null;
      sessionStartKeyRef.current = null;
      sessionEndKeyRef.current = null;
    } catch (error) {
      console.warn('Music signed session end failed', error);
    }
  }, [sessionId, wallet.address]);

  const loadData = useCallback(async () => {
    if (!wallet.address) return;
    setLoading(true);
    try {
      const [trackRes, playlistRes, artistRes, offlineRes, cacheRes] = await Promise.allSettled([
        fetchJSON(`/api/v1/music/tracks`),
        fetchJSON(`/api/music/playlists?address=${wallet.address}`),
        fetchJSON(`/api/v1/music/artist/${wallet.address}`),
        fetchJSON(`/api/music/offline/${wallet.address}`),
        listCachedMusicTracks(wallet.address),
      ]);
      const cachedTracks: Track[] = cacheRes.status === 'fulfilled'
        ? cacheRes.value.map((record) => record.track)
        : [];
      setCachedTrackIds(cachedTracks.map((track) => track.id));
      if (trackRes.status === 'fulfilled' && trackRes.value?.tracks) {
        setTracks(trackRes.value.tracks);
        setTrackQueue(trackRes.value.tracks);
      }
      if (playlistRes.status === 'fulfilled' && playlistRes.value?.playlists) {
        setPlaylists(playlistRes.value.playlists);
      }
      if (artistRes.status === 'fulfilled' && artistRes.value?.stats) {
        setArtistStats(artistRes.value.stats);
        if (artistRes.value.artist?.name) {
          setArtistName(artistRes.value.artist.name);
        }
      }
      if (offlineRes.status === 'fulfilled' && offlineRes.value?.tracks) {
        setOfflineTracks(mergeOfflineTracks(offlineRes.value.tracks, cachedTracks));
      } else {
        setOfflineTracks(cachedTracks);
      }
    } catch (err) {
      console.warn('Failed to load music data:', err);
    } finally {
      setLoading(false);
    }
  }, [wallet.address]);

  useEffect(() => { loadData(); }, [loadData]);

  const onRefresh = useCallback(async () => {
    setRefreshing(true);
    await loadData();
    setRefreshing(false);
  }, [loadData]);

  const loadArtistStudioMeta = useCallback(async () => {
    if (!wallet.address) return;
    const [plansResult, profileResult, servicesResult] = await Promise.allSettled([
      getMusicArtistPlans(),
      getMusicArtistProfile(wallet.address),
      getMusicArtistServices(wallet.address),
    ]);

    if (plansResult.status === 'fulfilled') setArtistPlans(plansResult.value.plans || []);
    if (profileResult.status === 'fulfilled') {
      const profile = profileResult.value;
      setArtistTracks((profile.tracks || []) as Track[]);
      if (profile.artist?.name) setArtistFormName(profile.artist.name);
      if (profile.artist?.bio) setArtistBio(profile.artist.bio);
      if (profile.stats) setArtistStats(profile.stats);
    }
    if (servicesResult.status === 'fulfilled') setArtistServices(servicesResult.value.services);

    try {
      const signed = await buildWalletV1SignedRequest('music_clip_order_status', {});
      const status = await getMusicArtistClipOrderStatus({
        signed,
        artistAddress: wallet.address,
      });
      setClipOrders(status.orders || []);
    } catch {
      // A new artist has no private order history yet; keep the Studio usable.
      setClipOrders([]);
    }
  }, [wallet.address]);

  const openArtistStudio = () => {
    if (!wallet.address) {
      Alert.alert('Wallet required', 'Connect and unlock the Wallet V1 signer before uploading music.');
      return;
    }
    setArtistFormName(artistName);
    setArtistBio('');
    setUploadTitle('');
    setUploadGenre('');
    setUploadDescription('');
    setUploadStatus('draft');
    setAudioAsset(null);
    setCoverAsset(null);
    setUploadIdempotencyKey(`music-upload-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`);
    setClipTrackId('');
    setClipTitle('');
    setClipBrief('');
    setClipNotes('');
    setClipResult(null);
    setClipError(null);
    clipIdempotencyRef.current = null;
    setArtistStudioVisible(true);
    void loadArtistStudioMeta();
  };

  const submitClipOrder = async () => {
    const title = clipTitle.trim();
    const brief = clipBrief.trim();
    const notes = clipNotes.trim();
    if (!wallet.address) return Alert.alert('Wallet required', 'Connect your Wallet V1 first.');
    if (!clipTrackId) return setClipError('Select one of your uploaded tracks first.');
    if (title.length < 2) return setClipError('Add a title for the videoclip request.');
    if (brief.length < 10) return setClipError('Add a short creative brief for the Studio quote.');

    const fingerprint = [clipTrackId, title, brief, notes].join('|');
    if (clipIdempotencyRef.current?.fingerprint !== fingerprint) {
      clipIdempotencyRef.current = {
        fingerprint,
        key: `music-clip-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`,
      };
    }

    setClipSubmitting(true);
    setClipError(null);
    setClipResult(null);
    try {
      const signed = await buildWalletV1SignedRequest('music_clip_order', {
        track_id: clipTrackId,
        title,
        brief,
        deliverables: ['16:9', '9:16', 'thumbnail'],
        language: 'EN/GR',
        notes,
      });
      const result = await createMusicArtistClipOrder({
        signed,
        artistAddress: wallet.address,
        trackId: clipTrackId,
        title,
        brief,
        notes,
        deliverables: ['16:9', '9:16', 'thumbnail'],
        language: 'EN/GR',
        idempotencyKey: clipIdempotencyRef.current.key,
      });
      if (result.status !== 'success') throw new Error(result.message || result.error || 'The quote request was rejected.');
      setClipResult(`Request recorded: ${result.order?.production_status || 'awaiting_quote'}. No payment was taken; subscription and payment are checked before execution.`);
      await loadArtistStudioMeta();
    } catch (error: any) {
      setClipError(error?.message || 'Could not request a videoclip quote.');
    } finally {
      setClipSubmitting(false);
    }
  };

  const pickMusicAsset = async (kind: 'audio' | 'cover') => {
    try {
      const result = await DocumentPicker.getDocumentAsync({
        type: kind === 'audio' ? 'audio/*' : 'image/*',
        copyToCacheDirectory: true,
        multiple: false,
      });
      if (result.canceled || !result.assets?.[0]) return;

      const selected = result.assets[0];
      const name = selected.name || (kind === 'audio' ? 'track.mp3' : 'cover.jpg');
      const valid = kind === 'audio'
        ? /\.(mp3|wav|ogg|flac|m4a)$/i.test(name)
        : /\.(jpg|jpeg|png|webp)$/i.test(name);
      if (!valid) {
        Alert.alert('Unsupported file', kind === 'audio'
          ? 'Choose an MP3, WAV, OGG, FLAC or M4A file.'
          : 'Choose a JPG, PNG or WEBP cover image.');
        return;
      }

      const asset: UploadAsset = {
        uri: selected.uri,
        name,
        mimeType: selected.mimeType || undefined,
        size: selected.size,
      };
      if (kind === 'audio') setAudioAsset(asset);
      else setCoverAsset(asset);
    } catch {
      Alert.alert('File picker', 'Could not open the device file picker.');
    }
  };

  const submitArtistUpload = async () => {
    const name = artistFormName.trim();
    const title = uploadTitle.trim();
    if (!wallet.address) return Alert.alert('Wallet required', 'Connect your Wallet V1 first.');
    if (!name) return Alert.alert('Artist name required', 'Add the artist or project name.');
    if (!title) return Alert.alert('Track title required', 'Add a title before uploading.');
    if (!audioAsset) return Alert.alert('Audio required', 'Choose the audio file to upload.');

    setUploading(true);
    try {
      const profileSigned = await buildWalletV1SignedRequest('music_artist_profile', {
        name,
        bio: artistBio.trim(),
      });
      await registerMusicArtist({ signed: profileSigned, name, bio: artistBio.trim() });

      const signed = await buildWalletV1SignedRequest('music_upload', {
        title,
        genre: uploadGenre.trim() || 'Other',
        description: uploadDescription.trim(),
        status: uploadStatus,
      });
      const result = await uploadMusicTrack({
        signed,
        idempotencyKey: uploadIdempotencyKey,
        title,
        genre: uploadGenre.trim() || 'Other',
        description: uploadDescription.trim(),
        status: uploadStatus,
        audio: {
          uri: audioAsset.uri,
          name: audioAsset.name,
          type: audioAsset.mimeType || 'application/octet-stream',
        },
        cover: coverAsset ? {
          uri: coverAsset.uri,
          name: coverAsset.name,
          type: coverAsset.mimeType || 'image/jpeg',
        } : undefined,
      });
      if (!result?.track) throw new Error(result?.error || 'The upload was not accepted.');

      setArtistStudioVisible(false);
      await loadData();
      Alert.alert('Upload accepted', uploadStatus === 'draft'
        ? 'The track was saved as a draft in your artist profile.'
        : 'The track was uploaded and published.');
    } catch (error: any) {
      Alert.alert('Upload failed', error?.message || 'The signed upload could not be completed.');
    } finally {
      setUploading(false);
    }
  };

  // ── Signed playlist and offline actions ─────────────────────────────────────

  const createPlaylist = async () => {
    const title = playlistTitle.trim();
    if (!wallet.address) {
      Alert.alert('Wallet required', 'Connect and unlock your Wallet V1 first.');
      return;
    }
    if (!title) {
      Alert.alert('Playlist name required', 'Add a name before creating the playlist.');
      return;
    }

    setMusicAction('playlist:create');
    try {
      const signed = await buildWalletV1SignedRequest('music_playlist_create', {
        title,
        track_ids: [],
      });
      const result = await createMusicPlaylist({ signed, title });
      if (!result.ok || !result.playlist) throw new Error(result.error || 'Playlist creation failed.');
      setPlaylistTitle('');
      await loadData();
      Alert.alert('Playlist created', `“${title}” is ready for tracks.`);
    } catch (error: any) {
      Alert.alert('Playlist creation failed', error?.message || 'The signed request was rejected.');
    } finally {
      setMusicAction(null);
    }
  };

  const confirmDeletePlaylist = (playlist: Playlist) => {
    const title = playlist.name || playlist.title || 'Untitled playlist';
    Alert.alert('Delete playlist?', `This will remove “${title}” from your Wallet V1 music library.`, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Delete',
        style: 'destructive',
        onPress: () => { void deletePlaylist(playlist); },
      },
    ]);
  };

  const deletePlaylist = async (playlist: Playlist) => {
    if (!wallet.address) {
      Alert.alert('Wallet required', 'Connect and unlock your Wallet V1 first.');
      return;
    }
    const actionKey = `playlist:delete:${playlist.id}`;
    setMusicAction(actionKey);
    try {
      const signed = await buildWalletV1SignedRequest('music_playlist_delete', {
        playlist_id: playlist.id,
      });
      const result = await deleteMusicPlaylist({ signed, playlistId: playlist.id });
      if (!result.ok) throw new Error(result.error || 'Playlist deletion failed.');
      if (playlistDetails?.id === playlist.id) {
        setPlaylistDetailsVisible(false);
        setPlaylistDetails(null);
      }
      await loadData();
    } catch (error: any) {
      Alert.alert('Playlist deletion failed', error?.message || 'The signed request was rejected.');
    } finally {
      setMusicAction(null);
    }
  };

  const openPlaylistPicker = (track: Track) => {
    if (!wallet.address) {
      Alert.alert('Wallet required', 'Connect and unlock your Wallet V1 first.');
      return;
    }
    if (!playlists.length) {
      setActiveTab('playlists');
      Alert.alert('Create a playlist first', 'Create your first playlist, then add tracks from the Tracks tab.');
      return;
    }
    setPlaylistTargetTrack(track);
    setPlaylistPickerVisible(true);
  };

  const addTrackToPlaylist = async (playlist: Playlist) => {
    if (!wallet.address || !playlistTargetTrack) return;
    const trackId = playlistTargetTrack.id;
    const actionKey = `playlist:add:${playlist.id}:${trackId}`;
    setMusicAction(actionKey);
    try {
      const signed = await buildWalletV1SignedRequest('music_playlist_add', {
        playlist_id: playlist.id,
        track_id: trackId,
      });
      const result = await addMusicTrackToPlaylist({
        signed,
        playlistId: playlist.id,
        trackId,
      });
      if (!result.ok) throw new Error(result.error || 'Track could not be added.');
      setPlaylistPickerVisible(false);
      setPlaylistTargetTrack(null);
      await loadData();
    } catch (error: any) {
      Alert.alert('Add to playlist failed', error?.message || 'The signed request was rejected.');
    } finally {
      setMusicAction(null);
    }
  };

  const removeTrackFromPlaylist = async (playlist: Playlist, trackId: string) => {
    if (!wallet.address) return;
    const actionKey = `playlist:remove:${playlist.id}:${trackId}`;
    setMusicAction(actionKey);
    try {
      const signed = await buildWalletV1SignedRequest('music_playlist_remove', {
        playlist_id: playlist.id,
        track_id: trackId,
      });
      const result = await removeMusicTrackFromPlaylist({
        signed,
        playlistId: playlist.id,
        trackId,
      });
      if (!result.ok) throw new Error(result.error || 'Track could not be removed.');
      setPlaylistDetails((current) => current
        ? { ...current, track_ids: (current.track_ids || []).filter((id) => id !== trackId) }
        : current);
      await loadData();
    } catch (error: any) {
      Alert.alert('Remove from playlist failed', error?.message || 'The signed request was rejected.');
    } finally {
      setMusicAction(null);
    }
  };

  const toggleOffline = async (track: Track) => {
    if (!wallet.address) {
      Alert.alert('Wallet required', 'Connect and unlock your Wallet V1 first.');
      return;
    }
    const isOffline = offlineTracks.some((offlineTrack) => offlineTrack.id === track.id);
    const isCached = cachedTrackIds.includes(track.id);
    const actionKey = `offline:${track.id}`;
    let cachedDuringAction = false;
    setMusicAction(actionKey);
    try {
      if (isCached) {
        const signed = await buildWalletV1SignedRequest('music_offline_remove', { track_id: track.id });
        const result = await removeOfflineTrack({ signed, trackId: track.id });
        if (!result.ok) throw new Error(result.error || 'Offline track removal failed.');
        await removeCachedMusicTrack(wallet.address, track.id);
      } else {
        const sourceUrl = resolveMediaUrl(track.audio_url);
        if (!sourceUrl) throw new Error('This track has no downloadable audio source.');
        await cacheMusicTrack({ address: wallet.address, track, sourceUrl });
        cachedDuringAction = true;
        if (!isOffline) {
          const signed = await buildWalletV1SignedRequest('music_offline_save', { track_id: track.id });
          const result = await saveOfflineTrack({ signed, trackId: track.id });
          if (!result.ok) throw new Error(result.error || 'Offline save failed.');
        }
      }
      await loadData();
    } catch (error: any) {
      if (cachedDuringAction && !isOffline) {
        await removeCachedMusicTrack(wallet.address, track.id).catch(() => {});
      }
      const title = isCached ? 'Offline removal failed' : isOffline ? 'Offline download failed' : 'Offline save failed';
      Alert.alert(title, error?.message || 'The offline action was rejected.');
    } finally {
      setMusicAction(null);
    }
  };

  // ── Audio Playback ───────────────────────────────────────────────────────────

  const releasePlaybackTemp = async () => {
    const uri = playbackTempUriRef.current;
    playbackTempUriRef.current = null;
    await releasePlayableMusicUri(uri);
  };

  const stopTrack = async () => {
    if (soundRef.current) {
      await soundRef.current.stopAsync().catch(() => {});
      await soundRef.current.unloadAsync().catch(() => {});
      soundRef.current = null;
    }
    await releasePlaybackTemp();
    setIsPlaying(false);
    setCurrentTrack(null);
    setPosition(0);
    setDuration(0);
    await endSession();
  };

  const playTrack = async (track: Track, queue?: Track[], idx?: number) => {
    setIsLoading(true);
    setCurrentTrack(track);
    setIsPlaying(false);
    if (queue) {
      setTrackQueue(queue);
      setQueueIdx(idx ?? 0);
    }

    // Unload previous sound
    if (soundRef.current) {
      await soundRef.current.unloadAsync().catch(() => {});
      soundRef.current = null;
    }
    await releasePlaybackTemp();
    setPosition(0);
    setDuration(0);

    let localUri: string | null = null;
    if (wallet.address && cachedTrackIds.includes(track.id)) {
      try {
        localUri = await getPlayableMusicUri(wallet.address, track.id);
      } catch {
        localUri = null;
      }
    }
    const url = localUri || resolveMediaUrl(track.audio_url);
    if (!url) {
      setIsLoading(false);
      return;
    }

    try {
      const { sound } = await Audio.Sound.createAsync(
        { uri: url },
        { shouldPlay: true },
        (status) => {
          if (!status.isLoaded) return;
          setPosition(status.positionMillis ?? 0);
          setDuration(status.durationMillis ?? 0);
          setIsPlaying(status.isPlaying ?? false);
          if (status.didJustFinish) playNext();
        }
      );
      soundRef.current = sound;
      playbackTempUriRef.current = localUri;
      setIsPlaying(true);
      // Record play
      postJSON('/api/v1/music/play/' + track.id, { address: wallet?.address }).catch(() => {});
      if (!sessionId) startSession(track);
    } catch {
      await releasePlayableMusicUri(localUri);
    } finally {
      setIsLoading(false);
    }
  };

  const togglePlayPause = async () => {
    if (!soundRef.current) return;
    if (isPlaying) {
      await soundRef.current.pauseAsync().catch(() => {});
    } else {
      await soundRef.current.playAsync().catch(() => {});
    }
  };

  const playNext = () => {
    if (!trackQueue.length) return;
    const next = (queueIdx + 1) % trackQueue.length;
    setQueueIdx(next);
    playTrack(trackQueue[next], trackQueue, next);
  };

  const playPrev = () => {
    if (!trackQueue.length) return;
    const prev = (queueIdx - 1 + trackQueue.length) % trackQueue.length;
    setQueueIdx(prev);
    playTrack(trackQueue[prev], trackQueue, prev);
  };

  const openTipModal = (track: Track) => {
    setTipTarget(track);
    setTipAmount(1);
    tipIdempotencyKeyRef.current = `music-tip-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    setTipModalVisible(true);
  };

  const sendTip = async () => {
    if (!tipTarget || !wallet.address) return;
    const idempotencyKey = tipIdempotencyKeyRef.current ||
      `music-tip-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    tipIdempotencyKeyRef.current = idempotencyKey;
    try {
      const signed = await buildWalletV1SignedRequest('tip', {
        track_id: tipTarget.id,
        amount: tipAmount,
        token_symbol: 'THR',
        idempotency_key: idempotencyKey,
      });
      await postJSON('/api/v1/music/tip', {
        ...signed,
        address: wallet.address,
        from_address: wallet.address,
        track_id: tipTarget.id,
        amount: tipAmount,
        token_symbol: 'THR',
        idempotency_key: idempotencyKey,
      });
    } catch (error) {
      Alert.alert('Tip failed', error instanceof Error ? error.message : 'The tip was not sent.');
      return;
    }
    tipIdempotencyKeyRef.current = null;
    setTipModalVisible(false);
  };

  // ── Render Helpers ───────────────────────────────────────────────────────────

  const renderTrack = ({ item, index }: { item: Track; index: number }) => {
    const isCurrent = currentTrack?.id === item.id;
    const coverUri = resolveMediaUrl(item.cover_url);
    const isOffline = offlineTracks.some((offlineTrack) => offlineTrack.id === item.id);
    const isCached = cachedTrackIds.includes(item.id);
    const offlineBusy = musicAction === `offline:${item.id}`;
    return (
      <TouchableOpacity
        style={[styles.trackRow, isCurrent && styles.trackRowActive]}
        onPress={() => playTrack(item, activeTab === 'offline' ? offlineTracks : tracks, index)}
        activeOpacity={0.7}
      >
        <View style={styles.trackNumber}>
          {isCurrent && isPlaying ? (
            <Animated.View style={{ transform: [{ scale: pulseAnim }] }}>
              <Ionicons name="musical-notes" size={18} color={COLORS.gold} />
            </Animated.View>
          ) : coverUri ? (
            <Image source={{ uri: coverUri }} style={styles.trackCover} />
          ) : (
            <Text style={styles.trackNumText}>{index + 1}</Text>
          )}
        </View>
        <View style={styles.trackInfo}>
          <Text style={[styles.trackTitle, isCurrent && { color: COLORS.gold }]} numberOfLines={1}>
            {item.title}
          </Text>
          <Text style={styles.trackArtist} numberOfLines={1}>{item.artist_name ?? 'Unknown'}</Text>
          {item.genre ? <Text style={styles.trackGenre}>{item.genre}</Text> : null}
        </View>
        <View style={styles.trackMeta}>
          <View style={styles.trackStats}>
            <Ionicons name="play" size={10} color={COLORS.textMuted} />
            <Text style={styles.trackPlays}>{formatNumber(item.play_count)}</Text>
          </View>
          <View style={styles.trackActions}>
            <TouchableOpacity
              style={[styles.trackActionBtn, isOffline && styles.trackActionBtnActive]}
              onPress={() => { void toggleOffline(item); }}
              disabled={offlineBusy}
              accessibilityLabel={isCached
                ? 'Remove from offline library'
                : isOffline
                  ? 'Download for offline playback'
                  : 'Save for offline playback'}
            >
              {offlineBusy ? (
                <ActivityIndicator size="small" color={COLORS.gold} />
              ) : (
                <Ionicons
                  name={isCached ? 'cloud-done' : isOffline ? 'cloud-download-outline' : 'cloud-outline'}
                  size={15}
                  color={isCached ? COLORS.success : isOffline ? COLORS.gold : COLORS.textSecondary}
                />
              )}
            </TouchableOpacity>
            <TouchableOpacity
              style={styles.trackActionBtn}
              onPress={() => openPlaylistPicker(item)}
              accessibilityLabel="Add track to playlist"
            >
              <Ionicons name="add-circle-outline" size={15} color={COLORS.primaryLight} />
            </TouchableOpacity>
          </View>
        </View>
        <TouchableOpacity style={styles.tipBtn} onPress={() => openTipModal(item)}>
          <Ionicons name="heart" size={16} color={COLORS.gold} />
          <Text style={styles.tipBtnText}>{(item.tips_total ?? 0).toFixed(1)}</Text>
        </TouchableOpacity>
      </TouchableOpacity>
    );
  };

  const renderPlaylist = ({ item }: { item: Playlist }) => {
    const deleteBusy = musicAction === `playlist:delete:${item.id}`;
    return (
      <TouchableOpacity
        style={styles.playlistCard}
        activeOpacity={0.7}
        onPress={() => {
          setPlaylistDetails(item);
          setPlaylistDetailsVisible(true);
        }}
      >
        <LinearGradient
          colors={['#2A1A4A', '#1A1A33']}
          style={styles.playlistGradient}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 1 }}
        >
          <View style={styles.playlistIconRow}>
            <Ionicons name="musical-notes" size={32} color={COLORS.primaryLight} />
            <TouchableOpacity
              style={styles.playlistDeleteBtn}
              onPress={() => confirmDeletePlaylist(item)}
              disabled={deleteBusy}
              accessibilityLabel="Delete playlist"
            >
              {deleteBusy ? (
                <ActivityIndicator size="small" color={COLORS.textSecondary} />
              ) : (
                <Ionicons name="trash-outline" size={16} color={COLORS.textSecondary} />
              )}
            </TouchableOpacity>
          </View>
          <Text style={styles.playlistName} numberOfLines={1}>{item.name || item.title || 'Untitled'}</Text>
          <Text style={styles.playlistMeta}>
            {item.track_count ?? item.track_ids?.length ?? 0} tracks · Tap to manage
          </Text>
        </LinearGradient>
      </TouchableOpacity>
    );
  };

  const renderEarnings = () => (
    <ScrollView style={styles.earningsContainer}>
      <LinearGradient colors={['#2A1A0A', '#1A1A33']} style={styles.earningsCard}>
        <Text style={styles.earningsLabel}>Total Earned</Text>
        <Text style={styles.earningsAmount}>
          {(artistStats.total_earnings_thr ?? 0).toFixed(4)} THR
        </Text>
        {artistName ? (
          <Text style={styles.artistNameLabel}>{artistName}</Text>
        ) : null}
        <View style={styles.earningsGrid}>
          <View style={styles.earningStat}>
            <Ionicons name="play-circle" size={24} color={COLORS.info} />
            <Text style={styles.earningStatVal}>{formatNumber(artistStats.total_plays)}</Text>
            <Text style={styles.earningStatLabel}>Total Plays</Text>
          </View>
          <View style={styles.earningStat}>
            <Ionicons name="disc" size={24} color={COLORS.primary} />
            <Text style={styles.earningStatVal}>{artistStats.total_tracks ?? 0}</Text>
            <Text style={styles.earningStatLabel}>Tracks</Text>
          </View>
          <View style={styles.earningStat}>
            <Ionicons name="cash-outline" size={24} color={COLORS.gold} />
            <Text style={styles.earningStatVal}>
              {(artistStats.total_earnings_thr ?? 0).toFixed(2)}
            </Text>
            <Text style={styles.earningStatLabel}>THR Earned</Text>
          </View>
        </View>
      </LinearGradient>

      <Text style={styles.sectionTitle}>Decent Music Network</Text>
      <View style={styles.decentCard}>
        <Ionicons name="globe-outline" size={24} color={COLORS.primary} />
        <View style={{ flex: 1, marginLeft: SPACING.md }}>
          <Text style={styles.decentTitle}>80/10/10 Revenue Split</Text>
          <Text style={styles.decentDesc}>
            80% to artists, 10% to network, 10% to AI/T2E rewards.
            Artists earn directly via THR with every play and tip.
          </Text>
        </View>
      </View>
      <View style={styles.decentCard}>
        <Ionicons name="flash-outline" size={24} color={COLORS.gold} />
        <View style={{ flex: 1, marginLeft: SPACING.md }}>
          <Text style={styles.decentTitle}>ACIC-Powered Streaming</Text>
          <Text style={styles.decentDesc}>
            Music streams routed through Thronos ACIC nodes for ultra-low latency
            playback. Background playback with CarPlay/Android Auto support.
          </Text>
        </View>
      </View>
      <View style={styles.decentCard}>
        <Ionicons name="radio-outline" size={24} color={COLORS.success} />
        <View style={{ flex: 1, marginLeft: SPACING.md }}>
          <Text style={styles.decentTitle}>WhisperNote Integration</Text>
          <Text style={styles.decentDesc}>
            Audio-encoded transaction data via WhisperNote. Every play is an on-chain
            micro-transaction with full transparency.
          </Text>
        </View>
      </View>
    </ScrollView>
  );

  const renderOffline = () => (
    <FlatList
      key="offline-list"
      data={offlineTracks}
      keyExtractor={(t) => t.id}
      renderItem={renderTrack}
      contentContainerStyle={styles.list}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.gold} />}
      ListEmptyComponent={
        <View style={styles.center}>
          <Ionicons name="cloud-download-outline" size={56} color={COLORS.textMuted} />
          <Text style={styles.emptyText}>No offline tracks</Text>
          <Text style={styles.emptySubText}>Saved tracks are encrypted on this device for offline playback.</Text>
        </View>
      }
    />
  );

  const tabs: { key: TabType; label: string; icon: keyof typeof Ionicons.glyphMap }[] = [
    { key: 'tracks', label: 'Tracks', icon: 'musical-notes' },
    { key: 'playlists', label: 'Playlists', icon: 'list' },
    { key: 'earnings', label: 'Earnings', icon: 'cash-outline' },
    { key: 'offline', label: 'Offline', icon: 'cloud-download-outline' },
  ];

  // Compute real progress percentage
  const progressPercent = duration > 0
    ? `${((position / duration) * 100).toFixed(1)}%` as any
    : '0%';

  return (
    <SafeAreaView style={styles.container} edges={['top']}>
      {/* Header */}
      <View style={styles.header}>
        <TouchableOpacity onPress={() => navigation.goBack()} style={styles.backBtn}>
          <Ionicons name="chevron-back" size={24} color={COLORS.text} />
        </TouchableOpacity>
        <Text style={styles.title}>Decent Music</Text>
        <View style={styles.headerRight}>
          <TouchableOpacity
            style={[styles.carModeBtn, isCarMode && styles.carModeBtnActive]}
            onPress={() => setIsCarMode(!isCarMode)}
          >
            <Ionicons name="car" size={18} color={isCarMode ? COLORS.gold : COLORS.textMuted} />
          </TouchableOpacity>
          <TouchableOpacity style={styles.uploadHeaderBtn} onPress={openArtistStudio}>
            <Ionicons name="cloud-upload-outline" size={20} color={COLORS.gold} />
          </TouchableOpacity>
          <TouchableOpacity>
            <Ionicons name="search" size={22} color={COLORS.textSecondary} />
          </TouchableOpacity>
        </View>
      </View>

      {/* CarPlay / Android Auto Mode Banner */}
      {isCarMode && (
        <View style={styles.carBanner}>
          <Ionicons name="car" size={16} color={COLORS.gold} />
          <Text style={styles.carBannerText}>
            {Platform.OS === 'ios' ? 'CarPlay' : 'Android Auto'} Mode
          </Text>
          {gpsEnabled && (
            <>
              <View style={styles.gpsDot} />
              <Text style={styles.carBannerText}>GPS Active</Text>
            </>
          )}
        </View>
      )}

      {/* Tab Bar */}
      <View style={styles.tabBar}>
        {tabs.map((tab) => (
          <TouchableOpacity
            key={tab.key}
            style={[styles.tab, activeTab === tab.key && styles.tabActive]}
            onPress={() => setActiveTab(tab.key)}
          >
            <Ionicons
              name={tab.icon}
              size={16}
              color={activeTab === tab.key ? COLORS.gold : COLORS.textMuted}
            />
            <Text style={[styles.tabText, activeTab === tab.key && styles.tabTextActive]}>
              {tab.label}
            </Text>
          </TouchableOpacity>
        ))}
      </View>

      {/* Content */}
      {loading ? (
        <View style={styles.center}><ActivityIndicator color={COLORS.gold} size="large" /></View>
      ) : activeTab === 'tracks' ? (
        <FlatList
          key="tracks-list"
          data={tracks}
          keyExtractor={(t) => t.id}
          renderItem={renderTrack}
          contentContainerStyle={styles.list}
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} tintColor={COLORS.gold} />}
          ListEmptyComponent={
            <View style={styles.center}>
              <Ionicons name="musical-notes-outline" size={56} color={COLORS.textMuted} />
              <Text style={styles.emptyText}>No tracks available</Text>
              <Text style={styles.emptySubText}>Pull to refresh or check back later</Text>
            </View>
          }
        />
      ) : activeTab === 'playlists' ? (
        <FlatList
          key="playlists-grid"
          data={playlists}
          keyExtractor={(p) => p.id}
          renderItem={renderPlaylist}
          numColumns={2}
          columnWrapperStyle={{ gap: SPACING.sm }}
          contentContainerStyle={styles.list}
          ListHeaderComponent={(
            <View style={styles.playlistComposer}>
              <Text style={styles.playlistComposerTitle}>Your signed music library</Text>
              <Text style={styles.playlistComposerSubtitle}>
                Create a playlist here, then add tracks from the Tracks tab. Every write is signed by Wallet V1.
              </Text>
              <View style={styles.playlistCreateRow}>
                <TextInput
                  style={[styles.uploadInput, styles.playlistTitleInput]}
                  value={playlistTitle}
                  onChangeText={setPlaylistTitle}
                  placeholder="Playlist name"
                  placeholderTextColor={COLORS.textMuted}
                  editable={musicAction === null}
                  returnKeyType="done"
                  onSubmitEditing={() => { void createPlaylist(); }}
                />
                <TouchableOpacity
                  style={[styles.playlistCreateBtn, musicAction === 'playlist:create' && styles.uploadSubmitBtnDisabled]}
                  onPress={() => { void createPlaylist(); }}
                  disabled={musicAction !== null}
                >
                  {musicAction === 'playlist:create' ? (
                    <ActivityIndicator size="small" color={COLORS.background} />
                  ) : (
                    <Ionicons name="add" size={20} color={COLORS.background} />
                  )}
                  <Text style={styles.playlistCreateBtnText}>Create</Text>
                </TouchableOpacity>
              </View>
            </View>
          )}
          ListEmptyComponent={
            <View style={styles.center}>
              <Ionicons name="list-outline" size={56} color={COLORS.textMuted} />
              <Text style={styles.emptyText}>No playlists yet</Text>
              <Text style={styles.emptySubText}>Create one above to organise your music.</Text>
            </View>
          }
        />
      ) : activeTab === 'earnings' ? (
        renderEarnings()
      ) : (
        renderOffline()
      )}

      {/* Now Playing Bar */}
      {currentTrack && (
        <View style={styles.nowPlaying}>
          {/* Real progress bar */}
          <View style={[styles.progressBar, { width: progressPercent }]} />
          <Animated.View style={[styles.nowPlayingContent, { transform: [{ scale: pulseAnim }] }]}>
            <View style={styles.nowPlayingInfo}>
              <Text style={styles.nowPlayingTitle} numberOfLines={1}>{currentTrack.title}</Text>
              <Text style={styles.nowPlayingArtist} numberOfLines={1}>
                {currentTrack.artist_name ?? 'Unknown'}
              </Text>
              <Text style={styles.timeText}>
                {formatDuration(Math.floor(position / 1000))} / {formatDuration(Math.floor(duration / 1000))}
              </Text>
            </View>
            <View style={styles.nowPlayingControls}>
              {gpsEnabled && sessionId && (
                <View style={styles.gpsIndicator}>
                  <Ionicons name="navigate" size={12} color={COLORS.success} />
                </View>
              )}
              <TouchableOpacity onPress={playPrev}>
                <Ionicons name="play-skip-back" size={20} color={COLORS.text} />
              </TouchableOpacity>
              <TouchableOpacity onPress={togglePlayPause} style={styles.playPauseBtn}>
                {isLoading ? (
                  <ActivityIndicator size="small" color={COLORS.background} />
                ) : (
                  <Ionicons name={isPlaying ? 'pause' : 'play'} size={22} color={COLORS.background} />
                )}
              </TouchableOpacity>
              <TouchableOpacity onPress={playNext}>
                <Ionicons name="play-skip-forward" size={20} color={COLORS.text} />
              </TouchableOpacity>
            </View>
          </Animated.View>
        </View>
      )}

      {/* Artist upload modal.  Uploads are signed locally and begin as drafts. */}
      <Modal
        visible={artistStudioVisible}
        transparent
        animationType="slide"
        onRequestClose={() => { if (!uploading) setArtistStudioVisible(false); }}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.artistModal}>
            <ScrollView contentContainerStyle={styles.artistForm} keyboardShouldPersistTaps="handled">
              <View style={styles.artistModalHeader}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.artistModalTitle}>Artist Studio</Text>
                  <Text style={styles.artistModalSubtitle}>Signed locally • no private key leaves the device</Text>
                </View>
                <TouchableOpacity
                  disabled={uploading}
                  onPress={() => setArtistStudioVisible(false)}
                  style={styles.modalCloseBtn}
                >
                  <Ionicons name="close" size={22} color={COLORS.textSecondary} />
                </TouchableOpacity>
              </View>

              <View style={styles.artistServiceCard}>
                <View style={styles.serviceCardHeading}>
                  <Ionicons name="sparkles-outline" size={18} color={COLORS.gold} />
                  <Text style={styles.serviceCardTitle}>Artist Services</Text>
                </View>
                <Text style={styles.serviceCardText}>
                  Profile and song uploads are free. Videoclips and promotion require an active Artist Services subscription and payment before production starts.
                </Text>
                <View style={styles.serviceStatusRow}>
                  <Text style={styles.serviceStatusLabel}>Profile / uploads</Text>
                  <Text style={[styles.serviceStatusValue, { color: COLORS.success }]}>FREE</Text>
                </View>
                <View style={styles.serviceStatusRow}>
                  <Text style={styles.serviceStatusLabel}>Videoclip production</Text>
                  <Text style={styles.serviceStatusValue}>{artistServices?.studio.clip_production || 'subscription required'}</Text>
                </View>
                <View style={styles.serviceStatusRow}>
                  <Text style={styles.serviceStatusLabel}>Promotion</Text>
                  <Text style={styles.serviceStatusValue}>{artistServices?.studio.promotion || 'subscription required'}</Text>
                </View>
                <View style={styles.serviceStatusRow}>
                  <Text style={styles.serviceStatusLabel}>Event NFT tickets</Text>
                  <Text style={styles.serviceStatusValue}>{artistServices?.studio.event_nft_tickets || 'planned'}</Text>
                </View>
                <Text style={styles.serviceCardFootnote}>
                  {artistServices?.billing_enabled ? 'Billing is enabled for this artist.' : 'Billing catalogue only: no THR is charged from this screen yet.'}
                </Text>
                {artistPlans.slice(0, 3).map((plan) => (
                  <View key={plan.plan_id} style={styles.planRow}>
                    <View style={{ flex: 1 }}>
                      <Text style={styles.planName}>{plan.billing_period === 'none' ? 'Free profile & uploads' : `${plan.billing_period[0].toUpperCase()}${plan.billing_period.slice(1)} Artist Services`}</Text>
                      <Text style={styles.planDescription} numberOfLines={2}>{plan.description}</Text>
                      {!!formatArtistPlanPayments(plan) && <Text style={styles.planPayment} numberOfLines={2}>Pay: {formatArtistPlanPayments(plan)}</Text>}
                      {!!formatArtistPlanBenefits(plan) && <Text style={styles.planBenefits} numberOfLines={3}>Benefits: {formatArtistPlanBenefits(plan)}</Text>}
                    </View>
                    <Text style={[styles.planAvailability, plan.availability === 'available' ? { color: COLORS.success } : { color: COLORS.warning }]}>
                      {plan.price.status === 'free' ? 'FREE' : plan.price.amount == null ? plan.availability === 'planned' ? 'PLANNED' : 'QUOTE' : `${plan.price.amount} ${plan.price.currency}`}
                    </Text>
                  </View>
                ))}
              </View>

              <View style={styles.clipRequestCard}>
                <View style={styles.serviceCardHeading}>
                  <Ionicons name="videocam-outline" size={18} color={COLORS.primaryLight} />
                  <Text style={styles.serviceCardTitle}>Request a videoclip quote</Text>
                </View>
                <Text style={styles.serviceCardText}>
                  This creates a quote request only. It does not debit THR, create a ledger entry, or dispatch a rig.
                </Text>
                {artistTracks.length ? (
                  <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.clipTrackPicker}>
                    {artistTracks.map((track) => (
                      <TouchableOpacity
                        key={track.id}
                        style={[styles.clipTrackChip, clipTrackId === track.id && styles.clipTrackChipActive]}
                        onPress={() => {
                          setClipTrackId(track.id);
                          if (!clipTitle.trim()) setClipTitle(`${track.title} — Official Videoclip`);
                        }}
                        disabled={clipSubmitting}
                      >
                        <Ionicons name="musical-note" size={14} color={clipTrackId === track.id ? COLORS.background : COLORS.primaryLight} />
                        <Text style={[styles.clipTrackChipText, clipTrackId === track.id && styles.clipTrackChipTextActive]} numberOfLines={1}>{track.title}</Text>
                      </TouchableOpacity>
                    ))}
                  </ScrollView>
                ) : (
                  <Text style={styles.serviceCardFootnote}>Upload a track first; it will appear here for a videoclip request.</Text>
                )}
                <TextInput
                  style={styles.uploadInput}
                  value={clipTitle}
                  onChangeText={setClipTitle}
                  placeholder="Videoclip title"
                  placeholderTextColor={COLORS.textMuted}
                  editable={!clipSubmitting}
                />
                <TextInput
                  style={[styles.uploadInput, styles.uploadMultiline]}
                  value={clipBrief}
                  onChangeText={setClipBrief}
                  placeholder="Creative brief (at least 10 characters)"
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                  editable={!clipSubmitting}
                />
                <TextInput
                  style={[styles.uploadInput, styles.uploadMultiline]}
                  value={clipNotes}
                  onChangeText={setClipNotes}
                  placeholder="Notes / references (optional)"
                  placeholderTextColor={COLORS.textMuted}
                  multiline
                  editable={!clipSubmitting}
                />
                {clipError ? <Text style={styles.clipError}>{clipError}</Text> : null}
                {clipResult ? <Text style={styles.clipResult}>{clipResult}</Text> : null}
                <TouchableOpacity
                  style={[styles.clipRequestBtn, (clipSubmitting || !artistTracks.length) && styles.uploadSubmitBtnDisabled]}
                  onPress={submitClipOrder}
                  disabled={clipSubmitting || !artistTracks.length}
                >
                  {clipSubmitting ? <ActivityIndicator color={COLORS.background} /> : <Ionicons name="document-text-outline" size={18} color={COLORS.background} />}
                  <Text style={styles.uploadSubmitText}>{clipSubmitting ? 'Sending request…' : 'Request quote'}</Text>
                </TouchableOpacity>
                {clipOrders.length ? (
                  <View style={styles.clipOrdersBox}>
                    <Text style={styles.clipOrdersTitle}>Your recent Studio requests</Text>
                    {clipOrders.map((order) => (
                      <View key={order.order_id} style={styles.clipOrderRow}>
                        <Text style={styles.clipOrderTitle} numberOfLines={1}>{order.title || order.track_title || 'Videoclip'}</Text>
                        <Text style={styles.clipOrderMeta}>{order.production_status} · {order.quote_status} · {order.payment_status}</Text>
                      </View>
                    ))}
                  </View>
                ) : null}
              </View>

              <Text style={styles.uploadLabel}>Artist / project name</Text>
              <TextInput
                style={styles.uploadInput}
                value={artistFormName}
                onChangeText={setArtistFormName}
                placeholder="Your artist name"
                placeholderTextColor={COLORS.textMuted}
                editable={!uploading}
              />

              <Text style={styles.uploadLabel}>Bio (optional)</Text>
              <TextInput
                style={[styles.uploadInput, styles.uploadMultiline]}
                value={artistBio}
                onChangeText={setArtistBio}
                placeholder="A short artist bio"
                placeholderTextColor={COLORS.textMuted}
                multiline
                editable={!uploading}
              />

              <Text style={styles.uploadLabel}>Track title</Text>
              <TextInput
                style={styles.uploadInput}
                value={uploadTitle}
                onChangeText={setUploadTitle}
                placeholder="Track title"
                placeholderTextColor={COLORS.textMuted}
                editable={!uploading}
              />

              <View style={styles.uploadTwoColumns}>
                <View style={{ flex: 1 }}>
                  <Text style={styles.uploadLabel}>Genre</Text>
                  <TextInput
                    style={styles.uploadInput}
                    value={uploadGenre}
                    onChangeText={setUploadGenre}
                    placeholder="Genre"
                    placeholderTextColor={COLORS.textMuted}
                    editable={!uploading}
                  />
                </View>
                <View style={{ flex: 1 }}>
                  <Text style={styles.uploadLabel}>Visibility</Text>
                  <View style={styles.statusRow}>
                    {(['draft', 'published'] as const).map((status) => (
                      <TouchableOpacity
                        key={status}
                        disabled={uploading}
                        style={[styles.statusBtn, uploadStatus === status && styles.statusBtnActive]}
                        onPress={() => setUploadStatus(status)}
                      >
                        <Text style={[styles.statusBtnText, uploadStatus === status && styles.statusBtnTextActive]}>
                          {status === 'draft' ? 'Draft' : 'Live'}
                        </Text>
                      </TouchableOpacity>
                    ))}
                  </View>
                </View>
              </View>

              <Text style={styles.uploadLabel}>Description (optional)</Text>
              <TextInput
                style={[styles.uploadInput, styles.uploadMultiline]}
                value={uploadDescription}
                onChangeText={setUploadDescription}
                placeholder="Description or release notes"
                placeholderTextColor={COLORS.textMuted}
                multiline
                editable={!uploading}
              />

              <TouchableOpacity
                disabled={uploading}
                style={styles.filePicker}
                onPress={() => pickMusicAsset('audio')}
              >
                <Ionicons name="musical-note" size={20} color={COLORS.gold} />
                <View style={{ flex: 1 }}>
                  <Text style={styles.filePickerText}>Choose audio</Text>
                  <Text style={styles.fileName} numberOfLines={1}>
                    {audioAsset?.name || 'MP3, WAV, OGG, FLAC or M4A'}
                  </Text>
                </View>
                <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
              </TouchableOpacity>

              <TouchableOpacity
                disabled={uploading}
                style={styles.filePicker}
                onPress={() => pickMusicAsset('cover')}
              >
                <Ionicons name="image-outline" size={20} color={COLORS.primaryLight} />
                <View style={{ flex: 1 }}>
                  <Text style={styles.filePickerText}>Choose cover (optional)</Text>
                  <Text style={styles.fileName} numberOfLines={1}>
                    {coverAsset?.name || 'JPG, PNG or WEBP'}
                  </Text>
                </View>
                <Ionicons name="chevron-forward" size={18} color={COLORS.textMuted} />
              </TouchableOpacity>

              <TouchableOpacity
                disabled={uploading}
                style={[styles.uploadSubmitBtn, uploading && styles.uploadSubmitBtnDisabled]}
                onPress={submitArtistUpload}
              >
                {uploading ? <ActivityIndicator color={COLORS.background} /> : <Ionicons name="cloud-upload" size={18} color={COLORS.background} />}
                <Text style={styles.uploadSubmitText}>{uploading ? 'Signing and uploading…' : 'Sign & upload track'}</Text>
              </TouchableOpacity>

              <Text style={styles.uploadFootnote}>
                The server validates ownership, media type, size and replay protection. No reward or ledger transaction is created by this upload.
              </Text>
            </ScrollView>
          </View>
        </View>
      </Modal>

      {/* Playlist picker */}
      <Modal
        visible={playlistPickerVisible}
        transparent
        animationType="slide"
        onRequestClose={() => {
          setPlaylistPickerVisible(false);
          setPlaylistTargetTrack(null);
        }}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.musicActionModal}>
            <View style={styles.artistModalHeader}>
              <View style={{ flex: 1 }}>
                <Text style={styles.artistModalTitle}>Add to playlist</Text>
                <Text style={styles.artistModalSubtitle} numberOfLines={1}>
                  {playlistTargetTrack?.title || 'Selected track'}
                </Text>
              </View>
              <TouchableOpacity
                onPress={() => {
                  setPlaylistPickerVisible(false);
                  setPlaylistTargetTrack(null);
                }}
                style={styles.modalCloseBtn}
              >
                <Ionicons name="close" size={22} color={COLORS.textSecondary} />
              </TouchableOpacity>
            </View>
            <ScrollView contentContainerStyle={styles.musicActionList}>
              {playlists.map((playlist) => {
                const actionKey = `playlist:add:${playlist.id}:${playlistTargetTrack?.id}`;
                const alreadyAdded = Boolean(
                  playlistTargetTrack?.id && playlist.track_ids?.includes(playlistTargetTrack.id),
                );
                return (
                  <TouchableOpacity
                    key={playlist.id}
                    style={[styles.musicActionRow, alreadyAdded && styles.musicActionRowDisabled]}
                    onPress={() => { if (!alreadyAdded) void addTrackToPlaylist(playlist); }}
                    disabled={alreadyAdded || musicAction !== null}
                  >
                    <Ionicons name={alreadyAdded ? 'checkmark-circle' : 'list'} size={20} color={alreadyAdded ? COLORS.success : COLORS.primaryLight} />
                    <Text style={styles.musicActionRowText} numberOfLines={1}>
                      {playlist.name || playlist.title || 'Untitled playlist'}
                    </Text>
                    {musicAction === actionKey ? (
                      <ActivityIndicator size="small" color={COLORS.gold} />
                    ) : (
                      <Text style={styles.musicActionRowMeta}>{alreadyAdded ? 'Added' : 'Add'}</Text>
                    )}
                  </TouchableOpacity>
                );
              })}
            </ScrollView>
          </View>
        </View>
      </Modal>

      {/* Playlist details / remove-track view */}
      <Modal
        visible={playlistDetailsVisible}
        transparent
        animationType="slide"
        onRequestClose={() => setPlaylistDetailsVisible(false)}
      >
        <View style={styles.modalOverlay}>
          <View style={styles.musicActionModal}>
            <View style={styles.artistModalHeader}>
              <View style={{ flex: 1 }}>
                <Text style={styles.artistModalTitle}>{playlistDetails?.name || playlistDetails?.title || 'Playlist'}</Text>
                <Text style={styles.artistModalSubtitle}>Manage tracks in this playlist</Text>
              </View>
              <TouchableOpacity onPress={() => setPlaylistDetailsVisible(false)} style={styles.modalCloseBtn}>
                <Ionicons name="close" size={22} color={COLORS.textSecondary} />
              </TouchableOpacity>
            </View>
            <ScrollView contentContainerStyle={styles.musicActionList}>
              {playlistDetails?.track_ids?.length ? playlistDetails.track_ids.map((trackId) => {
                const track = tracks.find((candidate) => candidate.id === trackId);
                const actionKey = `playlist:remove:${playlistDetails.id}:${trackId}`;
                return (
                  <View key={trackId} style={styles.musicActionRow}>
                    <Ionicons name="musical-note" size={20} color={COLORS.gold} />
                    <Text style={styles.musicActionRowText} numberOfLines={1}>
                      {track?.title || trackId}
                    </Text>
                    <TouchableOpacity
                      style={styles.removeTrackBtn}
                      onPress={() => { void removeTrackFromPlaylist(playlistDetails, trackId); }}
                      disabled={musicAction !== null}
                      accessibilityLabel="Remove track from playlist"
                    >
                      {musicAction === actionKey ? (
                        <ActivityIndicator size="small" color={COLORS.textSecondary} />
                      ) : (
                        <Ionicons name="remove-circle-outline" size={20} color={COLORS.textSecondary} />
                      )}
                    </TouchableOpacity>
                  </View>
                );
              }) : (
                <View style={styles.modalEmptyState}>
                  <Ionicons name="musical-notes-outline" size={36} color={COLORS.textMuted} />
                  <Text style={styles.emptySubText}>No tracks in this playlist yet.</Text>
                </View>
              )}
            </ScrollView>
          </View>
        </View>
      </Modal>

      {/* Tip Modal */}
      <Modal visible={tipModalVisible} transparent animationType="fade">
        <View style={styles.modalOverlay}>
          <View style={styles.tipModal}>
            <Text style={styles.tipModalTitle}>Tip Artist</Text>
            <Text style={styles.tipModalArtist}>{tipTarget?.artist_name ?? 'Unknown'}</Text>
            <Text style={styles.tipModalTrack}>&quot;{tipTarget?.title}&quot;</Text>

            <View style={styles.tipAmounts}>
              {[1, 5, 10, 25].map((amt) => (
                <TouchableOpacity
                  key={amt}
                  style={[styles.tipAmountBtn, tipAmount === amt && styles.tipAmountBtnActive]}
                  onPress={() => setTipAmount(amt)}
                >
                  <Text style={[styles.tipAmountText, tipAmount === amt && styles.tipAmountTextActive]}>
                    {amt} THR
                  </Text>
                </TouchableOpacity>
              ))}
            </View>

            <View style={styles.tipModalActions}>
              <TouchableOpacity style={styles.tipCancelBtn} onPress={() => setTipModalVisible(false)}>
                <Text style={styles.tipCancelText}>Cancel</Text>
              </TouchableOpacity>
              <TouchableOpacity style={styles.tipSendBtn} onPress={sendTip}>
                <Ionicons name="heart" size={16} color="#FFF" />
                <Text style={styles.tipSendText}>Send {tipAmount} THR</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
    </SafeAreaView>
  );
}

// ── Styles ───────────────────────────────────────────────────────────────────

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: COLORS.background },
  header: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
    paddingHorizontal: SPACING.lg, paddingVertical: SPACING.md,
  },
  backBtn: { padding: SPACING.xs },
  title: { fontSize: FONT_SIZES.xxl, fontWeight: '700', color: COLORS.text, flex: 1 },
  headerRight: { flexDirection: 'row', alignItems: 'center', gap: SPACING.sm },
  carModeBtn: { padding: 6, borderRadius: BORDER_RADIUS.sm },
  carModeBtnActive: { backgroundColor: COLORS.gold + '20' },
  uploadHeaderBtn: {
    padding: 6, borderRadius: BORDER_RADIUS.sm, backgroundColor: COLORS.gold + '12',
    borderWidth: 1, borderColor: COLORS.gold + '35',
  },
  carBanner: {
    flexDirection: 'row', alignItems: 'center', gap: SPACING.xs,
    marginHorizontal: SPACING.lg, marginBottom: SPACING.sm,
    backgroundColor: COLORS.gold + '10', borderRadius: BORDER_RADIUS.md,
    paddingHorizontal: SPACING.md, paddingVertical: SPACING.xs,
    borderWidth: 1, borderColor: COLORS.gold + '30',
  },
  carBannerText: { fontSize: FONT_SIZES.xs, color: COLORS.gold, fontWeight: '600' },
  gpsDot: { width: 6, height: 6, borderRadius: 3, backgroundColor: COLORS.success, marginLeft: SPACING.sm },
  gpsIndicator: { marginRight: SPACING.xs },
  center: { flex: 1, justifyContent: 'center', alignItems: 'center', gap: SPACING.md, paddingHorizontal: SPACING.xl },
  emptyText: { fontSize: FONT_SIZES.lg, color: COLORS.textMuted, fontWeight: '600' },
  emptySubText: { fontSize: FONT_SIZES.sm, color: COLORS.textMuted, textAlign: 'center' },
  list: { paddingHorizontal: SPACING.lg, paddingBottom: 100 },

  // Tab Bar
  tabBar: { flexDirection: 'row', paddingHorizontal: SPACING.lg, marginBottom: SPACING.md, gap: SPACING.sm },
  tab: {
    flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center',
    paddingVertical: SPACING.sm, borderRadius: BORDER_RADIUS.lg, gap: 4,
    backgroundColor: COLORS.surface,
  },
  tabActive: { backgroundColor: COLORS.gold + '20', borderWidth: 1, borderColor: COLORS.gold + '40' },
  tabText: { fontSize: FONT_SIZES.xs, color: COLORS.textMuted, fontWeight: '500' },
  tabTextActive: { color: COLORS.gold },

  // Track Row
  trackRow: {
    flexDirection: 'row', alignItems: 'center',
    backgroundColor: COLORS.surface, borderRadius: BORDER_RADIUS.lg,
    padding: SPACING.md, marginBottom: SPACING.sm,
    borderWidth: 1, borderColor: COLORS.border,
  },
  trackRowActive: { borderColor: COLORS.gold + '40', backgroundColor: COLORS.gold + '08' },
  trackNumber: { width: 40, height: 40, alignItems: 'center', justifyContent: 'center' },
  trackCover: { width: 40, height: 40, borderRadius: BORDER_RADIUS.sm },
  trackNumText: { fontSize: FONT_SIZES.sm, color: COLORS.textMuted, fontWeight: '600' },
  trackInfo: { flex: 1, marginLeft: SPACING.sm },
  trackTitle: { fontSize: FONT_SIZES.md, fontWeight: '600', color: COLORS.text },
  trackArtist: { fontSize: FONT_SIZES.xs, color: COLORS.textSecondary, marginTop: 2 },
  trackGenre: { fontSize: 10, color: COLORS.gold, marginTop: 2, opacity: 0.7 },
  trackMeta: { alignItems: 'flex-end', marginRight: SPACING.sm },
  trackDuration: { fontSize: FONT_SIZES.xs, color: COLORS.textMuted, fontFamily: 'monospace' },
  trackStats: { flexDirection: 'row', alignItems: 'center', gap: 3, marginTop: 2 },
  trackPlays: { fontSize: FONT_SIZES.xs, color: COLORS.textMuted },
  trackActions: { flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 5 },
  trackActionBtn: {
    width: 25, height: 25, borderRadius: BORDER_RADIUS.full,
    alignItems: 'center', justifyContent: 'center', backgroundColor: COLORS.background,
    borderWidth: 1, borderColor: COLORS.border,
  },
  trackActionBtnActive: { borderColor: COLORS.success + '70', backgroundColor: COLORS.success + '12' },
  tipBtn: {
    flexDirection: 'row', alignItems: 'center', gap: 4,
    backgroundColor: COLORS.gold + '15', paddingHorizontal: SPACING.sm, paddingVertical: 4,
    borderRadius: BORDER_RADIUS.full,
  },
  tipBtnText: { fontSize: FONT_SIZES.xs, color: COLORS.gold, fontWeight: '600' },

  // Playlist
  playlistCard: { flex: 1, marginBottom: SPACING.sm },
  playlistGradient: {
    padding: SPACING.lg, borderRadius: BORDER_RADIUS.lg, minHeight: 130,
    justifyContent: 'flex-end', gap: SPACING.xs,
  },
  playlistIconRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: SPACING.sm },
  playlistDeleteBtn: { padding: 6, borderRadius: BORDER_RADIUS.full, backgroundColor: COLORS.background + '55' },
  playlistName: { fontSize: FONT_SIZES.lg, fontWeight: '700', color: COLORS.text },
  playlistMeta: { fontSize: FONT_SIZES.xs, color: COLORS.textSecondary },
  playlistComposer: {
    backgroundColor: COLORS.surface, borderRadius: BORDER_RADIUS.lg, padding: SPACING.md,
    marginBottom: SPACING.md, borderWidth: 1, borderColor: COLORS.border,
  },
  playlistComposerTitle: { fontSize: FONT_SIZES.lg, fontWeight: '700', color: COLORS.text },
  playlistComposerSubtitle: { fontSize: FONT_SIZES.xs, color: COLORS.textSecondary, lineHeight: 17, marginTop: 4 },
  playlistCreateRow: { flexDirection: 'row', alignItems: 'center', gap: SPACING.sm, marginTop: SPACING.sm },
  playlistTitleInput: { flex: 1 },
  playlistCreateBtn: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 3,
    backgroundColor: COLORS.gold, borderRadius: BORDER_RADIUS.md, paddingHorizontal: SPACING.md,
    paddingVertical: SPACING.sm, minHeight: 42,
  },
  playlistCreateBtnText: { color: COLORS.background, fontSize: FONT_SIZES.sm, fontWeight: '800' },

  // Playlist/offline action modals
  musicActionModal: {
    width: SCREEN_W - 24, maxHeight: '78%', backgroundColor: COLORS.backgroundCard,
    borderRadius: BORDER_RADIUS.xl, borderWidth: 1, borderColor: COLORS.border,
    padding: SPACING.lg,
  },
  musicActionList: { gap: SPACING.sm, paddingBottom: SPACING.sm },
  musicActionRow: {
    flexDirection: 'row', alignItems: 'center', gap: SPACING.sm,
    backgroundColor: COLORS.surface, borderRadius: BORDER_RADIUS.md,
    paddingHorizontal: SPACING.md, paddingVertical: SPACING.md,
    borderWidth: 1, borderColor: COLORS.border,
  },
  musicActionRowDisabled: { opacity: 0.62 },
  musicActionRowText: { flex: 1, color: COLORS.text, fontSize: FONT_SIZES.md, fontWeight: '600' },
  musicActionRowMeta: { color: COLORS.textSecondary, fontSize: FONT_SIZES.xs, fontWeight: '600' },
  removeTrackBtn: { padding: 3 },
  modalEmptyState: { alignItems: 'center', gap: SPACING.sm, paddingVertical: SPACING.xl },

  // Earnings
  earningsContainer: { flex: 1, paddingHorizontal: SPACING.lg },
  earningsCard: {
    borderRadius: BORDER_RADIUS.lg, padding: SPACING.lg, marginBottom: SPACING.lg,
    borderWidth: 1, borderColor: COLORS.gold + '30',
  },
  earningsLabel: { fontSize: FONT_SIZES.sm, color: COLORS.textSecondary },
  earningsAmount: { fontSize: FONT_SIZES.xxxl, fontWeight: '800', color: COLORS.gold, marginTop: SPACING.xs },
  artistNameLabel: { fontSize: FONT_SIZES.md, color: COLORS.textSecondary, marginTop: SPACING.xs },
  earningsGrid: { flexDirection: 'row', justifyContent: 'space-around', marginTop: SPACING.lg },
  earningStat: { alignItems: 'center', gap: SPACING.xs },
  earningStatVal: { fontSize: FONT_SIZES.lg, fontWeight: '700', color: COLORS.text },
  earningStatLabel: { fontSize: FONT_SIZES.xs, color: COLORS.textMuted },

  sectionTitle: { fontSize: FONT_SIZES.xl, fontWeight: '700', color: COLORS.text, marginBottom: SPACING.md },
  decentCard: {
    flexDirection: 'row', backgroundColor: COLORS.surface, borderRadius: BORDER_RADIUS.lg,
    padding: SPACING.md, marginBottom: SPACING.sm, borderWidth: 1, borderColor: COLORS.border,
  },
  decentTitle: { fontSize: FONT_SIZES.md, fontWeight: '600', color: COLORS.text },
  decentDesc: { fontSize: FONT_SIZES.sm, color: COLORS.textSecondary, marginTop: 4, lineHeight: 18 },

  // Now Playing
  nowPlaying: {
    position: 'absolute', bottom: 0, left: 0, right: 0,
    backgroundColor: COLORS.backgroundCard, borderTopWidth: 1, borderTopColor: COLORS.border,
  },
  progressBar: {
    height: 2, backgroundColor: COLORS.gold,
  },
  nowPlayingContent: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between',
    paddingHorizontal: SPACING.lg, paddingVertical: SPACING.md,
  },
  nowPlayingInfo: { flex: 1 },
  nowPlayingTitle: { fontSize: FONT_SIZES.md, fontWeight: '600', color: COLORS.text },
  nowPlayingArtist: { fontSize: FONT_SIZES.xs, color: COLORS.textSecondary },
  nowPlayingControls: { flexDirection: 'row', alignItems: 'center', gap: SPACING.md },
  playPauseBtn: {
    width: 36, height: 36, borderRadius: BORDER_RADIUS.full,
    backgroundColor: COLORS.gold, justifyContent: 'center', alignItems: 'center',
  },
  timeText: { fontSize: FONT_SIZES.xs, color: COLORS.textMuted, fontFamily: 'monospace' },

  // Tip Modal
  modalOverlay: {
    flex: 1, backgroundColor: COLORS.overlay, justifyContent: 'center', alignItems: 'center',
  },
  tipModal: {
    width: SCREEN_W - 48, backgroundColor: COLORS.backgroundCard,
    borderRadius: BORDER_RADIUS.xl, padding: SPACING.lg,
    borderWidth: 1, borderColor: COLORS.border,
  },
  tipModalTitle: { fontSize: FONT_SIZES.xl, fontWeight: '700', color: COLORS.text, textAlign: 'center' },
  tipModalArtist: { fontSize: FONT_SIZES.lg, color: COLORS.gold, textAlign: 'center', marginTop: SPACING.sm },
  tipModalTrack: { fontSize: FONT_SIZES.sm, color: COLORS.textSecondary, textAlign: 'center', marginTop: 4 },
  tipAmounts: {
    flexDirection: 'row', justifyContent: 'center', gap: SPACING.sm, marginTop: SPACING.lg,
  },
  tipAmountBtn: {
    paddingHorizontal: SPACING.md, paddingVertical: SPACING.sm,
    borderRadius: BORDER_RADIUS.lg, backgroundColor: COLORS.surface,
    borderWidth: 1, borderColor: COLORS.border,
  },
  tipAmountBtnActive: { backgroundColor: COLORS.gold + '20', borderColor: COLORS.gold },
  tipAmountText: { fontSize: FONT_SIZES.md, fontWeight: '600', color: COLORS.textSecondary },
  tipAmountTextActive: { color: COLORS.gold },
  tipModalActions: { flexDirection: 'row', gap: SPACING.sm, marginTop: SPACING.lg },
  tipCancelBtn: {
    flex: 1, paddingVertical: SPACING.md, borderRadius: BORDER_RADIUS.lg,
    backgroundColor: COLORS.surface, alignItems: 'center',
  },
  tipCancelText: { fontSize: FONT_SIZES.md, color: COLORS.textSecondary, fontWeight: '600' },
  tipSendBtn: {
    flex: 2, flexDirection: 'row', gap: SPACING.xs,
    paddingVertical: SPACING.md, borderRadius: BORDER_RADIUS.lg,
    backgroundColor: COLORS.gold, alignItems: 'center', justifyContent: 'center',
  },
  tipSendText: { fontSize: FONT_SIZES.md, color: COLORS.background, fontWeight: '700' },

  // Artist upload
  artistModal: {
    width: SCREEN_W - 24, maxHeight: '92%', backgroundColor: COLORS.backgroundCard,
    borderRadius: BORDER_RADIUS.xl, borderWidth: 1, borderColor: COLORS.border,
  },
  artistForm: { padding: SPACING.lg, paddingBottom: SPACING.xl },
  artistModalHeader: { flexDirection: 'row', alignItems: 'flex-start', marginBottom: SPACING.md },
  artistModalTitle: { fontSize: FONT_SIZES.xl, fontWeight: '800', color: COLORS.text },
  artistModalSubtitle: { fontSize: FONT_SIZES.xs, color: COLORS.textMuted, marginTop: 4 },
  modalCloseBtn: { padding: SPACING.xs },
  artistServiceCard: {
    backgroundColor: COLORS.surface, borderRadius: BORDER_RADIUS.lg,
    borderWidth: 1, borderColor: COLORS.gold + '35', padding: SPACING.md, marginBottom: SPACING.md,
  },
  clipRequestCard: {
    backgroundColor: COLORS.surface, borderRadius: BORDER_RADIUS.lg,
    borderWidth: 1, borderColor: COLORS.primaryLight + '35', padding: SPACING.md, marginBottom: SPACING.md,
  },
  serviceCardHeading: { flexDirection: 'row', alignItems: 'center', gap: SPACING.xs, marginBottom: SPACING.xs },
  serviceCardTitle: { color: COLORS.text, fontSize: FONT_SIZES.md, fontWeight: '800' },
  serviceCardText: { color: COLORS.textSecondary, fontSize: FONT_SIZES.xs, lineHeight: 17, marginBottom: SPACING.sm },
  serviceStatusRow: { flexDirection: 'row', justifyContent: 'space-between', gap: SPACING.sm, paddingVertical: 4 },
  serviceStatusLabel: { color: COLORS.textSecondary, fontSize: FONT_SIZES.xs },
  serviceStatusValue: { color: COLORS.warning, fontSize: FONT_SIZES.xs, fontWeight: '700', textTransform: 'uppercase' },
  serviceCardFootnote: { color: COLORS.textMuted, fontSize: FONT_SIZES.xs, lineHeight: 16, marginTop: SPACING.xs },
  planRow: { flexDirection: 'row', alignItems: 'center', gap: SPACING.sm, borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: SPACING.sm, marginTop: SPACING.sm },
  planName: { color: COLORS.text, fontSize: FONT_SIZES.xs, fontWeight: '700' },
  planDescription: { color: COLORS.textMuted, fontSize: 10, lineHeight: 14, marginTop: 2 },
  planPayment: { color: '#8ed6ff', fontSize: 10, lineHeight: 14, marginTop: 2 },
  planBenefits: { color: '#ffd36a', fontSize: 10, lineHeight: 14, marginTop: 2 },
  planAvailability: { fontSize: 10, fontWeight: '800' },
  clipTrackPicker: { gap: SPACING.sm, paddingVertical: SPACING.xs, marginBottom: SPACING.sm },
  clipTrackChip: { flexDirection: 'row', alignItems: 'center', gap: 4, maxWidth: 190, paddingHorizontal: SPACING.sm, paddingVertical: SPACING.sm, borderRadius: BORDER_RADIUS.full, backgroundColor: COLORS.background, borderWidth: 1, borderColor: COLORS.border },
  clipTrackChipActive: { backgroundColor: COLORS.primaryLight, borderColor: COLORS.primaryLight },
  clipTrackChipText: { color: COLORS.textSecondary, fontSize: FONT_SIZES.xs, fontWeight: '600' },
  clipTrackChipTextActive: { color: COLORS.background },
  clipRequestBtn: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: SPACING.sm, backgroundColor: COLORS.primaryLight, borderRadius: BORDER_RADIUS.lg, paddingVertical: SPACING.md, marginTop: SPACING.sm },
  clipError: { color: COLORS.error, fontSize: FONT_SIZES.xs, lineHeight: 16, marginTop: SPACING.sm },
  clipResult: { color: COLORS.success, fontSize: FONT_SIZES.xs, lineHeight: 16, marginTop: SPACING.sm },
  clipOrdersBox: { marginTop: SPACING.md, borderTopWidth: 1, borderTopColor: COLORS.border, paddingTop: SPACING.sm },
  clipOrdersTitle: { color: COLORS.text, fontSize: FONT_SIZES.xs, fontWeight: '700', marginBottom: SPACING.xs },
  clipOrderRow: { paddingVertical: SPACING.xs },
  clipOrderTitle: { color: COLORS.textSecondary, fontSize: FONT_SIZES.xs, fontWeight: '600' },
  clipOrderMeta: { color: COLORS.textMuted, fontSize: 10, marginTop: 2 },
  uploadLabel: { fontSize: FONT_SIZES.sm, color: COLORS.textSecondary, fontWeight: '600', marginTop: SPACING.sm, marginBottom: SPACING.xs },
  uploadInput: {
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
    borderRadius: BORDER_RADIUS.md, color: COLORS.text, paddingHorizontal: SPACING.md,
    paddingVertical: SPACING.sm, fontSize: FONT_SIZES.md,
  },
  uploadMultiline: { minHeight: 72, textAlignVertical: 'top' },
  uploadTwoColumns: { flexDirection: 'row', gap: SPACING.sm },
  statusRow: { flexDirection: 'row', gap: SPACING.xs, minHeight: 40, alignItems: 'center' },
  statusBtn: {
    flex: 1, paddingVertical: SPACING.sm, alignItems: 'center', borderRadius: BORDER_RADIUS.md,
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
  },
  statusBtnActive: { backgroundColor: COLORS.gold + '18', borderColor: COLORS.gold },
  statusBtnText: { color: COLORS.textMuted, fontSize: FONT_SIZES.xs, fontWeight: '600' },
  statusBtnTextActive: { color: COLORS.gold },
  filePicker: {
    flexDirection: 'row', alignItems: 'center', gap: SPACING.sm,
    backgroundColor: COLORS.surface, borderWidth: 1, borderColor: COLORS.border,
    borderRadius: BORDER_RADIUS.md, padding: SPACING.md, marginTop: SPACING.sm,
  },
  filePickerText: { color: COLORS.text, fontSize: FONT_SIZES.md, fontWeight: '600' },
  fileName: { color: COLORS.textMuted, fontSize: FONT_SIZES.xs, marginTop: 3 },
  uploadSubmitBtn: {
    flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: SPACING.sm,
    backgroundColor: COLORS.gold, borderRadius: BORDER_RADIUS.lg,
    paddingVertical: SPACING.md, marginTop: SPACING.lg,
  },
  uploadSubmitBtnDisabled: { opacity: 0.7 },
  uploadSubmitText: { color: COLORS.background, fontSize: FONT_SIZES.md, fontWeight: '800' },
  uploadFootnote: { color: COLORS.textMuted, fontSize: FONT_SIZES.xs, lineHeight: 16, textAlign: 'center', marginTop: SPACING.md },
});
