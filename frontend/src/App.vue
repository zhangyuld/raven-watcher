<script setup lang="ts">
import { RouterView } from 'vue-router'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { remoteDesktop } from '@/api/desktop/browser'
import WorkbenchShell from '@/layout/index.vue'
const mobile = useMobileLayout()
</script>

<template>
	<WorkbenchShell>
		<RouterView v-slot="{ Component, route }">
			<Transition name="mobile-page" :css="mobile" :mode="mobile ? 'out-in' : undefined">
				<KeepAlive :max="2">
					<component :is="Component" v-if="mobile || remoteDesktop" :key="route.name" />
				</KeepAlive>
			</Transition>
			<component :is="Component" v-if="!mobile && !remoteDesktop" />
		</RouterView>
	</WorkbenchShell>
</template>
