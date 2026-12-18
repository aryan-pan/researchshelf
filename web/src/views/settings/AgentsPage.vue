<script setup>
import { computed, onMounted, ref } from 'vue'
import { copied, copy, freshKey } from './apiKeys.js'

const origin = window.location.origin
const mcpUrl = `${origin}/mcp`
const tokenForSnippets = computed(() => freshKey.value?.token || '$TOKEN')
const remoteCommand = computed(
  () => `claude mcp add --transport http researchshelf ${mcpUrl} --header "Authorization: Bearer ${tokenForSnippets.value}"`
)
const mcpCommand = computed(
  () => `claude mcp add researchshelf -- researchshelf-mcp --server ${origin} --token ${tokenForSnippets.value}`
)
// /mcp answers 401 to a request without a key when it is on, 404 when an
// admin turned it off.
const hosted = ref(null)
onMounted(async () => {
  try {
    hosted.value = (await fetch('/mcp', { method: 'POST' })).status !== 404
  } catch {
    hosted.value = false
  }
})
const connectorCommand = computed(
  () => `researchshelf-connector --server ${origin} --token ${tokenForSnippets.value} --library 1`
)
const briefCurl = computed(
  () => `curl -s ${origin}/api/projects/1/brief -H "authorization: Bearer ${tokenForSnippets.value}"`
)
</script>

<template>
  <section class="card block">
    <h2 class="block-title">Connect an agent</h2>
    <p class="muted small intro">
      <template v-if="freshKey">The snippets below include your new key <strong>{{ freshKey.name }}</strong>.</template>
      <template v-else>
        <router-link to="/settings/api-keys">Create an API key</router-link> first — while it's
        freshly created, the snippets below fill it in for you. Otherwise replace
        <span class="mono">$TOKEN</span> with your key.
      </template>
    </p>

    <h3 class="sub-title">Claude and other MCP tools</h3>
    <p class="muted small">
      Your shelves as native tools: search, read papers, ask with checked quotes,
      project briefs and suggestions, notes, claims, manuscripts, and undoable edits.
    </p>
    <template v-if="hosted !== false">
      <p class="small">This server serves them at</p>
      <div class="token-row">
        <code class="mono snippet-code">{{ mcpUrl }}</code>
        <button type="button" class="btn" @click="copy(mcpUrl, 'url')">{{ copied === 'url' ? 'Copied ✓' : 'Copy' }}</button>
      </div>
      <p class="muted small help">
        Connect any MCP client that speaks Streamable HTTP, sending the key as
        <span class="mono">Authorization: Bearer …</span>. For Claude Code:
      </p>
      <div class="token-row">
        <code class="mono snippet-code">{{ remoteCommand }}</code>
        <button type="button" class="btn" @click="copy(remoteCommand, 'remote')">{{ copied === 'remote' ? 'Copied ✓' : 'Copy' }}</button>
      </div>
      <details class="small local-mcp">
        <summary>Client that only runs local programs?</summary>
        <p class="muted">
          Install ResearchShelf where the client runs
          (<span class="mono">uv tool install researchshelf</span>) and start its stdio server:
        </p>
        <div class="token-row">
          <code class="mono snippet-code">{{ mcpCommand }}</code>
          <button type="button" class="btn" @click="copy(mcpCommand, 'mcp')">{{ copied === 'mcp' ? 'Copied ✓' : 'Copy' }}</button>
        </div>
      </details>
    </template>
    <template v-else>
      <p class="muted small">
        An admin has turned off the tools at <span class="mono">/mcp</span> on this server.
        You can still run them where Claude runs:
      </p>
      <div class="token-row">
        <code class="mono snippet-code">{{ mcpCommand }}</code>
        <button type="button" class="btn" @click="copy(mcpCommand, 'mcp')">{{ copied === 'mcp' ? 'Copied ✓' : 'Copy' }}</button>
      </div>
      <p class="muted small help">
        Needs ResearchShelf installed on that machine:
        <span class="mono">uv tool install researchshelf</span>.
      </p>
    </template>

    <h3 class="sub-title">Capture from the browser</h3>
    <p class="muted small">A Zotero connector relay, run on the machine where your browser is.</p>
    <div class="token-row">
      <code class="mono snippet-code">{{ connectorCommand }}</code>
      <button type="button" class="btn" @click="copy(connectorCommand, 'conn')">{{ copied === 'conn' ? 'Copied ✓' : 'Copy' }}</button>
    </div>
    <p class="muted small help">
      The key goes in this command (<span class="mono">--token</span>) — there is
      nothing to enter in the
      <a href="https://www.zotero.org/download/connectors" target="_blank" rel="noopener">Zotero extension</a>
      itself; it finds the relay automatically. Quit the Zotero desktop app first
      (both use port 23119), set <span class="mono">--library</span> to the target
      library's id, then click the Zotero button on any paper page.
    </p>

    <h3 class="sub-title">Plain REST</h3>
    <p class="muted small">Give an LLM a project's context without MCP.</p>
    <div class="token-row">
      <code class="mono snippet-code">{{ briefCurl }}</code>
      <button type="button" class="btn" @click="copy(briefCurl, 'brief')">{{ copied === 'brief' ? 'Copied ✓' : 'Copy' }}</button>
    </div>
    <p class="muted small">
      Full REST API reference: <a href="/docs" target="_blank" rel="noopener">/docs</a>.
    </p>
  </section>
</template>

<style scoped>
.sub-title { font-size: 14px; margin: 18px 0 2px; }
.local-mcp { margin-top: 10px; }
.local-mcp summary { cursor: pointer; }
</style>
