<script setup>
import { computed } from 'vue'
import { prefs } from '../prefs.js'
import { RATES, closePlayer, formatTime, player, seek, setRate, skip, toggle } from '../player.js'

const progress = computed(() => (player.duration ? (player.time / player.duration) * 100 : 0))

function nextRate() {
  const index = RATES.indexOf(player.rate)
  setRate(RATES[(index + 1) % RATES.length])
}
</script>

<template>
  <aside v-if="player.paper" class="player" aria-label="Narration player">
    <input
      class="player-scrub" type="range" min="0" :max="player.duration || 0" step="1"
      :value="player.time" :style="{ '--played': `${progress}%` }"
      :disabled="!player.duration" aria-label="Position"
      :aria-valuetext="`${formatTime(player.time)} of ${formatTime(player.duration)}`"
      @input="seek(Number($event.target.value))"
    />
    <div class="player-row">
      <router-link :to="`/papers/${player.paper.id}`" class="player-title">
        <strong>{{ player.paper.title }}</strong>
        <span class="muted small">
          {{ player.error || `${formatTime(player.time)} / ${formatTime(player.duration)}` }}
        </span>
      </router-link>
      <div class="player-controls">
        <button
          class="btn btn-ghost player-skip" :aria-label="`Back ${prefs.narration_skip_back_seconds} seconds`"
          @click="skip(-prefs.narration_skip_back_seconds)"
        >⟲<span class="player-secs">{{ prefs.narration_skip_back_seconds }}</span></button>
        <button
          class="player-play" :class="{ loading: player.loading }"
          :aria-label="player.playing ? 'Pause' : 'Play'" @click="toggle()"
        >{{ player.playing ? '❚❚' : '▶' }}</button>
        <button
          class="btn btn-ghost player-skip" :aria-label="`Forward ${prefs.narration_skip_forward_seconds} seconds`"
          @click="skip(prefs.narration_skip_forward_seconds)"
        ><span class="player-secs">{{ prefs.narration_skip_forward_seconds }}</span>⟳</button>
      </div>
      <div class="player-side">
        <button class="btn btn-ghost player-rate" title="Playback speed" @click="nextRate()">
          {{ player.rate }}×
        </button>
        <button class="btn btn-ghost btn-icon" aria-label="Close the player" @click="closePlayer()">✕</button>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.player {
  position: fixed; left: 0; right: 0; bottom: 0; z-index: 40;
  background: var(--surface); border-top: 1px solid var(--border);
  box-shadow: 0 -6px 24px rgba(0, 0, 0, 0.08);
  padding-bottom: env(safe-area-inset-bottom);
}
.player-scrub {
  display: block; width: 100%; height: 14px; margin: -7px 0 0; padding: 0;
  appearance: none; -webkit-appearance: none; background: transparent; border: 0; cursor: pointer;
}
.player-scrub::-webkit-slider-runnable-track {
  height: 4px; border-radius: 0;
  background: linear-gradient(to right, var(--accent) var(--played), var(--border) var(--played));
}
.player-scrub::-moz-range-track { height: 4px; background: var(--border); }
.player-scrub::-moz-range-progress { height: 4px; background: var(--accent); }
.player-scrub::-webkit-slider-thumb {
  -webkit-appearance: none; width: 14px; height: 14px; border-radius: 50%;
  background: var(--accent); margin-top: -5px;
}
.player-scrub::-moz-range-thumb {
  width: 14px; height: 14px; border: 0; border-radius: 50%; background: var(--accent);
}
.player-row {
  display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center; gap: 12px; padding: 6px 16px 10px; max-width: 1100px; margin: 0 auto;
}
.player-title { display: flex; flex-direction: column; min-width: 0; color: inherit; }
.player-title:hover { text-decoration: none; }
.player-title strong { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-size: 14px; }
.player-controls { display: flex; align-items: center; gap: 6px; }
.player-play {
  width: 44px; height: 44px; border-radius: 50%; border: 0; cursor: pointer;
  background: var(--accent); color: var(--on-accent); font-size: 15px;
  display: grid; place-items: center; transition: transform 0.12s ease;
}
.player-play:active { transform: scale(0.94); }
.player-play.loading { opacity: 0.6; }
.player-skip { min-width: 44px; min-height: 44px; font-size: 16px; padding: 0 6px; }
.player-secs { font-size: 11px; margin: 0 1px; }
.player-side { display: flex; align-items: center; justify-content: flex-end; gap: 4px; }
.player-rate { min-width: 52px; min-height: 40px; font-variant-numeric: tabular-nums; }
@media (max-width: 640px) {
  .player-row { grid-template-columns: minmax(0, 1fr) auto auto; gap: 6px; padding: 4px 10px 8px; }
  .player-skip { min-width: 38px; }
}
</style>
