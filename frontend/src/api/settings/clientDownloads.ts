import type { ClientCatalog, ClientReleaseInput, ClientReleaseOperation, PublicClientRelease } from '@/types/clientDownloads'

/** Fetch only public installation records, including while signed out. */
export async function listPublishedClients(signal: AbortSignal): Promise<PublicClientRelease[]> {
	const response = await fetch('/downloads/index.json', { credentials: 'omit', cache: 'no-store', signal })
	if (!response.ok) throw new Error('暂时无法读取安装包列表')
	const records: PublicClientRelease[] = await response.json()
	return records.filter(item => item.visibility === 'showcase' ||
		typeof item.downloadPath === 'string' && /^\/downloads\/files\/[a-f0-9-]{36}\/[a-f0-9-]{36}$/.test(item.downloadPath))
}

/** Read the local release catalog, including drafts. */
export function readClientCatalog(): Promise<ClientCatalog> { return window.desktop.clientDownloads.read() }
/** Choose an installer through the trusted native file dialog. */
export function chooseClientInstaller(): ReturnType<typeof window.desktop.clientDownloads.choose> { return window.desktop.clientDownloads.choose() }
/** Save metadata and stage the selected installer as a draft. */
export function saveClientRelease(value: ClientReleaseInput): Promise<ClientCatalog> { return window.desktop.clientDownloads.save(value) }
/** Select the record and explicit visibility action. */
interface ChangeClientReleaseParams { id: string; operation: ClientReleaseOperation }
/** Publish, unpublish or remove an installer using the administrator bridge. */
export function changeClientRelease(value: ChangeClientReleaseParams): Promise<ClientCatalog> { return window.desktop.clientDownloads.change(value) }
/** Save the origin used to copy externally usable download links. */
export function saveClientDownloadOrigin(origin: string): Promise<ClientCatalog> { return window.desktop.clientDownloads.saveOrigin(origin) }
