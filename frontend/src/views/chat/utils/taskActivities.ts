import type { MessageActivity } from '@/types/chat'

/** Hide only the old application's extraction start/result pairs, retaining real agent tool records. */
export function visibleTaskActivities(items: MessageActivity[]): MessageActivity[] {
  const result: MessageActivity[] = []
  let extractionResult = false
  for (const item of items) {
    if (/^正在从本轮用户消息提取(长期记忆|知识图谱)候选，确认后才保存为正式数据$/.test(item.text)) { extractionResult = true; continue }
    if (extractionResult) { extractionResult = false; continue }
    if (/^(长期记忆|知识图谱)提取：\d+ 条候选待审核$/.test(item.text)) continue
    result.push(item)
  }
  return result
}
