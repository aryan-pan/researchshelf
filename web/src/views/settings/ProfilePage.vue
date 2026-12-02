<script setup>
import OrcidPanel from './OrcidPanel.vue'
import { computed, ref, watch } from 'vue'
import { api, currentUser, reportError } from '../../api.js'

const name = ref(currentUser.value?.name || '')
const email = ref(currentUser.value?.email || '')
const password = ref('')
const errors = ref({})
const message = ref('')
const busy = ref(false)

// On a full page load the user arrives after this page mounts.
watch(currentUser, (user) => {
  if (user && !name.value && !email.value) {
    name.value = user.name
    email.value = user.email
  }
})

const emailChanged = computed(
  () => Boolean(currentUser.value) && email.value.trim().toLowerCase() !== currentUser.value.email.toLowerCase()
)
const changed = computed(
  () => Boolean(currentUser.value) && (name.value.trim() !== currentUser.value.name || emailChanged.value)
)

async function save() {
  errors.value = {}
  message.value = ''
  if (!name.value.trim()) {
    errors.value = { name: 'Your name cannot be blank.' }
    return
  }
  if (emailChanged.value && !password.value) {
    errors.value = { current_password: 'Enter your current password to change your email.' }
    return
  }
  const body = {}
  if (name.value.trim() !== currentUser.value.name) body.name = name.value.trim()
  if (emailChanged.value) {
    body.email = email.value.trim()
    body.current_password = password.value
  }
  busy.value = true
  try {
    currentUser.value = await api('/api/me', { method: 'PATCH', body })
    name.value = currentUser.value.name
    email.value = currentUser.value.email
    password.value = ''
    message.value = 'Saved ✓'
    setTimeout(() => (message.value = ''), 2000)
  } catch (e) {
    if (e.status === 403) errors.value = { current_password: e.message }
    else if (e.status === 409) errors.value = { email: e.message }
    else if (e.status === 422) errors.value = Object.keys(e.fields).length ? e.fields : { name: e.message }
    else if (e.status === 429) errors.value = { current_password: `Too many attempts. Try again in ${e.retryAfter || 'a few'} seconds.` }
    else reportError(e, "Couldn't save your profile")
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Profile</h2>
    <p class="muted small intro">How you appear to the people you share libraries and projects with.</p>
    <form class="stack-form" @submit.prevent="save()">
      <div id="profile-name">
        <label for="pf-name">Name</label>
        <input id="pf-name" v-model="name" autocomplete="name" maxlength="255" :aria-invalid="Boolean(errors.name)" />
        <p v-if="errors.name" class="error-text small" role="alert">{{ errors.name }}</p>
      </div>
      <div id="profile-email">
        <label for="pf-email">Email</label>
        <input id="pf-email" v-model="email" type="email" autocomplete="email" :aria-invalid="Boolean(errors.email)" />
        <p class="muted small help">You sign in with this address.</p>
        <p v-if="errors.email" class="error-text small" role="alert">{{ errors.email }}</p>
      </div>
      <div v-if="emailChanged">
        <label for="pf-password">Current password</label>
        <input
          id="pf-password" v-model="password" type="password" autocomplete="current-password"
          :aria-invalid="Boolean(errors.current_password)"
        />
        <p class="muted small help">Changing your email needs your current password.</p>
        <p v-if="errors.current_password" class="error-text small" role="alert">{{ errors.current_password }}</p>
      </div>
      <div class="form-actions">
        <button class="btn btn-primary" :disabled="!changed || busy">{{ busy ? 'Saving…' : 'Save profile' }}</button>
        <span class="small saved" role="status">{{ message }}</span>
      </div>
    </form>
  </section>
  <OrcidPanel />
</template>
