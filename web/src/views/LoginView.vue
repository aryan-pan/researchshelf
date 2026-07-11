<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, loadCurrentUser, setToken } from '../api.js'

const router = useRouter()
const setupRequired = ref(false)
const email = ref('')
const name = ref('')
const password = ref('')
const error = ref('')
const busy = ref(false)

onMounted(async () => {
  try {
    const status = await api('/api/auth/status')
    setupRequired.value = status.setup_required
  } catch {}
})

async function submit() {
  error.value = ''
  busy.value = true
  try {
    if (setupRequired.value) {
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
    await loadCurrentUser()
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
      <h1 class="display brand-line"><span class="brand-mark">Re</span>searchShelf</h1>
      <p class="muted small tagline">
        {{ setupRequired ? 'Welcome! Create the admin account to set up this server.' : 'Your papers, on your server.' }}
      </p>

      <div v-if="setupRequired" class="field">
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
          :autocomplete="setupRequired ? 'new-password' : 'current-password'"
          :minlength="setupRequired ? 8 : undefined"
        />
      </div>

      <p v-if="error" class="error-text">{{ error }}</p>
      <button class="btn btn-primary submit" :disabled="busy">
        {{ setupRequired ? 'Create account' : 'Sign in' }}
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
  color: #fff;
  border-radius: 8px;
  padding: 1px 7px 3px;
  margin-right: 2px;
}
@media (prefers-color-scheme: dark) {
  .brand-mark { color: #101223; }
}
.tagline { text-align: center; margin-top: -8px; }
.submit { margin-top: 6px; }
</style>
