import { request } from '@/http/request'

/** Settings domains supported by the standalone automatic recall test. */
export type RetrievalDomain = 'knowledge' | 'graph' | 'memory'
export type GraphMarkAction = 'prefer' | 'demote' | 'exclude' | 'clear'

/** Ranked result with bounded evidence and domain-specific vector metrics. */
export interface RetrievalHit {
  id?: string
  title: string
  text: string
  kind: 'document' | 'entity' | 'relation' | 'memory' | 'summary'
  score: number
  matches: string[]
  channels?: string[]
  locator?: string
  semantic?: number | null
  evidence?: { title: string; text: string }[]
}

/** Query plan, eligible hits and exclusions from the actual selector. */
export interface RetrievalTestResult {
  queries: string[]
  entities: string[]
  terms: string[]
  topics: string[]
  notices: string[]
  hits: RetrievalHit[]
  counts: Record<string, number>
  filtered: { id?: string; title: string; reason: string; score?: number | null }[]
  checks: { id: string; title: string; expected: boolean; returned: boolean }[]
  marks: { id: string; title: string; action: Exclude<GraphMarkAction, 'clear'>; status: string }[]
}

/** Test input; omitted libraries follow the saved chat defaults. */
interface RetrievalTestInput {
  domain: RetrievalDomain
  persona_id: string
  question: string
  library_ids?: string[]
}

/** Run retrieval without attaching results to a conversation. */
export function testRetrieval(value: RetrievalTestInput): Promise<RetrievalTestResult> {
  return request('/retrieval/test', { method: 'POST', body: value })
}

/** Read the opt-in for online graph ranking. */
export function graphRankingOptions(): Promise<{ embedding: boolean }> {
  return request('/retrieval/graph/options')
}

/** Save consent to send eligible graph relation excerpts for vector ranking. */
export function saveGraphRankingOptions(embedding: boolean): Promise<{ embedding: boolean }> {
  return request('/retrieval/graph/options', { method: 'PUT', body: { embedding } })
}

/** One expected outcome for a visible graph relation. */
interface GraphMarkInput { persona_id: string; question: string; relation_id: string; action: GraphMarkAction }
/** Save or clear a live correction for this question. */
export function saveGraphMark(value: GraphMarkInput): Promise<{ saved: boolean }> {
  return request('/retrieval/graph/mark', { method: 'PUT', body: value })
}

/** A query-specific correction for one document chunk or memory record. */
interface RetrievalItemMarkInput {
  domain: Exclude<RetrievalDomain, 'graph'>
  persona_id: string
  question: string
  item_id: string
  action: GraphMarkAction
}
/** Save or undo a correction in the selected retrieval domain. */
export function saveRetrievalItemMark({ domain, ...value }: RetrievalItemMarkInput): Promise<{ saved: boolean }> {
  return request(`/retrieval/${domain}/item-mark`, { method: 'PUT', body: value })
}
