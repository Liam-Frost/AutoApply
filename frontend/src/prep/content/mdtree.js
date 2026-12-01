// Markdown with citation marks, as a tree of nodes the page draws with Vue (RichText.vue) - not as an HTML string.
//
// The Markdown itself is md.js's (the one renderer of the program; it escapes everything first, so the only tags in
// what it returns are its own). Its output is read back here into { tag, attrs, children } and text, keeping only the
// tags and attributes md.js makes (a link only to http(s) or mailto) - so nothing of the content can become markup,
// a script or a handler, whatever it holds. A citation token is put through the Markdown as a placeholder that
// Markdown leaves alone and comes back as { cite: claim }, which the page draws as Cite.vue.
// Pure: tests/prep-content.test.js.
import { renderMarkdown } from '../../md'
import { CITE } from './cite'

const OPEN = '\u0002', CLOSE = '\u0003'
const MARK = /\u0002(\d+)\u0003/g

const TAGS = new Set(['p', 'br', 'strong', 'em', 'code', 'pre', 'h3', 'h4', 'h5', 'h6', 'hr', 'blockquote', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'ul', 'ol', 'li', 'a', 'span'])
const VOID = new Set(['br', 'hr'])
const unescape = (s) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&')
const SAFE_URL = /^(https?:\/\/|mailto:)/i

function attrsOf(tag, raw) {
  const got = {}
  for (const m of raw.matchAll(/([a-z-]+)="([^"]*)"/g)) got[m[1]] = unescape(m[2]).replace(MARK, '')
  if (tag === 'a') return SAFE_URL.test(got.href || '') ? { href: got.href, target: '_blank', rel: 'noopener noreferrer' } : null
  if (tag === 'span') return got.class === 'tag warn' ? { class: 'tag warn' } : {}
  return {}
}

// Text with placeholders -> text and cite nodes.
function textNodes(text, cites) {
  const out = []
  let at = 0
  for (const m of text.matchAll(MARK)) {
    if (m.index > at) out.push(text.slice(at, m.index))
    const c = cites[+m[1]]
    if (c) {
      // a mark sits right after its words: the space the text had before it (and between two marks) goes
      const last = out.length - 1
      if (typeof out[last] === 'string') { out[last] = out[last].replace(/[ \t]+$/, ''); if (!out[last]) out.pop() }
      out.push({ cite: c })
    }
    at = m.index + m[0].length
  }
  if (at < text.length) out.push(text.slice(at))
  return out
}

// md.js's HTML -> nodes. `shift`: headings one or more levels lower (a section's own title is the heading above them).
export function htmlTree(html, cites = [], { shift = 0 } = {}) {
  const root = { tag: '', children: [] }
  const stack = [root]
  const TAG = /<(\/?)([a-z][a-z0-9]*)((?:\s+[a-z-]+="[^"]*")*)\s*\/?>/g
  let at = 0
  const text = (s) => { if (s) stack[stack.length - 1].children.push(...textNodes(unescape(s), cites)) }
  for (const m of html.matchAll(TAG)) {
    text(html.slice(at, m.index))
    at = m.index + m[0].length
    let tag = m[2]
    if (!TAGS.has(tag)) continue
    if (/^h[3-6]$/.test(tag) && shift) tag = 'h' + Math.min(6, +tag[1] + shift)
    if (m[1]) {
      // the closing tag of the innermost open one with this name (md.js's output is well formed)
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].src === m[2]) {
          const node = stack[i]
          stack.length = i
          // a mark inside a link would be a button inside a link: it goes right after the link
          if (node.tag === 'a') {
            const marks = node.children.filter((c) => c && c.cite)
            node.children = node.children.filter((c) => !(c && c.cite))
            stack[stack.length - 1].children.push(...marks)
          }
          break
        }
      }
      continue
    }
    const attrs = attrsOf(tag, m[3] || '')
    // a link to something that is not http(s) / mailto is its words alone (md.js makes none, but nothing is assumed)
    const node = attrs === null ? { tag: 'span', attrs: {}, children: [], src: m[2] } : { tag, attrs, children: [], src: m[2] }
    stack[stack.length - 1].children.push(node)
    if (!VOID.has(tag)) stack.push(node)
  }
  text(html.slice(at))
  const strip = (n) => { if (n && typeof n === 'object' && 'src' in n) { delete n.src; n.children.forEach(strip) } return n }
  return root.children.map(strip)
}

// Markdown (with citation tokens) -> nodes. Tokens of claims not in `index` are dropped.
export function mdTree(text, index, opts = {}) {
  const cites = []
  const src = String(text ?? '').replace(CITE, (all, id) => {
    const c = index && index.get(Number(id))
    if (!c) return ''
    cites.push(c)
    return OPEN + (cites.length - 1) + CLOSE
  })
  return htmlTree(renderMarkdown(src), cites, opts)
}

// One line of Markdown (a table cell, a list item, a definition's term): the same, without the paragraph around it.
export function inlineTree(text, index) {
  const nodes = mdTree(String(text ?? '').replace(/\s*\n\s*/g, ' '), index)
  return nodes.length === 1 && nodes[0].tag === 'p' ? nodes[0].children : nodes
}

// A table block's cells as a table of nodes (each cell one line of Markdown with its marks).
export function tableTree(columns, rows, index) {
  const cols = (columns || []).map((c) => String(c ?? ''))
  const width = Math.max(cols.length, ...(rows || []).map((r) => (Array.isArray(r) ? r.length : 0)), 0)
  const cell = (tag, v) => ({ tag, attrs: {}, children: inlineTree(v, index) })
  const head = cols.length ? [{ tag: 'thead', attrs: {}, children: [{ tag: 'tr', attrs: {}, children: Array.from({ length: width }, (_, i) => cell('th', cols[i] ?? '')) }] }] : []
  const body = { tag: 'tbody', attrs: {}, children: (rows || []).filter(Array.isArray).map((r) => ({ tag: 'tr', attrs: {}, children: Array.from({ length: width }, (_, i) => cell('td', r[i] ?? '')) })) }
  return [{ tag: 'table', attrs: {}, children: [...head, body] }]
}
