// The narration player: one audio element for the whole app, so playback
// carries on across pages and with the screen locked. Lock-screen and
// headset controls come from the Media Session API. The position is kept
// in this browser and on the server, so another device picks up from it.
import { reactive } from 'vue'
import { api, token } from './api.js'
import { prefs } from './prefs.js'

export const RATES = [0.75, 1, 1.25, 1.5, 1.75, 2]

export const player = reactive({
  paper: null, // { id, title, authors }
  playing: false,
  loading: false,
  time: 0,
  duration: 0,
  rate: 1,
  error: '',
})

let el = null
let savedLocally = 0
let savedRemotely = 0

function positionKey(id) {
  return `rs-audio-pos-${id}`
}

function localPosition(id) {
  try {
    return {
      seconds: Number(localStorage.getItem(positionKey(id)) || 0),
      at: Number(localStorage.getItem(`rs-audio-at-${id}`) || 0),
    }
  } catch {
    return { seconds: 0, at: 0 }
  }
}

function savePosition(remote = false) {
  if (!el || !player.paper || !el.duration) return
  const id = player.paper.id
  const finished = el.currentTime >= el.duration - 5
  const seconds = finished ? 0 : el.currentTime
  try {
    if (seconds > 5) localStorage.setItem(positionKey(id), String(seconds))
    else localStorage.removeItem(positionKey(id))
    localStorage.setItem(`rs-audio-at-${id}`, String(Date.now()))
  } catch {}
  savedLocally = Date.now()
  if (remote) {
    savedRemotely = Date.now()
    api(`/api/papers/${id}/audio/position`, { method: 'PUT', body: { seconds } }).catch(() => {})
  }
}

function announce() {
  if (!('mediaSession' in navigator) || !player.paper) return
  navigator.mediaSession.metadata = new MediaMetadata({
    title: player.paper.title || 'Paper',
    artist: (player.paper.authors || []).slice(0, 3).join(', '),
    album: 'ResearchShelf',
    artwork: [
      { src: '/icon-192.png', sizes: '192x192', type: 'image/png' },
      { src: '/icon-512.png', sizes: '512x512', type: 'image/png' },
    ],
  })
}

function reportPosition() {
  if (!('mediaSession' in navigator) || !el?.duration || !isFinite(el.duration)) return
  try {
    navigator.mediaSession.setPositionState({
      duration: el.duration,
      playbackRate: el.playbackRate,
      position: Math.min(el.currentTime, el.duration),
    })
  } catch {}
}

function element() {
  if (el) return el
  el = new Audio()
  el.preload = 'metadata'
  el.addEventListener('loadedmetadata', () => {
    player.duration = el.duration || 0
    player.loading = false
    reportPosition()
  })
  el.addEventListener('timeupdate', () => {
    player.time = el.currentTime
    const now = Date.now()
    if (now - savedLocally > 5000) savePosition(now - savedRemotely > 30000)
  })
  el.addEventListener('play', () => {
    player.playing = true
    if ('mediaSession' in navigator) navigator.mediaSession.playbackState = 'playing'
  })
  el.addEventListener('pause', () => {
    player.playing = false
    if ('mediaSession' in navigator) navigator.mediaSession.playbackState = 'paused'
    savePosition(true)
  })
  el.addEventListener('ended', () => savePosition(true))
  el.addEventListener('waiting', () => (player.loading = true))
  el.addEventListener('playing', () => (player.loading = false))
  el.addEventListener('ratechange', reportPosition)
  el.addEventListener('seeked', reportPosition)
  el.addEventListener('error', () => {
    player.loading = false
    player.playing = false
    player.error = "Couldn't play the narration."
  })
  if ('mediaSession' in navigator) {
    const actions = {
      play: () => el.play(),
      pause: () => el.pause(),
      stop: () => closePlayer(),
      seekbackward: (d) => skip(-(d.seekOffset || prefs.value.narration_skip_back_seconds)),
      seekforward: (d) => skip(d.seekOffset || prefs.value.narration_skip_forward_seconds),
      seekto: (d) => seek(d.seekTime),
    }
    for (const [name, run] of Object.entries(actions)) {
      try {
        navigator.mediaSession.setActionHandler(name, run)
      } catch {}
    }
  }
  window.addEventListener('pagehide', () => savePosition(true))
  return el
}

function metadataReady() {
  if (el.readyState >= 1) return Promise.resolve()
  return new Promise((resolve) => {
    const done = () => {
      el.removeEventListener('loadedmetadata', done)
      el.removeEventListener('error', done)
      resolve()
    }
    el.addEventListener('loadedmetadata', done)
    el.addEventListener('error', done)
  })
}

/** Put a paper's narration in the player at the place its listener left
 *  off, taking the more recently saved of this browser's position and the
 *  server's. Resolves once it can be seeked. */
export async function loadPaper(paper) {
  const audio = element()
  if (player.paper?.id === paper.id) return metadataReady()
  if (player.paper) savePosition(true)
  player.paper = { id: paper.id, title: paper.title, authors: paper.authors || [] }
  player.error = ''
  player.time = 0
  player.duration = 0
  player.loading = true
  player.rate = prefs.value.narration_speed || 1
  audio.src = `/api/papers/${paper.id}/audio/file?token=${encodeURIComponent(token.value)}`
  audio.playbackRate = player.rate
  announce()
  const [, remote] = await Promise.all([
    metadataReady(),
    api(`/api/papers/${paper.id}/audio/position`).catch(() => null),
  ])
  if (player.paper?.id !== paper.id) return
  const local = localPosition(paper.id)
  const remoteAt = remote?.updated_at ? Date.parse(`${remote.updated_at}Z`) : 0
  const start = remote && remoteAt > local.at ? remote.seconds : local.seconds
  if (start > 5 && audio.duration && start < audio.duration - 5) audio.currentTime = start
  audio.playbackRate = player.rate
}

export async function playPaper(paper, at = null) {
  // Start inside the tap that asked for it, or phones refuse to play.
  const audio = element()
  const fresh = player.paper?.id !== paper.id
  const loading = loadPaper(paper)
  if (!fresh || at === null) audio.play().catch(() => {})
  await loading
  if (at !== null && audio.duration) audio.currentTime = Math.min(Math.max(0, at), audio.duration)
  audio.play().catch(() => (player.error = 'Press play to start listening.'))
}

export function toggle() {
  if (!el || !player.paper) return
  if (el.paused) el.play().catch(() => {})
  else el.pause()
}

export function seek(seconds) {
  if (!el || !isFinite(seconds)) return
  el.currentTime = Math.min(Math.max(0, seconds), el.duration || Infinity)
  player.time = el.currentTime
}

export function skip(seconds) {
  if (el) seek(el.currentTime + seconds)
}

export function setRate(rate) {
  player.rate = rate
  if (el) el.playbackRate = rate
}

export function closePlayer() {
  if (!el) return
  savePosition(true)
  el.pause()
  el.removeAttribute('src')
  el.load()
  player.paper = null
  player.playing = false
  player.time = 0
  player.duration = 0
  if ('mediaSession' in navigator) {
    navigator.mediaSession.metadata = null
    navigator.mediaSession.playbackState = 'none'
  }
}

export function formatTime(seconds) {
  const total = Math.max(0, Math.floor(seconds || 0))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = String(total % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`
}
