package com.niyas.textbridge

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.provider.OpenableColumns
import java.io.File
import java.io.IOException
import java.io.OutputStream

/** A file being received into Download/TextBridge. Call [finish] or [discard] once. */
class Download private constructor(
    val output: OutputStream,
    private val onFinish: () -> Unit,
    private val onDiscard: () -> Unit,
) {
    fun finish() {
        output.close()
        onFinish()
    }

    fun discard() {
        runCatching { output.close() }
        runCatching { onDiscard() }
    }

    companion object {
        fun create(context: Context, name: String): Download {
            val safe = name.substringAfterLast('/').substringAfterLast('\\')
                .replace(Regex("[\\u0000-\\u001f<>:\"|?*]"), "_")
                .trim().trimStart('.').takeLast(120).ifEmpty { "file" }
            return if (Build.VERSION.SDK_INT >= 29) mediaStore(context, safe) else legacy(safe)
        }

        private fun mediaStore(context: Context, name: String): Download {
            val resolver = context.contentResolver
            val values = ContentValues().apply {
                put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                put(MediaStore.MediaColumns.RELATIVE_PATH, "Download/TextBridge")
                put(MediaStore.MediaColumns.IS_PENDING, 1)
            }
            val uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
                ?: throw IOException("Cannot create the file")
            val output = resolver.openOutputStream(uri) ?: throw IOException("Cannot open the file")
            return Download(
                output,
                onFinish = {
                    val done = ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }
                    resolver.update(uri, done, null, null)
                },
                onDiscard = { resolver.delete(uri, null, null) },
            )
        }

        @Suppress("DEPRECATION")
        private fun legacy(name: String): Download {
            val folder = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS),
                "TextBridge",
            )
            folder.mkdirs()
            var file = File(folder, name)
            var number = 1
            while (file.exists()) file = File(folder, "${++number}-$name")
            val target = file
            return Download(target.outputStream(), onFinish = {}, onDiscard = { target.delete() })
        }
    }
}

/** Name and size of a file picked or shared by the user. Reads the file if needed. */
fun describe(context: Context, uri: Uri): Pair<String, Long> {
    var name = uri.lastPathSegment?.substringAfterLast('/') ?: "file"
    var size = -1L
    context.contentResolver.query(uri, null, null, null, null)?.use { cursor ->
        if (cursor.moveToFirst()) {
            val nameColumn = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            val sizeColumn = cursor.getColumnIndex(OpenableColumns.SIZE)
            if (nameColumn >= 0) name = cursor.getString(nameColumn) ?: name
            if (sizeColumn >= 0 && !cursor.isNull(sizeColumn)) size = cursor.getLong(sizeColumn)
        }
    }
    if (size < 0) {
        size = context.contentResolver.openInputStream(uri)?.use { input ->
            val buffer = ByteArray(65536)
            var total = 0L
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                total += read
            }
            total
        } ?: throw IOException("Cannot read the file")
    }
    return name to size
}
