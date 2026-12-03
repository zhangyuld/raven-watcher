import { Marked, Renderer } from 'marked'
import DOMPurify from 'dompurify'
import hljs from 'highlight.js/lib/core'
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import python from 'highlight.js/lib/languages/python'
import json from 'highlight.js/lib/languages/json'
import bash from 'highlight.js/lib/languages/bash'
import css from 'highlight.js/lib/languages/css'
import scss from 'highlight.js/lib/languages/scss'
import xml from 'highlight.js/lib/languages/xml'
import sql from 'highlight.js/lib/languages/sql'
import yaml from 'highlight.js/lib/languages/yaml'
import markdown from 'highlight.js/lib/languages/markdown'
import go from 'highlight.js/lib/languages/go'
import rust from 'highlight.js/lib/languages/rust'
import cpp from 'highlight.js/lib/languages/cpp'
import csharp from 'highlight.js/lib/languages/csharp'
import type { RenderedMarkdown } from '@/types/chat'
import type { KnowledgeCitation } from '@/types/knowledge'

for (const [name, language] of Object.entries({ javascript, typescript, python, json, bash, css, scss, xml, sql, yaml, markdown, go, rust, cpp, csharp })) hljs.registerLanguage(name, language)

/** Escape model-provided text before inserting it into renderer-owned HTML. */
function escapeHtml(text: string): string { return text.replace(/[&<>"']/g, value => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[value]!) }

/** Accept only explicit public web URL schemes supported by the existing desktop bridge. */
export function sourceUrl(value: string): string | null {
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password && url.href.length <= 4000 ? url.href : null }
  catch { return null }
}

/** Parse assistant Markdown, disable raw HTML, and sanitize the final preview once. */
export function renderMarkdown(text: string, citations: KnowledgeCitation[] = [], highlight = true): RenderedMarkdown {
  const codeBlocks: string[] = []
  const renderer = new Renderer()
  const evidence = new Map(citations.filter(item => /^[KMG]\d+$/.test(item.label) && /^[a-zA-Z0-9_-]{1,80}$/.test(item.id)).map(item => [item.label, item.id]))
  renderer.text = function (token) {
    if ('tokens' in token && token.tokens) return this.parser.parseInline(token.tokens)
    return escapeHtml(token.text).replace(/\[([KMG]\d+)\]/g, (label: string, key: string) => evidence.has(key) ? `<button type="button" class="knowledge-citation" data-citation-id="${evidence.get(key)}">${label}</button>` : label)
  }
  renderer.html = ({ text: raw }) => escapeHtml(raw)
  renderer.image = ({ text: alt }) => escapeHtml(alt)
  renderer.checkbox = ({ checked }) => `<span class="markdown-checkbox">${checked ? '☑' : '☐'}</span> `
  renderer.link = function ({ href, tokens, title }) {
    const label = this.parser.parseInline(tokens)
    const url = sourceUrl(href)
    return url ? `<a href="${escapeHtml(url)}" rel="noopener noreferrer"${title ? ` title="${escapeHtml(title)}"` : ''}>${label}</a>` : label
  }
  const table = renderer.table
  renderer.table = function (token) { return `<div class="markdown-table">${table.call(this, token)}</div>` }
  renderer.code = ({ text: code, lang }) => {
    const index = codeBlocks.push(code) - 1
    const label = lang?.trim().split(/\s+/)[0]?.slice(0, 40) || '纯文本'
    const language = label.toLowerCase() === 'vue' ? 'xml' : label.toLowerCase()
    let highlighted = escapeHtml(code)
    if (highlight && code.length <= 20000 && hljs.getLanguage(language)) {
      try { highlighted = hljs.highlight(code, { language, ignoreIllegals: true }).value } catch { /* Unknown syntax still renders as escaped source. */ }
    }
    return `<div class="markdown-code"><div class="code-toolbar"><span>${escapeHtml(label)}</span><button type="button" data-code-index="${index}" aria-label="复制代码">复制代码</button></div><pre><code class="hljs">${highlighted}</code></pre></div>`
  }
  const parser = new Marked({ gfm: true, breaks: true, renderer, async: false })
  let html: string
  try { html = parser.parse(text, { async: false }) }
  catch { html = `<pre>${escapeHtml(text)}</pre>`; codeBlocks.length = 0 }
  return {
    html: DOMPurify.sanitize(html, {
      ALLOWED_TAGS: ['p', 'br', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em', 'del', 'blockquote', 'ul', 'ol', 'li', 'hr', 'pre', 'code', 'a', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'div', 'span', 'button'],
      ALLOWED_ATTR: ['class', 'href', 'rel', 'title', 'type', 'data-code-index', 'data-citation-id', 'aria-label', 'align', 'start'],
      ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
    }),
    codeBlocks,
  }
}
