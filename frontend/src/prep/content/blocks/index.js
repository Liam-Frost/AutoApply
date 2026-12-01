// Block type -> the component that draws it (contract 1.4). A type this page does not know, or a block without what
// its type needs, is drawn by UnknownBlock (its words, nothing else).
import { blockKey } from '../kinds'
import CodeBlock from './CodeBlock.vue'
import ContextRef from './ContextRef.vue'
import DefinitionBlock from './DefinitionBlock.vue'
import ExampleBlock from './ExampleBlock.vue'
import ListBlock from './ListBlock.vue'
import QuestionRef from './QuestionRef.vue'
import ResourceBlock from './ResourceBlock.vue'
import SetRef from './SetRef.vue'
import TableBlock from './TableBlock.vue'
import TextBlock from './TextBlock.vue'
import UnknownBlock from './UnknownBlock.vue'

export const BLOCKS = {
  markdown: TextBlock, takeaway: TextBlock, definition: DefinitionBlock, code: CodeBlock, example: ExampleBlock,
  table: TableBlock, steps: ListBlock, pitfalls: ListBlock, checklist: ListBlock, question_ref: QuestionRef,
  set_ref: SetRef, resource: ResourceBlock, context_ref: ContextRef, unknown: UnknownBlock,
}

// `type` (a string) or a whole block (then it is also checked that it has what its type needs).
export function blockRenderer(type) {
  const key = type && typeof type === 'object' ? blockKey(type) : String(type || '')
  return BLOCKS[key] || UnknownBlock
}
