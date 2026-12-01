<script>
// Text of a piece of content: Markdown (md.js - everything escaped first) with its citation marks drawn as Cite.vue.
// The Markdown comes back as a tree (mdtree.js) that is drawn here with Vue, so no HTML string of the content ever
// reaches the page; a link opens in a new tab (noopener) and only to a web or mail address. Props stay as they are:
// other pages use it.
//
//   <RichText :text="block.text" :claims="claims" />            a block of Markdown
//   <RichText :text="item" :claims="claims" inline />          one line (a list item, a cell): no paragraph around it
//   <RichText :nodes="tableTree(…)" :claims="claims" />        nodes made elsewhere (a table block)
import { computed, h } from 'vue'
import Cite from './Cite.vue'
import { claimIndex } from './cite'
import { inlineTree, mdTree } from './mdtree'

function draw(nodes) {
  return nodes.map((n) => {
    if (typeof n === 'string') return n
    if (n.cite) return h(Cite, { n: n.cite.n, claim: n.cite })
    // a table scrolls inside itself (and can be scrolled from the keyboard); nothing else gets more than md.js gave it
    if (n.tag === 'table') return h('div', { class: 'pc-table-wrap', tabindex: 0 }, [h('table', n.attrs, draw(n.children))])
    return h(n.tag, n.attrs, draw(n.children || []))
  })
}

export default {
  name: 'RichText',
  props: {
    text: { type: String, default: '' },
    claims: { type: Array, default: () => [] },
    inline: Boolean,          // one line: drawn in a span, without the paragraph
    shift: { type: Number, default: 1 },      // Markdown headings this many levels under the default (a section's title is above them)
    nodes: { type: Array, default: null },     // a tree made already (tableTree); `text` is then not read
  },
  setup(props) {
    const index = computed(() => claimIndex(props.claims))
    const tree = computed(() => props.nodes || (props.inline ? inlineTree(props.text, index.value) : mdTree(props.text, index.value, { shift: props.shift })))
    return () => (props.inline ? h('span', { class: 'pc-inline', 'data-notr': '' }, draw(tree.value)) : h('div', { class: 'md prep-md pc-md', 'data-notr': '' }, draw(tree.value)))
  },
}
</script>
