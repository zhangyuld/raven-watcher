<script setup lang="ts">
import { MoreFilled } from '@element-plus/icons-vue'
import { ElMessageBox } from 'element-plus'
import { androidShell, openAndroidAction } from '@/api/desktop/android'

/** Keep page reload distinct from refreshing the current conversation's records. */
async function command(action: string): Promise<void> {
  if (androidShell && (action === 'address' || action === 'reload' || action === 'about')) { openAndroidAction(action); return }
  if (action === 'reload') {
    try { await ElMessageBox.confirm('重新加载整个页面？电脑端任务会继续运行。', '重新加载', { confirmButtonText: '重新加载', cancelButtonText: '取消' }); window.location.reload() }
    catch { /* Cancelling keeps the current page and draft intact. */ }
  }
}
</script>

<template>
  <el-dropdown trigger="click" @command="command">
    <el-button text circle :icon="MoreFilled" aria-label="更多" title="更多" />
    <template #dropdown>
      <el-dropdown-menu>
        <el-dropdown-item v-if="androidShell" command="address">修改服务地址</el-dropdown-item>
        <el-dropdown-item command="reload">重新加载</el-dropdown-item>
        <el-dropdown-item v-if="androidShell" command="about">关于渡鸦</el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>
