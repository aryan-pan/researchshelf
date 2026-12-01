<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, loadCurrentUser, setToken } from '../api.js'
import { loadPrefs } from '../prefs.js'

const router = useRouter()
const setupRequired = ref(false)
const registrationOpen = ref(false)
const serverName = ref('ResearchShelf')
const registering = ref(false)
const email = ref('')
const name = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

const needsName = () => setupRequired.value || registering.value

onMounted(async () => {
  try {
    const status = await api('/api/auth/status')
    setupRequired.value = status.setup_required
    registrationOpen.value = status.registration_open
    serverName.value = status.server_name
  } catch {}
})

async function submit() {
  error.value = ''
  busy.value = true
  try {
    if (needsName()) {
      await api('/api/auth/register', {
        method: 'POST',
        body: { email: email.value, name: name.value, password: password.value },
      })
    }
    const result = await api('/api/auth/login', {
      method: 'POST',
      body: { email: email.value, password: password.value },
    })
    setToken(result.token)
    await Promise.all([loadCurrentUser(), loadPrefs()])
    router.push('/')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <form class="card login-card" @submit.prevent="submit">
      <h1 class="display brand-line">
        <span class="brand-mark">{{ serverName.slice(0, 2) }}</span>{{ serverName.slice(2) }}
      </h1>
      <p class="muted small tagline">
        {{ setupRequired ? 'Welcome! Create the admin account to set up this server.'
           : registering ? 'Create your account.' : 'Your papers, on your server.' }}
      </p>

      <div v-if="needsName()" class="field">
        <label for="name">Your name</label>
        <input id="name" v-model="name" required autocomplete="name" />
      </div>
      <div class="field">
        <label for="email">Email</label>
        <input id="email" v-model="email" type="email" required autocomplete="email" />
      </div>
      <div class="field">
        <label for="password">Password</label>
        <input
          id="password" v-model="password" type="password" required
          :autocomplete="needsName() ? 'new-password' : 'current-password'"
          :minlength="needsName() ? 8 : undefined"
        />
      </div>

      <p v-if="error" class="error-text">{{ error }}</p>
      <button class="btn btn-primary submit" :disabled="busy">
        {{ needsName() ? 'Create account' : 'Sign in' }}
      </button>
      <button
        v-if="registrationOpen && !setupRequired" type="button"
        class="btn btn-ghost small" @click="registering = !registering; error = ''"
      >
        {{ registering ? 'Back to sign in' : 'New here? Create an account' }}
      </button>
    </form>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
.login-card {
  width: 100%;
  max-width: 380px;
  padding: 32px 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.brand-line { font-size: 26px; text-align: center; }
.brand-mark {
  display: inline-block;
  background: var(--accent);
  color: var(--on-accent);
  border-radius: 8px;
  padding: 1px 7px 3px;
  margin-right: 2px;
}

.tagline { text-align: center; margin-top: -8px; }
.submit { margin-top: 6px; }
</style>
