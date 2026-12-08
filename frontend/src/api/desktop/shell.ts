import type { NativeAttachmentResult } from '@/types/chat'

/** Open an explicitly clicked source through the desktop's URL validation. */
export function openSource(url: string): Promise<void> { return window.desktop.openSource(url) }
/** Copy explicitly selected code through the sandboxed desktop bridge. */
export function copyText(text: string): Promise<void> { return window.desktop.copyText(text) }
/** Open the application-owned user data directory for tools and skills. */
export function openDataFolder(): Promise<void> { return window.desktop.openDataFolder() }
/** Choose a host directory through the native folder dialog. */
export function chooseWorkspace(): Promise<string> { return window.desktop.chooseWorkspace() }
/** Maximum remaining attachment slots for one explicit clipboard paste. */
interface ClipboardFilesParams { limit: number }
/** Import native file-manager clipboard entries through the fixed desktop bridge. */
export function importClipboardFiles({ limit }: ClipboardFilesParams): Promise<NativeAttachmentResult[]> { return window.desktop.importClipboardFiles(limit) }
