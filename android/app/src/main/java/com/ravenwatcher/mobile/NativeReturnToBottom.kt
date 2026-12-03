package com.ravenwatcher.mobile

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.core.*
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/** Show a light return control without covering the reading area with an opaque layer. */
@Composable
internal fun NativeReturnToBottom(visible: Boolean, running: Boolean, enabled: Boolean,
                                  modifier: Modifier = Modifier, click: () -> Unit) {
    AnimatedVisibility(visible, modifier, enter = fadeIn(tween(160)) + slideInVertically(tween(160)) { it / 4 },
        exit = fadeOut(tween(140)) + slideOutVertically(tween(140)) { it / 4 }) {
        val colors = MaterialTheme.colorScheme
        Surface(shape = CircleShape, color = colors.surface.copy(alpha = .78f),
            border = BorderStroke(1.dp, colors.outlineVariant.copy(alpha = .65f)), shadowElevation = 1.dp) {
            IconButton(click, Modifier.size(42.dp).semantics {
                contentDescription = if (running) "下方正在输出，回到消息底部" else "回到消息底部"
            }, enabled = enabled) {
                if (running) NativeAnimatedDots() else RavenIcon(RavenGlyph.Bottom)
            }
        }
    }
}

/** Use a staggered three-dot wave for active work. */
@Composable
internal fun NativeAnimatedDots(dotSize: Dp = 4.dp) {
    val wave = rememberInfiniteTransition(label = "输出提示")
    val color = MaterialTheme.colorScheme.onSurfaceVariant
    Row(horizontalArrangement = Arrangement.spacedBy(3.dp), verticalAlignment = Alignment.CenterVertically) {
        repeat(3) { index ->
            val rise by wave.animateFloat(0f, 0f, infiniteRepeatable(
                animation = keyframes {
                    durationMillis = 1000
                    0f at 0
                    1f at 300 using FastOutSlowInEasing
                    0f at 600
                    0f at 1000
                },
                initialStartOffset = StartOffset(index * 140),
            ), label = "输出点")
            Box(Modifier.size(dotSize).graphicsLayer {
                translationY = -4.dp.toPx() * rise
                alpha = .5f + rise * .5f
            }.background(color, CircleShape))
        }
    }
}
