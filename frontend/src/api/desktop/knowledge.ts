/** Registered knowledge-root or collection identity accepted by the narrow desktop bridge. */
interface OpenKnowledgeFolderParams { identity: string }
/** Open a backend-owned folder without granting arbitrary renderer filesystem access. */
export function openKnowledgeFolder(params: OpenKnowledgeFolderParams): Promise<void> { return window.desktop.openKnowledgeFolder(params.identity) }
