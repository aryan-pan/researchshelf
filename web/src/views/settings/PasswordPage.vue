<script setup>
import { ref } from 'vue'
import { api, reportError } from '../../api.js'

const current = ref('')
const next = ref('')
const confirm = ref('')
const errors = ref({})
const detail = ref('')
const busy = ref(false)

async function change() {
  errors.value = {}
  detail.value = ''
  if (!current.value) errors.value.current_password = 'Enter your current password.'
  if (next.value.length < 8) errors.value.new_password = 'Use at least 8 characters.'
  else if (next.value !== confirm.value) errors.value.confirm = "The two new passwords don't match."
  if (Object.keys(errors.value).length) return
  busy.value = true
  try {
    const result = await api('/api/me/password', {
      method: 'POST',
      body: { current_password: current.value, new_password: next.value },
    })
    detail.value = result.detail
    current.value = next.value = confirm.value = ''
  } catch (e) {
    if (e.status === 403) errors.value = { current_password: e.message }
    else if (e.status === 422) errors.value = { new_password: e.fields?.new_password || e.message }
    else if (e.status === 429) errors.value = { current_password: `Too many attempts. Try again in ${e.retryAfter || 'a few'} seconds.` }
    else reportError(e, "Couldn't change your password")
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Password</h2>
    <p class="muted small intro">
      Changing it signs you out everywhere else; this browser stays signed in
      and your API keys keep working.
    </p>
    <p v-if="detail" class="success small" role="status">{{ detail }}</p>
    <form class="stack-form" @submit.prevent="change()">
      <!-- Lets password managers pair the new password with this account. -->
      <input type="text" autocomplete="username" class="visually-hidden" tabindex="-1" aria-hidden="true" />
      <div>
        <label for="pw-current">Current password</label>
        <input id="pw-current" v-model="current" type="password" autocomplete="current-password" :aria-invalid="Boolean(errors.current_password)" />
        <p v-if="errors.current_password" class="error-text small" role="alert">{{ errors.current_password }}</p>
      </div>
      <div>
        <label for="pw-new">New password</label>
        <input id="pw-new" v-model="next" type="password" autocomplete="new-password" minlength="8" :aria-invalid="Boolean(errors.new_password)" />
        <p class="muted small help">At least 8 characters.</p>
        <p v-if="errors.new_password" class="error-text small" role="alert">{{ errors.new_password }}</p>
      </div>
      <div>
        <label for="pw-confirm">Confirm new password</label>
        <input id="pw-confirm" v-model="confirm" type="password" autocomplete="new-password" :aria-invalid="Boolean(errors.confirm)" />
        <p v-if="errors.confirm" class="error-text small" role="alert">{{ errors.confirm }}</p>
      </div>
      <div class="form-actions">
        <button class="btn btn-primary" :disabled="busy">{{ busy ? 'Changing…' : 'Change password' }}</button>
      </div>
    </form>
  </section>
</template>
