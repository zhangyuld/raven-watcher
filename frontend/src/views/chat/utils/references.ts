import type { WebSource } from '@/types/chat'
import { sourceUrl } from './markdown'

/** Display-only projection; historical source text remains untouched in storage. */
interface ReferenceProjection { text: string; sources: WebSource[] }
/** Recognize only the former system footer with a complete URL/timestamp list at the end. */
export function projectReferences(text: string): ReferenceProjection {
  const marker = '\n\n参考来源（检索时间 UTC）：\n'
  const offset = text.lastIndexOf(marker)
  if (offset < 0) return { text, sources: [] }
  // A marker inside a fenced code block is answer content, not an application footer.
  if ((text.slice(0, offset).match(/^\s*(`{3,}|~{3,})/gm)?.length ?? 0) % 2) return { text, sources: [] }
  const lines = text.slice(offset + marker.length).trim().split('\n')
  const sources: WebSource[] = []
  for (const line of lines) {
    const match = line.match(/^- (https?:\/\/\S+) · (\d{4}-\d{2}-\d{2}T\S+)$/u)
    if (!match || !sourceUrl(match[1]!) || Number.isNaN(Date.parse(match[2]!))) return { text, sources: [] }
    sources.push({ url: match[1]!, retrieved_at: match[2]! })
  }
  return { text: text.slice(0, offset), sources }
}
