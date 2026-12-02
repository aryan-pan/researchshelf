// Renders the Markdown subset that rich-text manuscripts use, mirroring
// researchshelf/richtext.py so the preview matches the exported document.
// Everything is escaped before any markup is inserted, so the output is safe
// to bind with v-html.

function esc(text) {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function safeUrl(url) {
  return /^(https?:|mailto:|\/|#)/i.test(url) ? esc(url) : '#'
}

const CITEKEY = /^[A-Za-z0-9:._-]+$/

function citeSpan(raw, labels) {
  const keys = raw
    .split(';')
    .map((part) => part.trim().replace(/^@/, ''))
    .filter((key) => CITEKEY.test(key))
  if (!keys.length) return null
  const shown = keys.map((key) => labels[key] || key).join(citeFormat.separator)
  const missing = keys.some((key) => !labels[key])
  return `<span class="md-cite${missing ? ' md-cite-unknown' : ''}" title="${esc(
    keys.join(', '),
  )}">${esc(citeFormat.open)}${esc(shown)}${esc(citeFormat.close)}</span>`
}

const DEFAULT_FORMAT = { open: '(', close: ')', separator: '; ' }
let citeFormat = DEFAULT_FORMAT

// Citekeys in order of first citation (numeric styles number them so).
export function citedKeys(source) {
  const keys = []
  for (const match of String(source ?? '').matchAll(/\[(@[^\]]+)\]/g)) {
    for (const part of match[1].split(';')) {
      const key = part.trim().replace(/^@/, '')
      if (CITEKEY.test(key) && !keys.includes(key)) keys.push(key)
    }
  }
  return keys
}

const INLINE =
  /!\[([^\]]*)\]\(([^)\s]+)\)|\[(@[^\]]+)\]|\[([^\]]+)\]\(([^)\s]+)\)|\*\*(.+?)\*\*|__(.+?)__|(?<!\w)\*([^*\n]+)\*|(?<!\w)_([^_\n]+)_|`([^`]+)`/g

function inline(text, labels) {
  let out = ''
  let last = 0
  for (const match of text.matchAll(INLINE)) {
    const [full, ialt, isrc, cite, ltext, lurl, bold, bold2, it, it2, code] = match
    let replacement = null
    if (isrc !== undefined) {
      replacement = `<span class="md-figure">🖼 ${esc(ialt || isrc)}</span>`
    } else if (cite !== undefined) {
      replacement = citeSpan(cite, labels)
      if (replacement === null) continue
    } else if (lurl !== undefined) {
      replacement = `<a href="${safeUrl(lurl)}" target="_blank" rel="noopener">${esc(ltext)}</a>`
    } else if (bold !== undefined || bold2 !== undefined) {
      replacement = `<strong>${esc(bold ?? bold2)}</strong>`
    } else if (it !== undefined || it2 !== undefined) {
      replacement = `<em>${esc(it ?? it2)}</em>`
    } else {
      replacement = `<code>${esc(code)}</code>`
    }
    out += esc(text.slice(last, match.index)) + replacement
    last = match.index + full.length
  }
  return out + esc(text.slice(last))
}

export function renderMarkdown(source, labels = {}, format = DEFAULT_FORMAT) {
  citeFormat = { ...DEFAULT_FORMAT, ...format }
  const lines = String(source ?? '')
    .replace(/\r\n?/g, '\n')
    .split('\n')
  const html = []
  let i = 0
  while (i < lines.length) {
    const line = lines[i].trim()
    if (!line) {
      i += 1
      continue
    }
    if (line.startsWith('```')) {
      i += 1
      const code = []
      while (i < lines.length && !lines[i].trim().startsWith('```')) code.push(lines[i++])
      i += 1
      html.push(`<pre class="md-code"><code>${esc(code.join('\n'))}</code></pre>`)
      continue
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(line)) {
      html.push('<hr />')
      i += 1
      continue
    }
    const heading = line.match(/^(#{1,6})\s+(.*)$/)
    if (heading) {
      const level = Math.min(heading[1].length + 1, 6)
      html.push(`<h${level}>${inline(heading[2].trim(), labels)}</h${level}>`)
      i += 1
      continue
    }
    if (line.startsWith('>')) {
      const quote = []
      while (i < lines.length && lines[i].trim().startsWith('>')) {
        quote.push(lines[i].trim().replace(/^>+\s?/, ''))
        i += 1
      }
      html.push(`<blockquote>${inline(quote.join(' ').trim(), labels)}</blockquote>`)
      continue
    }
    const ordered = /^\d+[.)]\s+(.*)$/.test(line)
    const bullet = /^[-*+]\s+(.*)$/.test(line)
    if (ordered || bullet) {
      const pattern = ordered ? /^\d+[.)]\s+(.*)$/ : /^[-*+]\s+(.*)$/
      const items = []
      while (i < lines.length) {
        const match = lines[i].trim().match(pattern)
        if (!match) break
        items.push(`<li>${inline(match[1].trim(), labels)}</li>`)
        i += 1
      }
      const tag = ordered ? 'ol' : 'ul'
      html.push(`<${tag}>${items.join('')}</${tag}>`)
      continue
    }
    const para = []
    while (i < lines.length) {
      const current = lines[i].trim()
      if (
        !current ||
        current.startsWith('>') ||
        current.startsWith('```') ||
        /^(#{1,6})\s+/.test(current) ||
        /^[-*+]\s+/.test(current) ||
        /^\d+[.)]\s+/.test(current) ||
        /^(-{3,}|\*{3,}|_{3,})$/.test(current)
      ) {
        break
      }
      para.push(current)
      i += 1
    }
    html.push(`<p>${inline(para.join(' '), labels)}</p>`)
  }
  return html.join('\n')
}

export function wordCount(source) {
  const text = String(source ?? '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/\[@[^\]]+\]/g, ' ')
    .replace(/[#>*_`~-]/g, ' ')
  return (text.match(/\S+/g) || []).length
}
