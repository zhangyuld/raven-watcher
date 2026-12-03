package com.ravenwatcher.mobile

import android.content.ContentResolver
import android.net.Uri
import android.provider.OpenableColumns
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

internal data class NativePickedFile(val uri: Uri, val name: String, val mime: String, val size: Long)

internal data class NativeDraftFile(
    val key: String, val name: String, val uri: Uri? = null, val file: MobileFile? = null, val error: String = "",
)

internal data class NativeDraftExtras(
    val files: List<NativeDraftFile> = emptyList(), val capabilities: List<MobileCapability> = emptyList(),
) {
    val readyFiles get() = files.mapNotNull(NativeDraftFile::file)
}

/** Read only the name, type, and size offered by the user's selected provider. */
internal fun describeNativeFile(resolver: ContentResolver, uri: Uri): NativePickedFile {
    var name = "附件"
    var size = -1L
    resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cursor ->
        if (cursor.moveToFirst()) {
            val nameColumn = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            val sizeColumn = cursor.getColumnIndex(OpenableColumns.SIZE)
            if (nameColumn >= 0) name = cursor.getString(nameColumn) ?: name
            if (sizeColumn >= 0 && !cursor.isNull(sizeColumn)) size = cursor.getLong(sizeColumn)
        }
    }
    return NativePickedFile(uri, name, resolver.getType(uri) ?: "application/octet-stream", size)
}

/** Use extension fallback for older host file records without a MIME type. */
internal fun isNativeImage(name: String, mime: String): Boolean =
    mime.startsWith("image/") || name.substringAfterLast('.', "").lowercase(Locale.ROOT) in
        setOf("png", "jpg", "jpeg", "webp", "gif")

/** Decode the same attachment shape in upload responses, drafts, and history. */
internal fun nativeFile(value: JSONObject, attachment: Boolean = true): MobileFile = MobileFile(
    value.optString("id"), value.optString("name"), value.optString("mime"), attachment, value.optString("output_key"),
)

/** Encode metadata rather than file bytes for persisted drafts and pending sends. */
internal fun MobileFile.draftJson(): JSONObject = JSONObject().put("id", id).put("name", name).put("mime", mime)

/** Decode the same references provided by both the local draft and the host. */
internal fun nativeCapabilities(value: JSONArray?): List<MobileCapability> =
    (0 until (value?.length() ?: 0)).mapNotNull { index ->
        val item = value?.optJSONObject(index) ?: return@mapNotNull null
        val kind = item.optString("kind")
        val id = item.optString("id")
        if (kind in setOf("skill", "tool") && id.isNotBlank()) MobileCapability(kind, id, item.optString("name")) else null
    }

/** Restore the authenticated file records already uploaded to the host. */
internal fun nativeDraftFiles(value: JSONArray?): List<MobileFile> =
    (0 until (value?.length() ?: 0)).mapNotNull { value?.optJSONObject(it)?.let { item -> nativeFile(item) } }
        .filter { it.id.isNotBlank() }
