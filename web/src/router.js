import { createRouter, createWebHistory } from 'vue-router'
import { token } from './api.js'

const routes = [
  { path: '/login', component: () => import('./views/LoginView.vue'), meta: { public: true, bare: true } },
  { path: '/s/:token', component: () => import('./views/ShareView.vue'), props: true, meta: { public: true, bare: true } },
  { path: '/', component: () => import('./views/HomeView.vue') },
  { path: '/libraries/:id', component: () => import('./views/LibraryView.vue'), props: true },
  { path: '/projects/:id', component: () => import('./views/ProjectView.vue'), props: true },
  { path: '/papers/:id', component: () => import('./views/PaperView.vue'), props: true },
  { path: '/search', component: () => import('./views/SearchView.vue'), meta: { viewKey: 'search' } },
  { path: '/notebook', component: () => import('./views/NotebookView.vue'), meta: { viewKey: 'notebook' } },
  { path: '/alerts', component: () => import('./views/AlertsView.vue'), meta: { viewKey: 'alerts' } },
  { path: '/papers/:id/read', component: () => import('./views/ReaderView.vue'), props: true, meta: { bare: true } },
  { path: '/clip', component: () => import('./views/ClipView.vue'), meta: { bare: true, public: true } },
  { path: '/compare/:a/:b', component: () => import('./views/CompareView.vue'), props: true, meta: { bare: true } },
  { path: '/manuscripts/:id', component: () => import('./views/ManuscriptView.vue'), props: true, meta: { bare: true } },
  // One view for every settings page, kept mounted while moving between them.
  { path: '/settings/:section?', component: () => import('./views/SettingsView.vue'), props: true, meta: { viewKey: 'settings' } },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to) => {
  if (!to.meta.public && !token.value) return '/login'
  if (to.path === '/login' && token.value) return '/'
})
