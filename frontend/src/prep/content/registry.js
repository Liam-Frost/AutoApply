// The Content Renderer Registry (docs/private/PREP_WORKSPACE_CONTRACT.md 5.2): which component draws a piece of
// preparation content, and which draws a block inside it. Every renderer takes `:artifact :content :claims :session`
// (some take more: a question set its public `questions`, a checklist its `progress`); every block renderer
// `:block :claims :session :artifact`. A type, a schema or a block this page does not know is drawn by a safe fallback
// - its words, never raw HTML, never code that runs.
import '../../styles/prep-study.css'
import { rendererKey } from './kinds'
import ChecklistDoc from './types/ChecklistDoc.vue'
import FallbackDoc from './types/FallbackDoc.vue'
import LegacyDoc from './types/LegacyDoc.vue'
import QuestionSetDoc from './types/QuestionSetDoc.vue'
import ResourceDoc from './types/ResourceDoc.vue'
import SectionsDoc from './types/SectionsDoc.vue'

export { blockRenderer } from './blocks/index'
export { CTYPES, BLOCK_TYPES, SCHEMA_VERSION, ctypeOf, rendererKey, sectionsOf } from './kinds'

const RENDERERS = {
  knowledge_module: SectionsDoc,
  interview_guide: SectionsDoc,
  company_brief: SectionsDoc,
  question_set: QuestionSetDoc,
  checklist: ChecklistDoc,
  external_resource: ResourceDoc,
  legacy_document: LegacyDoc,
  fallback: FallbackDoc,
}

// By type name: '' is the legacy document; a name this page does not know gets the fallback.
export const rendererFor = (ctype) => RENDERERS[String(ctype || '') || 'legacy_document'] || FallbackDoc
// By the artifact itself: also a newer schema or a content that is missing or malformed gets the fallback.
export const rendererOf = (artifact, content) => RENDERERS[rendererKey(artifact, content)] || FallbackDoc
