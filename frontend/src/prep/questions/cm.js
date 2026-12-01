// The code editor of a coding or SQL question (CodeMirror 6). Loaded only when such a question is open (a dynamic
// import in CodeEditor.vue): the rest of the program does not carry it. Its colours are the program's tokens, so it
// follows the light and the dark theme without a theme of its own; the syntax colours are tokens too (each one is
// checked against the surfaces in tests/contrast.test.js as the calendar's text colours).
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, HighlightStyle, indentOnInput, indentUnit, syntaxHighlighting } from '@codemirror/language'
import { Compartment, EditorState } from '@codemirror/state'
import { drawSelection, EditorView, highlightActiveLine, highlightActiveLineGutter, keymap, lineNumbers, placeholder as hint } from '@codemirror/view'
import { tags as t } from '@lezer/highlight'

// Each language's grammar is a chunk of its own, loaded when an editor of that language opens.
async function language(key, dialect) {
  if (key === 'python') return (await import('@codemirror/lang-python')).python()
  if (key === 'java') return (await import('@codemirror/lang-java')).java()
  if (key === 'javascript' || key === 'typescript') return (await import('@codemirror/lang-javascript')).javascript({ typescript: key === 'typescript' })
  if (key === 'cpp') return (await import('@codemirror/lang-cpp')).cpp()
  if (key === 'sql') {
    const m = await import('@codemirror/lang-sql')
    const d = { postgresql: m.PostgreSQL, postgres: m.PostgreSQL, mysql: m.MySQL, mariadb: m.MySQL, sqlite: m.SQLite }[String(dialect || '').toLowerCase()]
    return m.sql({ dialect: d || m.StandardSQL })
  }
  return []
}

const theme = EditorView.theme({
  '&': { color: 'var(--text)', backgroundColor: 'var(--surface)', fontSize: 'var(--fs-sm)', height: '100%' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--mono)', lineHeight: '1.6', overflow: 'auto' },
  '.cm-content': { caretColor: 'var(--text)', padding: 'var(--s2) 0' },
  '.cm-cursor, .cm-dropCursor': { borderLeftColor: 'var(--text)' },
  '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': { backgroundColor: 'var(--primary-soft)' },
  '.cm-gutters': { backgroundColor: 'var(--surface-2)', color: 'var(--text-3)', border: 'none', borderRight: '1px solid var(--border)' },
  '.cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--surface-2) 60%, transparent)' },
  '.cm-activeLineGutter': { backgroundColor: 'var(--neutral-soft)', color: 'var(--text-2)' },
  '.cm-matchingBracket, &.cm-focused .cm-matchingBracket': { backgroundColor: 'var(--primary-soft)', outline: '1px solid var(--border-strong)' },
  '.cm-placeholder': { color: 'var(--text-3)' },
})
const colours = HighlightStyle.define([
  { tag: [t.keyword, t.controlKeyword, t.operatorKeyword, t.modifier, t.definitionKeyword, t.moduleKeyword], color: 'var(--ev-assessment-fg)' },
  { tag: [t.string, t.special(t.string), t.regexp], color: 'var(--ok)' },
  { tag: [t.number, t.bool, t.null, t.atom], color: 'var(--warn)' },
  { tag: [t.comment, t.lineComment, t.blockComment, t.docComment], color: 'var(--text-3)', fontStyle: 'italic' },
  { tag: [t.function(t.variableName), t.function(t.propertyName), t.definition(t.function(t.variableName))], color: 'var(--primary)' },
  { tag: [t.typeName, t.className, t.namespace, t.standard(t.typeName)], color: 'var(--ev-offer-fg)' },
  { tag: [t.propertyName, t.attributeName], color: 'var(--ev-follow-fg)' },
  { tag: t.invalid, color: 'var(--bad)' },
])

// An editor in `parent`. `onChange(text)` on every edit; the returned handle changes the text, the language and
// whether it can be edited, and goes away with destroy().
export function createEditor(parent, { doc = '', lang = '', dialect = '', readOnly = false, label = '', placeholder = '', onChange = () => {} }) {
  const langBox = new Compartment(), roBox = new Compartment()
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc,
      extensions: [
        lineNumbers(), highlightActiveLineGutter(), highlightActiveLine(), drawSelection(), history(), indentOnInput(), bracketMatching(),
        indentUnit.of('    '), EditorState.tabSize.of(4),
        // (Tab indents; Escape then Tab leaves the editor - CodeMirror's own way out for the keyboard)
        keymap.of([indentWithTab, ...defaultKeymap, ...historyKeymap]),
        syntaxHighlighting(colours), theme, langBox.of([]),
        roBox.of([EditorState.readOnly.of(readOnly), EditorView.editable.of(!readOnly)]),
        EditorView.contentAttributes.of({ 'aria-label': label, 'aria-multiline': 'true', spellcheck: 'false', autocorrect: 'off', autocapitalize: 'off' }),
        placeholder ? hint(placeholder) : [],
        EditorView.updateListener.of((u) => { if (u.docChanged) onChange(u.state.doc.toString()) }),
      ],
    }),
  })
  let asked = 0, gone = false
  // (a language asked for later wins over one still loading)
  async function setLang(key, d) {
    const mine = ++asked
    let ext = []
    try { ext = await language(key, d) } catch (e) { ext = [] }
    if (mine === asked && !gone) view.dispatch({ effects: langBox.reconfigure(ext) })
  }
  setLang(lang, dialect)
  return {
    view,
    setDoc(text) {
      const now = view.state.doc.toString()
      if (now !== text) view.dispatch({ changes: { from: 0, to: now.length, insert: text } })
    },
    setLang,
    setReadOnly(ro) { view.dispatch({ effects: roBox.reconfigure([EditorState.readOnly.of(ro), EditorView.editable.of(!ro)]) }) },
    focus() { view.focus() },
    destroy() { gone = true; view.destroy() },
  }
}
