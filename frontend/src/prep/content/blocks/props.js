// The props every block renderer takes (registry.js blockRenderer): the block, the claims its marks name, the session
// (for what is live: the round's date, its parts) and the piece it is in.
export const BLOCK_PROPS = {
  block: { type: Object, required: true },
  claims: { type: Array, default: () => [] },
  session: { type: Object, default: null },
  artifact: { type: Object, default: null },
}
