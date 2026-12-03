import type { InjectionKey } from 'vue'
import type { PreviewDocument } from '@/types/documentPreview'

/** Open a document in the current conversation workspace. */
export const attachmentPreviewKey: InjectionKey<(item: PreviewDocument) => void> = Symbol('chat-attachment-preview')
