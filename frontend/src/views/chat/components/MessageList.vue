<script setup lang="ts">
import { computed, nextTick, onActivated, onDeactivated, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import type { Message } from '@/types/chat'
import MessageItem from '@/views/chat/components/MessageItem.vue'
import MessageNotice from '@/views/chat/components/MessageNotice.vue'
import ReturnToBottom from './ReturnToBottom.vue'
import ravenLogo from '@/assets/branding/raven.png'
import ravenDarkLogo from '@/assets/branding/raven-dark.png'
import { useWindowState } from '@/hooks/desktop/useWindowState'
import { useMessageSelection } from '@/hooks/chat/useMessageSelection'
import { useMobileLayout } from '@/hooks/layout/useMobileLayout'
import { MULTI_PERSONA_DISCUSSION_ENABLED } from '@/config/features'
/** Conversation messages and labels used by all message items. */
const props = defineProps<{ messages: Message[]; actionDisabled?: boolean; activeRun?: boolean; memberCount?: number; assistantName: string; userName: string; historyKey: string; readingKey?: string; loading: boolean; hasMore: boolean; olderLoading: boolean; olderError: string; hasNewer?: boolean; newerLoading?: boolean; newerError?: string; notice: string; recoveryNotice?: string; welcome: string }>()
/** Request the preceding page when the reader reaches the top. */
const emit = defineEmits<{ older: []; newer: []; latest: []; viewed: [messageId: string]; edit: [message: Message]; retry: [message: Message]; locate: [id: string]; continue: []; remove: [turnIds: string[]]; refresh: [] }>()
const { turnIds, selecting, toggle, clear } = useMessageSelection(() => props.historyKey)
const scrollArea = ref<HTMLElement | null>(null)
const readEnd = ref<HTMLElement | null>(null)
const contentArea = ref<HTMLElement | null>(null)
const taskTail = ref<HTMLElement | null>(null)
/** Keep just enough space after the last message to align an expanded reply. */
const taskAlignment = ref<{ id: string; reserve: number } | null>(null)
let anchoringTask = false
const nativeWindow = useWindowState()
const endVisible = ref(false)
const highlighted = ref('')
let highlightTimer: ReturnType<typeof setTimeout> | undefined
let active = true
let savedPosition: { key: string; top: number; follow: boolean } | null = null
/** Keep recent reading positions independently of the currently rendered conversation. */
const readingPositions = new Map<string, { top: number; follow: boolean }>()
/** Capture before Vue detaches the cached page, when the browser still has its scroll position. */
onBeforeRouteLeave(() => {
	const area = scrollArea.value
	if (area) savedPosition = { key: props.historyKey, top: area.scrollTop, follow: !taskAlignment.value && !props.hasNewer && distanceFromBottom.value < 120 }
})
onDeactivated(() => {
	active = false
})
/** Restore the same reading position, or follow output if the reader had been at the end. */
onActivated(async () => {
	active = true
	if (!savedPosition) return
	const saved = savedPosition
	savedPosition = null
	await nextTick()
	const area = scrollArea.value
	if (!area) return
	if (saved.key !== props.historyKey) {
		followTail = true
		area.scrollTop = area.scrollHeight
		measureDistance()
		return
	}
	followTail = saved.follow
	adjusting = true
	area.scrollTop = saved.follow ? area.scrollHeight : saved.top
	requestAnimationFrame(() => {
		adjusting = false
		measureDistance()
	})
})
const latest = computed(() => props.messages.filter((item) => item.role === 'assistant').at(-1))
const latestCompleted = computed(() => props.messages.filter((item) => item.role === 'assistant' && item.status === 'completed').at(-1))
const continueMessageId = computed(() => {
	if (!MULTI_PERSONA_DISCUSSION_ENABLED) return ''
	const userIndex = props.messages.map((item) => item.role).lastIndexOf('user')
	const endIndex = props.messages.map((item) => item.event_kind).lastIndexOf('discussion_end')
	return endIndex > userIndex ? props.messages[endIndex]?.id : ''
})
/** Keep a missing or system reference distinct from the user's own message. */
function replyLabel(id?: string): string {
	const target = props.messages.find((item) => item.id === id)
	return !target ? '前面的发言' : target.role === 'user' ? '你' : target.role === 'event' ? '系统通知' : target.assistant_name || props.assistantName
}
const distanceFromBottom = ref(0)
const mobile = useMobileLayout()
const mobileReturnVisible = ref(false)
watch([distanceFromBottom, () => props.historyKey], ([distance, key], [, previousKey]) => {
	mobileReturnVisible.value = distance > 240 || (key === previousKey && mobileReturnVisible.value && distance > 100)
})
const running = computed(() => !!props.activeRun || (latest.value?.role === 'assistant' && ['pending', 'running'].includes(latest.value.status)))
let resizeObserver: ResizeObserver | undefined
let returningToTail = false
/** Update the affordance without changing the user's follow-output preference. */
function measureDistance(): void {
	const area = scrollArea.value
	distanceFromBottom.value = area ? Math.max(0, area.scrollHeight - (taskAlignment.value?.reserve ?? 0) - area.scrollTop - area.clientHeight) : 0
}
/** Place the persona label at the top after a deliberate expansion on mobile. */
async function openTask(id: string): Promise<void> {
	if (!mobile.value) return
	taskAlignment.value = { id, reserve: 0 }
	anchoringTask = true
	followTail = false
	returningToTail = false
	await nextTick()
	const area = scrollArea.value
	const tail = taskTail.value
	const heading = area?.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(id)}"] [data-reply-heading]`)
	if (taskAlignment.value?.id !== id) return
	if (!area || !tail || !heading) { closeTask(id); return }
	const viewportTop = area.getBoundingClientRect().top
	const top = Math.max(0, area.scrollTop + heading.getBoundingClientRect().top - viewportTop - 12)
	const naturalEnd = area.scrollTop + tail.getBoundingClientRect().top - viewportTop + parseFloat(getComputedStyle(area).paddingBottom)
	taskAlignment.value.reserve = Math.max(0, Math.ceil(top + area.clientHeight - naturalEnd))
	await nextTick()
	if (taskAlignment.value?.id !== id || !anchoringTask) return
	const instant = window.matchMedia('(prefers-reduced-motion: reduce)').matches
	anchoringTask = !instant && Math.abs(area.scrollTop - top) > 1
	area.scrollTo({ top, behavior: instant ? 'instant' : 'smooth' })
	measureDistance()
}
/** Release alignment when the corresponding process closes. */
function closeTask(id: string): void {
	if (taskAlignment.value?.id !== id) return
	taskAlignment.value = null
	anchoringTask = false
	void nextTick(measureDistance)
}
/** Return explicitly to the newest content and resume following subsequent output. */
async function returnToBottom(): Promise<void> {
	if (taskAlignment.value) closeTask(taskAlignment.value.id)
	if (props.hasNewer) { emit('latest'); return }
	const area = scrollArea.value
	if (!area) return
	followTail = true
	returningToTail = true
	olderAnchor = null
	await nextTick()
	area.scrollTo({ top: area.scrollHeight, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
}
/** Center a loaded match inside this message list and highlight it briefly. */
async function scrollToMessage(id: string): Promise<boolean> {
	if (taskAlignment.value) closeTask(taskAlignment.value.id)
	await nextTick()
	const area = scrollArea.value
	const target = area?.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(id)}"]`)
	if (!area || !target) return false
	followTail = false
	returningToTail = false
	adjusting = true
	const bounds = target.getBoundingClientRect()
	const top = bounds.top - area.getBoundingClientRect().top + area.scrollTop
	area.scrollTop = top - Math.max(0, (area.clientHeight - bounds.height) / 2)
	highlighted.value = id
	clearTimeout(highlightTimer)
	highlightTimer = setTimeout(() => { highlighted.value = '' }, 2200)
	requestAnimationFrame(() => { adjusting = false; measureDistance() })
	return true
}
defineExpose({ scrollToMessage, returnToBottom })
/** Complete smooth scrolling without treating its intermediate positions as manual scrolling. */
function finishReturn(): void {
	if (anchoringTask) {
		anchoringTask = false
		measureDistance()
		return
	}
	returningToTail = false
	handleScroll()
}
/** A wheel or touch gesture always takes reading control back from automatic following. */
function cancelReturn(): void {
	returningToTail = false
	anchoringTask = false
}
interface ScrollTouch { x: number; y: number }
let scrollTouch: ScrollTouch | null = null
/** Blur only the composer, leaving selection, menus and search fields alone. */
function dismissComposerKeyboard(): void {
	const target = document.activeElement
	if (target instanceof HTMLElement && target.matches('.composer textarea, .composer [contenteditable="true"]')) target.blur()
}
/** Record the gesture origin without treating automated scroll events as touch input. */
function startScrollTouch(event: TouchEvent): void {
	cancelReturn()
	const point = event.touches[0]
	scrollTouch = mobile.value && event.touches.length === 1 && point ? { x: point.clientX, y: point.clientY } : null
}
/** Swiping towards older messages dismisses the keyboard after a small intentional movement. */
function moveScrollTouch(event: TouchEvent): void {
	const point = event.touches[0]
	if (!scrollTouch || !point || event.touches.length !== 1) return
	const travel = point.clientY - scrollTouch.y
	if (travel < 16 || travel < Math.abs(point.clientX - scrollTouch.x) || !scrollArea.value?.scrollTop) return
	scrollTouch = null
	dismissComposerKeyboard()
}
/** Handle a mouse or trackpad scrolling towards older messages on the narrow layout. */
function wheelHistory(event: WheelEvent): void {
	cancelReturn()
	if (mobile.value && event.deltaY < 0 && scrollArea.value?.scrollTop) dismissComposerKeyboard()
}
let observer: IntersectionObserver | undefined
/** Acknowledge completed output only when its end is actually visible in the foreground. */
function acknowledge(): void {
	const end = readEnd.value?.getBoundingClientRect()
	const viewport = scrollArea.value?.getBoundingClientRect()
	if (active && !props.loading && !props.hasNewer && nativeWindow.focused && endVisible.value && end && viewport && end.top >= viewport.top && end.bottom <= viewport.bottom && latestCompleted.value) emit('viewed', latestCompleted.value.id)
}
watch(() => [nativeWindow.focused, endVisible.value, latestCompleted.value?.id, props.activeRun, props.loading, props.hasNewer], acknowledge, { flush: 'post' })
onMounted(() => {
	resizeObserver = new ResizeObserver(scheduleContentScroll)
	if (scrollArea.value) resizeObserver.observe(scrollArea.value)
	if (contentArea.value) resizeObserver.observe(contentArea.value)
	observer = new IntersectionObserver(
		(entries) => {
			endVisible.value = entries[0]?.isIntersecting ?? false
		},
		{ root: scrollArea.value, threshold: 1 }
	)
	if (readEnd.value) observer.observe(readEnd.value)
})
watch(
	contentArea,
	(current, previous) => {
		if (previous) resizeObserver?.unobserve(previous)
		if (current) resizeObserver?.observe(current)
	},
	{ flush: 'post' }
)
watch(readEnd, (current, previous) => {
	if (previous) observer?.unobserve(previous)
	if (current) observer?.observe(current)
})
onBeforeUnmount(() => {
	observer?.disconnect()
	resizeObserver?.disconnect()
	cancelAnimationFrame(contentFrame)
	clearTimeout(highlightTimer)
})
let followTail = true
let adjusting = false
let revision = 0
let contentFrame = 0
/** Follow rendered height changes once per frame, without measuring every historical bubble. */
function scheduleContentScroll(): void {
	if (contentFrame) return
	contentFrame = requestAnimationFrame(() => {
		contentFrame = 0
		const area = scrollArea.value
		if (!active || !area) return
		if (followTail && !returningToTail && !adjusting) area.scrollTop = area.scrollHeight
		measureDistance()
	})
}
/** Preserve the original reading target across the loading/error bubble transition. */
let olderAnchor: { node: HTMLElement; top: number } | null = null
/** Follow streaming output only while the reader stays near the bottom. */
function handleScroll(): void {
	measureDistance()
	const area = scrollArea.value
	if (!area || adjusting || anchoringTask) return
	if (!returningToTail && !taskAlignment.value) followTail = !props.hasNewer && distanceFromBottom.value < 120
	if (!returningToTail && area.scrollTop < 48 && props.hasMore && !props.loading && !props.olderLoading && !props.olderError) emit('older')
	else if (distanceFromBottom.value < 60 && props.hasNewer && !props.loading && !props.newerLoading && !props.newerError) emit('newer')
}
watch(
	() => [props.historyKey, props.loading, props.notice, props.olderError, props.olderLoading, props.messages[0]?.id ?? '', props.messages.map((item) => `${item.id}:${item.content.length}:${item.reasoning.length}:${item.activities?.length ?? 0}:${item.error}`).join(','), props.readingKey, props.hasNewer] as const,
	async (current, previous) => {
		if (!active) return
		const area = scrollArea.value
		if (!area) return
		const ticket = ++revision
		const reset = current[0] !== previous?.[0] || (previous?.[1] && !current[1])
		const previousReadingKey = previous?.[7]
		if (previousReadingKey && previousReadingKey !== current[7] && !previous[1]) {
			readingPositions.delete(previousReadingKey)
			readingPositions.set(previousReadingKey, { top: area.scrollTop, follow: !taskAlignment.value && !previous[8] && distanceFromBottom.value < 120 })
			if (readingPositions.size > 12) readingPositions.delete(readingPositions.keys().next().value!)
		}
		const restored = reset && current[7] && !current[1] &&
			(previousReadingKey !== current[7] || previous?.[1]) ? readingPositions.get(current[7]) : undefined
		if (reset) olderAnchor = null
		const oldFirst = previous?.[5]
		const prepend = !reset && oldFirst && props.messages[0]?.id !== oldFirst && props.messages.some((item) => item.id === oldFirst)
		if (!reset && !prepend && current[4] === previous?.[4] && current[3] === previous?.[3]) {
			scheduleContentScroll()
			return
		}
		const visible = Array.from(area.querySelectorAll<HTMLElement>('[data-message-id]')).find((item) => item.getBoundingClientRect().bottom > area.getBoundingClientRect().top)
		if (props.olderLoading && !previous?.[4] && visible) olderAnchor = { node: visible, top: visible.getBoundingClientRect().top }
		const anchor = prepend ? (olderAnchor?.node ?? visible) : undefined
		const anchorTop = prepend && olderAnchor ? olderAnchor.top : anchor?.getBoundingClientRect().top
		if (reset) {
			if (taskAlignment.value) closeTask(taskAlignment.value.id)
			followTail = restored?.follow ?? !props.hasNewer
			returningToTail = false
		}
		adjusting = true
		await nextTick()
		if (ticket !== revision) return
		if (anchor && anchorTop !== undefined && !returningToTail) area.scrollTop += anchor.getBoundingClientRect().top - anchorTop
		else if (followTail) area.scrollTop = area.scrollHeight
		else if (restored) area.scrollTop = restored.top
		if (prepend || props.olderError) olderAnchor = null
		requestAnimationFrame(() => {
			if (ticket === revision) {
				adjusting = false
				measureDistance()
			}
		})
	}
)
</script>

<template>
	<div class="message-viewport">
		<div v-if="selecting" class="message-selection" role="toolbar" aria-label="消息组选择">
			<span>已选择 {{ turnIds.length }} 组</span>
			<el-button size="small" :disabled="actionDisabled" @click="clear">取消</el-button>
			<el-button size="small" type="danger" :disabled="actionDisabled" @click="emit('remove', [...turnIds])">删除所选</el-button>
		</div>
		<div ref="scrollArea" class="message-list" @scroll="handleScroll" @scrollend="finishReturn" @wheel.passive="wheelHistory"
			@touchstart.passive="startScrollTouch" @touchmove.passive="moveScrollTouch">
			<div v-if="!loading && messages.length && !olderLoading && !olderError" class="history-status">
				<el-button v-if="hasMore" text type="primary" @click="emit('older')">加载更早消息</el-button>
				<span v-else>没有更早消息</span>
			</div>
			<div v-if="!messages.length && !notice && !loading" class="empty">
				<img class="raven-logo-light" :src="ravenLogo" alt="渡鸦" />
				<img class="raven-logo-dark" :src="ravenDarkLogo" alt="渡鸦" />
				<p>{{ welcome }}</p>
			</div>
			<div v-if="loading" class="messages loading-state" role="status" aria-label="正在加载聊天">
				<el-skeleton :rows="3" animated />
				<p>正在加载聊天…</p>
			</div>
			<div v-else ref="contentArea" class="messages">
				<MessageNotice v-if="olderLoading" text="正在加载更早消息…" />
				<MessageNotice v-if="olderError" :text="olderError" error><el-button text type="primary" @click="emit('older')">重试加载</el-button></MessageNotice>
				<MessageItem v-for="message in messages" :key="message.id" :class="{ 'search-match': message.id === highlighted }" :message="message" :mobile="mobile" :selecting="selecting" :selected="turnIds.includes(message.turn_user_id || message.id)" @select="toggle" :show-continue="message.id === continueMessageId" :reply-label="replyLabel(message.reply_to_id)" :continue-disabled="activeRun || actionDisabled || (memberCount ?? 1) < 2" @locate="emit('locate', $event)" @continue="emit('continue')" :action-disabled="actionDisabled" @edit="emit('edit', $event)" @retry="emit('retry', $event)" @task-open="openTask" @task-close="closeTask" :assistant-name="assistantName" :user-name="userName" />
				<div v-if="hasNewer" class="history-status">
					<span v-if="newerLoading" role="status">正在加载较新消息…</span>
					<template v-else>
						<span v-if="newerError" role="alert">{{ newerError }}</span>
						<el-button text type="primary" @click="emit('newer')">{{ newerError ? '重试加载' : '加载较新消息' }}</el-button>
					</template>
				</div>
				<span ref="readEnd" class="read-end" aria-hidden="true" />
				<MessageNotice v-if="notice" :text="notice" error><el-button v-if="!messages.length" text type="primary" @click="emit('refresh')">重试加载</el-button></MessageNotice>
				<MessageNotice v-if="recoveryNotice" :text="recoveryNotice"><el-button text type="primary" @click="emit('refresh')">刷新聊天</el-button></MessageNotice>
			</div>
			<div ref="taskTail" :style="{ height: `${taskAlignment?.reserve ?? 0}px` }" aria-hidden="true" />
		</div>
		<div v-if="messages.length && !loading" class="conversation-watermark" aria-hidden="true">
			<img class="raven-logo-light" :src="ravenLogo" alt="" />
			<img class="raven-logo-dark" :src="ravenDarkLogo" alt="" />
			<span>巡阅万千世界，维系诸界秩序</span>
		</div>
		<ReturnToBottom :visible="(hasNewer || (mobile ? mobileReturnVisible : distanceFromBottom > 240)) && !loading" :running="running" @return="returnToBottom" />
	</div>
</template>

<style scoped lang="scss">
.message-viewport {
	position: relative;
	flex: 1;
	min-height: 0;
	@media (max-width: 767px) {
		display: flex;
		flex-direction: column;
		.message-list { flex: 1; min-height: 0; }
	}
}
.search-match { outline: 2px solid var(--el-color-primary-light-5); border-radius: 8px; }
.conversation-watermark {
	position: absolute;
	inset: 0;
	display: flex;
	flex-direction: column;
	align-items: center;
	justify-content: center;
	gap: clamp(4px, 1.2cqw, 14px);
	opacity: 0.088;
	pointer-events: none;
	color: var(--text-primary);
	font-size: clamp(16px, 2.2cqw, 24px);
	img {
		width: clamp(60px, 18cqw, 220px);
		height: auto;
		aspect-ratio: 1;
		object-fit: contain;
	}
}
@media (max-width: 767px) {
	.conversation-watermark {
		img {
			width: 70%;
			max-height: calc(100% - 40px);
			flex-shrink: 0;
		}
	}
}
@container (min-width: 768px) {
	.conversation-watermark {
		font-size: clamp(22px, 2.8cqw, 32px);
		gap: clamp(12px, 1.6cqw, 22px);
		img {
			width: clamp(220px, 28cqw, 360px);
		}
	}
}
.message-selection {
	position: absolute;
	top: 4px;
	left: 50%;
	transform: translateX(-50%);
	z-index: 4;
	display: flex;
	align-items: center;
	gap: 8px;
	max-width: calc(100% - 16px);
	padding: 8px 12px;
	border: 1px solid var(--line);
	border-radius: 12px;
	box-shadow: 0 4px 18px rgb(0 0 0 / 8%);
	background: var(--surface);
	white-space: nowrap;
	font-size: 12px;
	.el-button {
		margin: 0;
	}
	@media (max-width: 767px) {
		position: relative;
		top: auto;
		left: auto;
		transform: none;
		justify-content: space-between;
		max-width: none;
		margin: 8px 14px 0;
		padding: 3px 8px 3px 12px;
		border-radius: 14px;
		background: var(--surface-muted);
		box-shadow: none;
		span:first-child { margin-right: auto; font-weight: 600; }
		.el-button { min-height: 40px; height: auto; border-radius: 9px; }
	}
}
.loading-state {
	padding-top: 24px;
	color: var(--text-muted);
	font-size: 13px;
}
.message-list {
	height: 100%;
	box-sizing: border-box;
	flex: 1;
	min-height: 0;
	overflow: auto;
	overflow-anchor: none;
	scrollbar-gutter: stable both-edges;
	padding: 30px 0;
	.history-status {
		min-height: 32px;
		text-align: center;
		color: var(--text-muted);
		font-size: 12px;
	}
	.messages {
		width: min(850px, calc(100cqw - 60px));
		margin: 0 auto;
	}
	.read-end {
		display: block;
		height: 1px;
	}
	.empty {
		margin: 12vh auto 0;
		text-align: center;
		img {
			width: 110px;
			height: 110px;
			margin-bottom: 20px;
		}
		p {
			color: var(--text-muted);
			font-size: 14px;
			line-height: 2;
			white-space: pre-wrap;
			max-width: 680px;
			margin: 0 auto;
		}
	}
}
</style>
