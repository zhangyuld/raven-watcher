package com.ravenwatcher.mobile

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp

internal enum class RavenGlyph { Plus, Bottom, Up, Edit, Delete, Collection, Settings, Account, Persona, Model, Web, Archive, Question, Reply,
    Photo, Document, Table, Slides, Chevron }

/** Draw a smaller switch inside a full-size accessible touch target. */
@Composable
internal fun NativeCompactSwitch(label: String, checked: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Box(Modifier.size(width = 52.dp, height = 48.dp)
        .toggleable(value = checked, enabled = enabled, role = Role.Switch, onValueChange = change)
        .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Switch(checked, onCheckedChange = null, modifier = Modifier.scale(.7f), enabled = enabled)
    }
}

/** Use the same light and dark brand assets as the desktop app. */
@Composable
internal fun NativeRavenLogo(modifier: Modifier = Modifier, alpha: Float = 1f) {
    val dark = MaterialTheme.colorScheme.surface.luminance() < .45f
    Image(painterResource(if (dark) R.drawable.raven_dark else R.drawable.raven), null, modifier, alpha = alpha)
}

/** Draw compact outline icons for conversation actions and settings navigation. */
@Composable
internal fun RavenIcon(glyph: RavenGlyph, modifier: Modifier = Modifier,
                       color: Color = MaterialTheme.colorScheme.onSurfaceVariant) {
    Canvas(modifier.size(18.dp)) {
        val w = size.minDimension
        val width = 1.55.dp.toPx()
        val stroke = Stroke(width, cap = StrokeCap.Round)
        fun p(x: Float, y: Float) = Offset(x * w, y * w)
        fun line(x: Float, y: Float, endX: Float, endY: Float) =
            drawLine(color, p(x, y), p(endX, endY), width, StrokeCap.Round)
        fun rect(x: Float, y: Float, endX: Float, endY: Float) = drawRoundRect(color, p(x, y),
            Size((endX - x) * w, (endY - y) * w), CornerRadius(w * .06f), style = stroke)
        fun circle(x: Float, y: Float, radius: Float) = drawCircle(color, radius * w, p(x, y), style = stroke)
        when (glyph) {
            RavenGlyph.Plus -> { line(.22f, .5f, .78f, .5f); line(.5f, .22f, .5f, .78f) }
            RavenGlyph.Bottom -> {
                line(.5f, .16f, .5f, .64f); line(.26f, .43f, .5f, .67f); line(.74f, .43f, .5f, .67f)
                line(.23f, .83f, .77f, .83f)
            }
            RavenGlyph.Up -> {
                line(.5f, .8f, .5f, .22f); line(.26f, .47f, .5f, .22f); line(.74f, .47f, .5f, .22f)
            }
            RavenGlyph.Edit -> {
                line(.21f, .78f, .25f, .58f); line(.25f, .58f, .69f, .14f); line(.69f, .14f, .84f, .29f)
                line(.84f, .29f, .4f, .73f); line(.4f, .73f, .21f, .78f); line(.57f, .26f, .72f, .41f)
            }
            RavenGlyph.Delete -> {
                line(.16f, .26f, .84f, .26f); line(.37f, .17f, .63f, .17f); rect(.27f, .26f, .73f, .83f)
                line(.43f, .43f, .43f, .66f); line(.57f, .43f, .57f, .66f)
            }
            RavenGlyph.Collection -> {
                rect(.2f, .15f, .81f, .84f); line(.34f, .17f, .34f, .82f)
                line(.48f, .40f, .68f, .40f); line(.48f, .57f, .65f, .57f)
            }
            RavenGlyph.Settings -> {
                circle(.5f, .5f, .32f); circle(.5f, .5f, .11f)
                repeat(8) { i ->
                    val angle = Math.PI * i / 4
                    val x = kotlin.math.cos(angle).toFloat()
                    val y = kotlin.math.sin(angle).toFloat()
                    line(.5f + x * .33f, .5f + y * .33f, .5f + x * .45f, .5f + y * .45f)
                }
            }
            RavenGlyph.Account -> {
                circle(.5f, .32f, .15f)
                drawArc(color, 180f, 180f, false, p(.19f, .56f), Size(w * .62f, w * .42f), style = stroke)
            }
            RavenGlyph.Persona -> {
                rect(.09f, .24f, .9f, .76f); circle(.31f, .44f, .07f)
                line(.22f, .61f, .42f, .61f); line(.55f, .42f, .76f, .42f); line(.55f, .57f, .71f, .57f)
            }
            RavenGlyph.Model -> {
                rect(.23f, .23f, .77f, .77f); rect(.38f, .38f, .62f, .62f)
                listOf(.34f, .5f, .66f).forEach { point ->
                    line(point, .1f, point, .23f); line(point, .77f, point, .9f)
                    line(.1f, point, .23f, point); line(.77f, point, .9f, point)
                }
            }
            RavenGlyph.Web -> {
                circle(.5f, .5f, .37f)
                line(.66f, .34f, .57f, .57f); line(.57f, .57f, .34f, .66f)
                line(.34f, .66f, .43f, .43f); line(.43f, .43f, .66f, .34f)
            }
            RavenGlyph.Archive -> {
                rect(.13f, .2f, .87f, .37f); rect(.22f, .38f, .78f, .81f)
                line(.41f, .53f, .59f, .53f)
            }
            RavenGlyph.Question -> {
                val bubble = Path().apply {
                    moveTo(w * .18f, w * .7f)
                    lineTo(w * .18f, w * .24f)
                    quadraticTo(w * .18f, w * .15f, w * .28f, w * .15f)
                    lineTo(w * .72f, w * .15f)
                    quadraticTo(w * .82f, w * .15f, w * .82f, w * .24f)
                    lineTo(w * .82f, w * .61f)
                    quadraticTo(w * .82f, w * .7f, w * .72f, w * .7f)
                    lineTo(w * .4f, w * .7f)
                    lineTo(w * .18f, w * .87f)
                    close()
                }
                drawPath(bubble, color, style = stroke)
                drawArc(color, 180f, 200f, false, p(.4f, .27f), Size(w * .2f, w * .2f), style = stroke)
                line(.59f, .4f, .5f, .48f)
                drawCircle(color, width * .48f, p(.5f, .58f))
            }
            RavenGlyph.Reply -> {
                line(.43f, .25f, .18f, .48f); line(.18f, .48f, .43f, .7f)
                val reply = Path().apply {
                    moveTo(w * .18f, w * .48f)
                    lineTo(w * .6f, w * .48f)
                    quadraticTo(w * .82f, w * .48f, w * .82f, w * .76f)
                }
                drawPath(reply, color, style = stroke)
            }
            RavenGlyph.Photo -> {
                rect(.12f, .16f, .88f, .84f); circle(.35f, .37f, .07f)
                line(.18f, .7f, .43f, .51f); line(.43f, .51f, .56f, .62f)
                line(.56f, .62f, .7f, .45f); line(.7f, .45f, .85f, .63f)
            }
            RavenGlyph.Document -> {
                rect(.22f, .08f, .78f, .92f)
                listOf(.37f, .52f, .67f).forEach { y -> line(.36f, y, .64f, y) }
            }
            RavenGlyph.Table -> {
                rect(.12f, .18f, .88f, .82f)
                listOf(.39f, .62f).forEach { y -> line(.12f, y, .88f, y) }
                line(.48f, .18f, .48f, .82f)
            }
            RavenGlyph.Slides -> {
                rect(.1f, .14f, .9f, .68f)
                line(.5f, .68f, .5f, .9f); line(.36f, .9f, .64f, .9f)
                line(.28f, .35f, .72f, .35f); line(.28f, .49f, .61f, .49f)
            }
            RavenGlyph.Chevron -> { line(.36f, .2f, .65f, .5f); line(.65f, .5f, .36f, .8f) }
        }
    }
}

