import { h, ref } from 'vue'
import { ElCheckbox, ElMessageBox } from 'element-plus'
import { conversationWorkspaceFiles } from '@/api/chat'

/** Display the verified file list and return a cleanup token only after explicit opt-in. */
export async function confirmConversationDeletion(conversationId: string, message: string, title: string): Promise<string | undefined> {
  const preview = await conversationWorkspaceFiles({ conversationId })
  const cleanup = ref(false)
  await ElMessageBox.confirm(message, title, {
    confirmButtonText: '删除',
    cancelButtonText: '取消',
    type: 'warning',
    customClass: 'chat-delete-confirm',
    message: () => h('div', [
      h('p', message),
      ...(preview.files.length ? [
        h(ElCheckbox, {
          modelValue: cleanup.value,
          'onUpdate:modelValue': (value: boolean | string | number) => { cleanup.value = value === true },
        }, () => `同时移除 ${preview.files.length} 个关联的工作区生成文件`),
        h('ul', preview.files.map(file => h('li', file))),
      ] : []),
    ]),
  })
  return cleanup.value ? preview.token : undefined
}
