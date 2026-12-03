/** Supported downloadable clients. */
export type ClientPlatform = 'windows-host' | 'windows-remote' | 'android'
export type ClientReleaseVisibility = 'download' | 'showcase'
export interface ClientReleaseMetadata { title: string; platform: ClientPlatform; version: string; notes: string; visibility?: ClientReleaseVisibility; sortOrder?: number }
/** Assignment to an immutable copy in the host's release directory. */
export interface ClientArtifact { id: string; name: string; size: number; sha256: string }
export interface ClientReleaseDraft extends ClientReleaseMetadata { artifact: ClientArtifact | null }
export interface ClientRelease { id: string; draft: ClientReleaseDraft; published: (ClientReleaseDraft & { publishedAt: string }) | null }
export interface ClientCatalog { origin: string; releases: ClientRelease[] }
export interface PublicClientRelease extends ClientReleaseMetadata {
	id: string
	name?: string
	size?: number
	sha256?: string
	publishedAt: string
	downloadPath?: string
}
/** Draft metadata and the optional native selection token for a replacement file. */
export interface ClientReleaseInput extends Omit<ClientReleaseMetadata, 'platform'> { platform: ClientPlatform | ''; id?: string; fileToken?: string }
export type ClientReleaseOperation = 'publish' | 'unpublish' | 'remove'

/** Fixed operations exposed by the local administrator bridge. */
export interface ClientDownloadsBridge {
	read(): Promise<ClientCatalog>
	choose(): Promise<{ token: string; name: string } | null>
	save(value: ClientReleaseInput): Promise<ClientCatalog>
	change(value: { id: string; operation: ClientReleaseOperation }): Promise<ClientCatalog>
	saveOrigin(origin: string): Promise<ClientCatalog>
}
