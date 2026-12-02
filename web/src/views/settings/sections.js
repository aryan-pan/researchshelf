/**
 * The Settings page map: which pages exist, how they are grouped, and the
 * search index over every page and field. Server pages come from the
 * settings-registry schema, so a new registry section or setting shows up
 * here (and in search) without UI changes.
 */

export const ACCOUNT_PAGES = [
  { id: 'profile', title: 'Profile', description: 'Your name and the email you sign in with.', keywords: 'name email account orcid publications cv biosketch publication list' },
  { id: 'password', title: 'Password', description: 'Change the password you sign in with.', keywords: 'password change security' },
  { id: 'notifications', title: 'Notifications', description: 'What you hear about, and where: in the app, email, ntfy or a webhook.', keywords: 'notifications alerts email digest daily weekly ntfy gotify webhook slack discord matrix mute bell calendar ics ical google outlook deadlines feed subscribe' },
  { id: 'ai', title: 'AI connection', description: 'The model behind explanations, summaries, questions and drafts; use your own Claude or OpenAI key or your ChatGPT plan.', keywords: 'ai model llm claude anthropic chatgpt openai gpt subscription plan api key explain summarize assistant' },
  { id: 'sessions', title: 'Sessions', description: "Every browser and device you're signed in on.", keywords: 'sessions devices browsers sign out everywhere logout revoke' },
  { id: 'api-keys', title: 'API keys', description: 'Long-lived keys for agents, scripts and the browser connector.', keywords: 'api keys tokens integrations scripts revoke' },
  { id: 'agents', title: 'Connect an agent', description: 'MCP, the Zotero browser connector, and plain REST.', keywords: 'mcp claude agent connector zotero browser capture curl rest brief' },
  { id: 'data', title: 'Your data', description: 'Download everything you have put into ResearchShelf.', keywords: 'export download takeout backup my data zip bibtex notes highlights leave obsidian logseq vault markdown' },
  { id: 'workspaces', title: 'Libraries & projects', description: 'Where each library and project keeps its own settings.', keywords: 'library project settings members watch folder zotero sync share folder' },
]

const onOff = [
  { value: true, label: 'On' },
  { value: false, label: 'Off' },
]

/** Every per-user preference (schemas.Prefs), grouped into pages. */
export const PREF_PAGES = [
  {
    id: 'appearance',
    title: 'Appearance',
    description: 'How ResearchShelf looks on every device you sign in on.',
    prefs: [
      { key: 'theme', type: 'enum', label: 'Theme', help: 'Auto follows your device’s light or dark setting.',
        choices: [{ value: 'auto', label: 'Auto' }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }] },
      { key: 'accent', type: 'swatch', label: 'Accent colour', help: 'The colour of buttons, links and highlights in the interface.',
        choices: ['indigo', 'teal', 'crimson', 'forest', 'violet'].map((v) => ({ value: v, label: v[0].toUpperCase() + v.slice(1) })) },
      { key: 'density', type: 'enum', label: 'Density', help: 'Compact fits more on screen with slightly smaller text.',
        choices: [{ value: 'comfortable', label: 'Comfortable' }, { value: 'compact', label: 'Compact' }] },
      { key: 'default_library_view', type: 'enum', label: 'Libraries open as', help: 'Show a library’s papers as a list or as its citation graph when you open it.',
        choices: [{ value: 'list', label: 'List' }, { value: 'graph', label: 'Citation graph' }] },
    ],
  },
  {
    id: 'reader',
    title: 'Reader',
    description: 'Reading PDFs in the browser.',
    prefs: [
      { key: 'reader_zoom', type: 'enum', label: 'Default zoom', help: 'How large pages appear when a paper opens.',
        choices: [
          { value: 'fit_width', label: 'Fit width' }, { value: 'fit_page', label: 'Fit page' },
          { value: '100', label: '100%' }, { value: '125', label: '125%' }, { value: '150', label: '150%' },
        ] },
      { key: 'reader_reopen_last_page', type: 'bool', label: 'Reopen where I left off', help: 'Papers open at the last page you read instead of the first.' },
      { key: 'reader_citation_markers', type: 'bool', label: 'Clickable citations', help: 'Citation markers like [12] show the reference they point to when clicked.' },
      { key: 'reader_highlight_color', type: 'color', label: 'Highlight colour', help: 'The colour new highlights start with. You can change any highlight later.',
        choices: [
          { value: 'yellow', label: 'Yellow', color: '#f5d63d' }, { value: 'green', label: 'Green', color: '#6cc47a' },
          { value: 'blue', label: 'Blue', color: '#6aa7f0' }, { value: 'pink', label: 'Pink', color: '#ef7fb0' },
        ] },
      { key: 'reader_show_others_highlights', type: 'bool', label: 'Show others’ highlights', help: 'See the shared highlights of other members of the library alongside yours.' },
      { key: 'reader_text_font', type: 'enum', label: 'Text view: typeface', help: 'The typeface of the text view (Aa in the reader), which reflows a paper’s text to fit the screen. “Easier to read” uses a plain sans-serif with wider spacing, which many dyslexic readers find easier.',
        choices: [{ value: 'serif', label: 'Serif' }, { value: 'sans', label: 'Sans-serif' }, { value: 'readable', label: 'Easier to read' }] },
      { key: 'reader_text_spacing', type: 'enum', label: 'Text view: spacing', help: 'Wide spacing adds room between letters, words and lines.',
        choices: [{ value: 'normal', label: 'Normal' }, { value: 'wide', label: 'Wide' }] },
      { key: 'reader_text_tint', type: 'enum', label: 'Text view: background tint', help: 'A tinted background can reduce glare and visual stress.',
        choices: [{ value: 'none', label: 'None' }, { value: 'sepia', label: 'Sepia' }, { value: 'blue', label: 'Blue' }, { value: 'green', label: 'Green' }] },
      { key: 'reading_goal_per_week', type: 'number', label: 'Weekly reading goal', help: 'Papers you mean to finish each week, counted when you mark one read. Your progress shows on Home; 0 turns the goal off.',
        min: 0, max: 50, step: 1, unit: 'papers', integer: true },
    ],
  },
  {
    id: 'editor',
    title: 'Editor & writing',
    description: 'The manuscript editor and its citation suggestions.',
    prefs: [
      { key: 'editor_default_mode', type: 'enum', label: 'New manuscripts start in', help: 'Rich text writes Markdown with a toolbar; LaTeX edits the source directly.',
        choices: [{ value: 'rich', label: 'Rich text' }, { value: 'latex', label: 'LaTeX' }] },
      { key: 'editor_font_size', type: 'enum', label: 'Editor text size', help: 'The size of text in the manuscript editor.',
        choices: [{ value: 'small', label: 'Small' }, { value: 'default', label: 'Default' }, { value: 'large', label: 'Large' }, { value: 'x-large', label: 'Extra large' }] },
      { key: 'editor_line_wrap', type: 'bool', label: 'Wrap long lines', help: 'Long lines wrap to the editor’s width instead of scrolling sideways.' },
      { key: 'editor_autosave_seconds', type: 'number', label: 'Autosave delay', help: 'How long after you stop typing the manuscript saves.',
        min: 0.3, max: 5, step: 0.1, unit: 'seconds' },
      { key: 'cite_panel_open', type: 'bool', label: 'Citation suggestions panel', help: 'Show the panel of papers worth citing beside the editor.' },
      { key: 'cite_auto_suggest', type: 'bool', label: 'Suggest as I write', help: 'Update suggestions from the paragraph you are writing, without asking.' },
    ],
  },
  {
    id: 'narration',
    title: 'Narration',
    description: 'Listening to papers read aloud.',
    prefs: [
      { key: 'narration_speed', type: 'number', label: 'Playback speed', help: 'How fast narrations play. 1 is normal speed.',
        min: 0.5, max: 3, step: 0.05, unit: '×' },
      { key: 'narration_skip_back_seconds', type: 'number', label: 'Skip back', help: 'How far the back button jumps.',
        min: 5, max: 120, step: 1, unit: 'seconds', integer: true },
      { key: 'narration_skip_forward_seconds', type: 'number', label: 'Skip forward', help: 'How far the forward button jumps.',
        min: 5, max: 120, step: 1, unit: 'seconds', integer: true },
    ],
  },
  {
    id: 'browsing',
    title: 'Search & library',
    description: 'Searching and how paper lists start out.',
    prefs: [
      { key: 'search_include_external', type: 'bool', label: 'Search arXiv and OpenAlex too', help: 'Find papers also searches outside your shelf (when the server allows it).', choices: onOff },
      { key: 'library_sort', type: 'enum', label: 'Sort papers by', help: 'The order a library’s papers are listed in when it opens.',
        choices: [
          { value: 'added_desc', label: 'Newest added' }, { value: 'added_asc', label: 'Oldest added' },
          { value: 'title', label: 'Title' }, { value: 'author', label: 'Author' },
          { value: 'year_desc', label: 'Year, newest' }, { value: 'year_asc', label: 'Year, oldest' },
        ] },
      { key: 'library_default_filter', type: 'enum', label: 'Show papers', help: 'Which papers a library lists when it opens.',
        choices: [{ value: 'all', label: 'All' }, { value: 'unread', label: 'Unread' }, { value: 'reading', label: 'Reading' }, { value: 'read', label: 'Read' }] },
    ],
  },
]

export const SERVER_FIXED_BEFORE = [
  { id: 'overview', title: 'Overview', description: 'Setup checklist, server details, and anything that needs attention.', keywords: 'setup checklist status version data directory database size platform attention' },
]
export const SERVER_FIXED_AFTER = [
  { id: 'users', title: 'Users', description: 'Accounts on this server: add people, make admins, reset passwords.', keywords: 'users accounts members add admin reset password people' },
  { id: 'advanced', title: 'Advanced', description: 'Tuning levers for every section.', keywords: 'advanced tuning timeouts limits' },
]

/** Extra searchable content a server section shows beyond its fields. */
export const SECTION_EXTRAS = {
  privacy: 'external services outbound hosts what is sent remote privacy offline table',
  sharing: 'share links public revoke views expiry',
  sso: 'oidc openid connect keycloak authentik google entra azure okta login single sign-on redirect callback',
  jobs: 'recent jobs automation watch folders zotero sync last run next run errors',
  backups: 'backup now download restore snapshot database',
}

export function serverPages(schema) {
  return [
    ...SERVER_FIXED_BEFORE,
    ...(schema?.sections || []).map((s) => ({ id: s.id, title: s.title, description: s.description, registry: true })),
    ...SERVER_FIXED_AFTER,
  ]
}

/** The page a registry setting is edited on. */
export function pageForSetting(setting) {
  return setting.advanced ? 'advanced' : setting.section
}

/** A wire value as a person would read it: "On", "60 seconds", "Auto". */
export function valueLabel(s, value) {
  const v = value ?? ''
  if (s.type === 'bool') {
    if (v === '') return 'default'
    return ['1', 'true', 'yes', 'on'].includes(String(v).toLowerCase()) ? 'on' : 'off'
  }
  if (s.type === 'enum') return (s.choices || []).find((c) => c.value === v)?.label ?? v
  if (v === '') return 'empty'
  if (s.type === 'int' || s.type === 'float') return s.unit ? `${v} ${s.unit}` : String(v)
  if (s.type === 'text') return v.length > 40 ? `${v.slice(0, 40)}…` : v
  return v
}

/**
 * Every searchable thing: pages and fields. Each entry: { page, anchor,
 * title, crumb, text }.
 */
export function searchIndex({ schema, isAdmin }) {
  const entries = []
  const addPage = (group, p, extra = '') =>
    entries.push({ page: p.id, anchor: null, title: p.title, crumb: group, text: `${p.description || ''} ${p.keywords || ''} ${extra}`, kind: 'page' })

  ACCOUNT_PAGES.forEach((p) => addPage('Account', p))
  for (const p of PREF_PAGES) {
    addPage('Preferences', p)
    for (const pref of p.prefs) {
      entries.push({
        page: p.id, anchor: `pref-${pref.key}`, title: pref.label, crumb: `Preferences › ${p.title}`,
        text: `${pref.help} ${pref.key} ${(pref.choices || []).map((c) => c.label).join(' ')}`, kind: 'field',
      })
    }
  }
  if (!isAdmin) return entries
  for (const p of serverPages(schema)) addPage('Server', p, SECTION_EXTRAS[p.id] || '')
  for (const section of schema?.sections || []) {
    for (const s of section.settings) {
      entries.push({
        page: pageForSetting(s),
        anchor: `set-${s.key}`,
        title: s.label,
        crumb: `Server › ${section.title}${s.advanced ? ' › Advanced' : ''}`,
        text: `${s.help} ${s.key} ${section.title} ${(s.choices || []).map((c) => c.label).join(' ')} ${s.env_var || ''}`,
        kind: 'field',
      })
    }
  }
  return entries
}

/** Entries matching every word of the query, best first. */
export function searchSettings(index, query, limit = 12) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return []
  const scored = []
  for (const entry of index) {
    const title = entry.title.toLowerCase()
    const crumb = entry.crumb.toLowerCase()
    const hay = `${title} ${crumb} ${entry.text.toLowerCase()}`
    if (!words.every((w) => hay.includes(w))) continue
    let score = 0
    for (const w of words) {
      if (title.startsWith(w)) score += 6
      else if (title.includes(w)) score += 4
      else if (crumb.includes(w)) score += 2
      else score += 1
    }
    if (entry.kind === 'page') score += 0.5
    scored.push({ entry, score })
  }
  scored.sort((a, b) => b.score - a.score)
  return scored.slice(0, limit).map((s) => s.entry)
}
