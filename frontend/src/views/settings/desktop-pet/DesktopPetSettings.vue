<script setup lang="ts">
import { computed } from 'vue'
import { useDesktopPet } from './useDesktopPet'
import type { DesktopPetStatus } from './types'

const { state, execute, configure, refresh } = useDesktopPet()
const labels: Record<DesktopPetStatus['activity'], string> = {
  idle: '待机', thinking: '思考中', working: '执行中', success: '已完成', error: '任务失败',
}
const busy = computed(() => Boolean(state.action || state.status?.busy))
const summary = computed(() => {
  if (!state.status) return '正在读取状态'
  if (!state.status.version) return '未安装'
  return state.status.running ? labels[state.status.activity] : '已停止'
})
</script>

<template>
  <section class="desktop-pet" aria-label="桌宠">
    <header class="desktop-pet__header">
      <div><h2 class="settings-module-title">桌宠</h2><p class="muted settings-module-description">在 Windows 桌面显示渡鸦的任务进度。</p></div>
      <el-tag :type="state.status?.running ? 'success' : 'info'" effect="plain" role="status">{{ summary }}</el-tag>
    </header>

    <p v-if="state.error || state.status?.error" class="error" role="alert">{{ state.error || state.status?.error }}</p>
    <el-button v-if="!state.status && state.error" @click="refresh">重试</el-button>

    <template v-if="state.status">
      <p v-if="!state.status.canManage" class="muted">请使用管理员账户管理桌宠。</p>
      <div class="desktop-pet__row">
        <div>
          <strong>dsh-pet</strong>
          <p class="muted">{{ state.status.version ? `版本 ${state.status.version}` : '安装后即可启动桌宠' }}</p>
          <p v-if="state.status.updateChecked && !state.status.availableVersion" class="muted">当前已是最新版本</p>
        </div>
        <div v-if="state.status.canManage" class="desktop-pet__actions">
          <el-button v-if="!state.status.version" type="primary" :disabled="busy" :loading="state.action === 'install'" @click="execute('install')">安装桌宠</el-button>
          <template v-else>
            <el-button v-if="state.status.running" :disabled="busy" :loading="state.action === 'stop'" @click="execute('stop')">停止</el-button>
            <el-button v-else type="primary" :disabled="busy" :loading="state.action === 'start'" @click="execute('start')">启动</el-button>
            <el-button v-if="state.status.availableVersion" :disabled="busy" :loading="state.action === 'update'" @click="execute('update')">更新到 {{ state.status.availableVersion }}</el-button>
            <el-button v-else :disabled="busy" :loading="state.action === 'check'" @click="execute('check')">检查更新</el-button>
          </template>
        </div>
      </div>
      <div class="desktop-pet__row">
        <span>随渡鸦启动</span>
        <el-switch aria-label="随渡鸦启动" :model-value="state.status.autoStart" :disabled="busy || !state.status.canManage" @change="configure('autoStart', Boolean($event))" />
      </div>
      <div class="desktop-pet__row">
        <span>同步任务状态</span>
        <el-switch aria-label="同步任务状态" :model-value="state.status.sync" :disabled="busy || !state.status.canManage" @change="configure('sync', Boolean($event))" />
      </div>
    </template>
  </section>
</template>

<style scoped lang="scss">
.desktop-pet {
  &__header, &__row { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  &__row { border-top: 1px solid var(--el-border-color-lighter); padding: 13px 0; flex-wrap: wrap; }
  &__actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
  .el-button + .el-button { margin-left: 0; }
}
</style>
