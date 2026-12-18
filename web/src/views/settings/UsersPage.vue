<script setup>
import { onMounted, ref } from 'vue'
import { api, currentUser } from '../../api.js'

const users = ref(null)
const newUser = ref({ name: '', email: '', password: '' })
const error = ref('')
const message = ref('')

onMounted(load)

async function load() {
  try {
    users.value = await api('/api/users')
  } catch (e) {
    error.value = `Couldn't load users: ${e.message}`
  }
}

async function addUser() {
  error.value = ''
  message.value = ''
  try {
    const user = await api('/api/users', { method: 'POST', body: newUser.value })
    newUser.value = { name: '', email: '', password: '' }
    message.value = `Added ${user.name}. They can sign in now.`
    await load()
  } catch (e) {
    error.value = e.message
  }
}

async function setAdmin(user, isAdmin) {
  const prompt = isAdmin
    ? `Make ${user.name} an admin? Admins see every library and change server settings.`
    : `Remove ${user.name}'s admin role?`
  if (!window.confirm(prompt)) return
  error.value = ''
  try {
    await api(`/api/users/${user.id}`, { method: 'PATCH', body: { is_admin: isAdmin } })
    await load()
  } catch (e) {
    error.value = e.message
  }
}

async function setActive(user, active) {
  const prompt = active
    ? `Turn ${user.name}'s account back on?`
    : `Deactivate ${user.name}? They are signed out and can't sign in or use API keys. Their papers, notes and projects stay.`
  if (!window.confirm(prompt)) return
  error.value = ''
  try {
    await api(`/api/users/${user.id}`, { method: 'PATCH', body: { active } })
    await load()
  } catch (e) {
    error.value = e.message
  }
}

async function resetPassword(user) {
  const password = window.prompt(
    `New password for ${user.name} (at least 8 characters). Their other sign-ins end.`
  )
  if (!password) return
  error.value = ''
  message.value = ''
  try {
    await api(`/api/users/${user.id}`, { method: 'PATCH', body: { password } })
    message.value = `${user.name}'s password was reset.`
  } catch (e) {
    error.value = e.message
  }
}
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Users</h2>
    <p class="muted small intro">
      Everyone with an account on this server. Whether others can sign up on
      their own is under <router-link :to="{ path: '/settings/general', hash: '#set-registration_open' }">General → Open registration</router-link>.
    </p>
    <p v-if="message" class="success small" role="status">{{ message }}</p>
    <ul v-if="users" class="row-list">
      <li v-for="u in users" :key="u.id" class="user-row">
        <span class="user-cell">
          <span><strong>{{ u.name }}</strong> <span v-if="u.id === currentUser?.id" class="muted small">(you)</span></span>
          <span class="muted small">{{ u.email }}</span>
        </span>
        <span class="user-actions">
          <span v-if="!u.active" class="badge">deactivated</span>
          <span v-if="u.is_admin" class="badge accent">admin</span>
          <button v-if="!u.is_admin" type="button" class="btn small-btn" @click="setAdmin(u, true)">Make admin</button>
          <button v-else-if="u.id !== currentUser?.id" type="button" class="btn small-btn" @click="setAdmin(u, false)">Remove admin</button>
          <button type="button" class="btn small-btn" @click="resetPassword(u)">Reset password</button>
          <button v-if="!u.active" type="button" class="btn small-btn" @click="setActive(u, true)">Reactivate</button>
          <button v-else-if="u.id !== currentUser?.id" type="button" class="btn small-btn" @click="setActive(u, false)">Deactivate</button>
        </span>
      </li>
    </ul>
  </section>

  <section class="card block">
    <h2 class="block-title">Add a user</h2>
    <form class="inline-form wrap" @submit.prevent="addUser()">
      <label for="nu-name" class="visually-hidden">Name</label>
      <input id="nu-name" v-model="newUser.name" placeholder="Name" required />
      <label for="nu-email" class="visually-hidden">Email</label>
      <input id="nu-email" v-model="newUser.email" type="email" placeholder="email@lab.edu" required />
      <label for="nu-password" class="visually-hidden">Password</label>
      <input id="nu-password" v-model="newUser.password" type="password" autocomplete="new-password" placeholder="Password (min 8)" required minlength="8" />
      <button class="btn btn-primary">Add user</button>
    </form>
    <p v-if="error" class="error-text small" role="alert">{{ error }}</p>
  </section>
</template>

<style scoped>
.user-row { flex-wrap: wrap; }
.user-cell { display: flex; flex-direction: column; min-width: 0; }
.user-actions { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
</style>
