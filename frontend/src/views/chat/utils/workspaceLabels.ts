import type { WorkspaceOperation } from '@/types/chat'

/** Shared labels keep the three permission categories distinct. */
export const workspaceOperationLabels: Record<WorkspaceOperation, string> = {
  read: '读取',
  write: '新增／修改',
  delete: '删除',
}
