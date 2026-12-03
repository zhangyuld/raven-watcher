import type { RemoteAccessInput, RemoteAccessStatus } from '@/types/desktop'
/** Read desktop-only browser listener state without exposing its password hash. */
export function getRemoteAccess(): Promise<RemoteAccessStatus> { return window.desktop.remoteStatus() }
/** Explicit listener enablement and optional access-password replacement. */
interface SaveRemoteAccessParams { value: RemoteAccessInput }
/** Save device-local access preferences through the trusted native bridge. */
export function saveRemoteAccess({ value }: SaveRemoteAccessParams): Promise<RemoteAccessStatus> { return window.desktop.configureRemote(value) }
