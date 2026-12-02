import { createApp } from 'vue'
import App from './App.vue'
import { registerServiceWorker } from './offline.js'
import { applyCachedPrefs } from './prefs.js'
import { router } from './router.js'
import './style.css'

applyCachedPrefs()
createApp(App).use(router).mount('#app')
registerServiceWorker()
