package com.ravenwatcher.mobile

internal data class MobileTaskActivity(
    val text: String, val reasoningOffset: Int?, val executionId: String, val failed: Boolean,
)

internal sealed interface NativeTaskEntry {
    data class Reasoning(val text: String) : NativeTaskEntry
    data class Tool(val start: MobileTaskActivity, val latest: MobileTaskActivity) : NativeTaskEntry
}

/** Interleave reasoning with server-ordered activity and update repeated execution IDs in place. */
internal fun nativeTaskTimeline(reasoning: String, activities: List<MobileTaskActivity>): List<NativeTaskEntry> {
    if (activities.any { it.reasoningOffset == null }) return buildList {
        if (reasoning.isNotBlank()) add(NativeTaskEntry.Reasoning(reasoning))
        activities.forEach { add(NativeTaskEntry.Tool(it, it)) }
    }
    val entries = mutableListOf<NativeTaskEntry>()
    val executions = mutableMapOf<String, Int>()
    var cursor = 0
    for (activity in activities) {
        val offset = (activity.reasoningOffset ?: cursor).coerceIn(cursor, reasoning.length)
        if (offset > cursor) entries.add(NativeTaskEntry.Reasoning(reasoning.substring(cursor, offset)))
        cursor = offset
        val existing = executions[activity.executionId]
        if (existing == null) {
            if (activity.executionId.isNotBlank()) executions[activity.executionId] = entries.size
            entries.add(NativeTaskEntry.Tool(activity, activity))
        } else {
            val initial = entries[existing] as NativeTaskEntry.Tool
            entries[existing] = initial.copy(latest = activity)
        }
    }
    if (cursor < reasoning.length) entries.add(NativeTaskEntry.Reasoning(reasoning.substring(cursor)))
    return entries
}
