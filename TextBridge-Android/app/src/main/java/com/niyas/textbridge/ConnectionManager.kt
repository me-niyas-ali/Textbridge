package com.niyas.textbridge

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.IOException
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import okio.ByteString
import org.json.JSONObject

const val MAX_TEXT_BYTES = 100 * 1024
private const val MAX_FILE_BYTES = 4L * 1024 * 1024 * 1024
private const val CHUNK_BYTES = 64 * 1024
private const val ID_BYTES = 36
private const val AUTH_TIMEOUT_MS = 12_000L
private const val SEND_TIMEOUT_MS = 15_000L

enum class ConnectionState { DISCONNECTED, CONNECTING, CONNECTED }

/** One row in the file list. */
class Transfer(val id: String, val name: String, val incoming: Boolean) {
    var percent by mutableStateOf(0)
    var status by mutableStateOf(if (incoming) "Receiving" else "Waiting")
    var active by mutableStateOf(true)
}

/** A first manual connection waiting for the user to compare the security code. */
class Trust(val host: String, val port: Int, val fingerprint: String) {
    val code = fingerprint.take(16).uppercase().chunked(4).joinToString(" ")
}

/**
 * App-wide state and connection logic, so a connection outlives the screen.
 * UI state changes on the main thread only.
 */
@SuppressLint("StaticFieldLeak") // holds the application context only
object ConnectionManager : TextBridgeClient.Listener {

    private lateinit var app: Context
    private val prefs by lazy { app.getSharedPreferences("connection", Context.MODE_PRIVATE) }
    private val main = Handler(Looper.getMainLooper())
    private val uploads = Executors.newSingleThreadExecutor()

    @Volatile
    private var client: TextBridgeClient? = null

    var ip by mutableStateOf("")
    var port by mutableStateOf("8765")
    var pin by mutableStateOf("")
    var message by mutableStateOf("")
    var darkTheme by mutableStateOf<Boolean?>(null)
        private set

    var state by mutableStateOf(ConnectionState.DISCONNECTED)
        private set
    var status by mutableStateOf("Not connected")
        private set
    var pcName by mutableStateOf("")
        private set
    var trust by mutableStateOf<Trust?>(null)
        private set
    var sending by mutableStateOf(false)
        private set
    var sendStatus by mutableStateOf("")
        private set
    var sendFailed by mutableStateOf(false)
        private set
    val transfers = mutableStateListOf<Transfer>()

    // Kept after a failure so that retrying the same text never pastes it twice.
    private var messageId: String? = null
    private var messageText: String? = null

    // Files shared into the app before a connection exists.
    private val waiting = mutableListOf<Uri>()
    var waitingCount by mutableStateOf(0)
        private set

    // Outgoing files: replies from the PC, by transfer id.
    private val replies = ConcurrentHashMap<String, LinkedBlockingQueue<JSONObject>>()

    // The one incoming file. Guarded by "this".
    private var incomingId: String? = null
    private var download: Download? = null
    private var incomingRow: Transfer? = null
    private var incomingSize = 0L
    private var incomingDone = 0L
    private var incomingPercent = 0

    private val authTimeout = Runnable { drop("The PC did not respond") }
    private val sendTimeout = Runnable { drop("No confirmation from the PC. Reconnect and retry.") }

    private val wakeLock by lazy {
        app.getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "TextBridge:transfer")
            .apply { setReferenceCounted(false) }
    }

    fun init(context: Context) {
        if (::app.isInitialized) return
        app = context.applicationContext
        ip = prefs.getString("ip", "") ?: ""
        port = prefs.getString("port", "8765") ?: "8765"
        darkTheme = if (prefs.contains("dark")) prefs.getBoolean("dark", false) else null
    }

    fun setDark(dark: Boolean) {
        darkTheme = dark
        prefs.edit().putBoolean("dark", dark).apply()
    }

    private val deviceId: String
        get() = prefs.getString("device_id", null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString("device_id", it).apply()
        }

    // ----- connecting -----------------------------------------------------

    /** Handles the text of a scanned QR code. */
    fun pair(link: String) {
        val uri = Uri.parse(link)
        val host = uri.getQueryParameter("h")
        val portText = uri.getQueryParameter("p")
        val code = uri.getQueryParameter("pin")
        val fingerprint = uri.getQueryParameter("fp")
        if (uri.scheme != "textbridge" || host == null || portText == null || code == null ||
            fingerprint == null || fingerprint.length != 64
        ) {
            status = "That is not a TextBridge QR code"
            return
        }
        disconnect()
        ip = host
        port = portText
        pin = code
        if (valid()) open(host, portText.toInt(), fingerprint)
    }

    /** Manual connection. A PC seen for the first time must be confirmed. */
    fun connect() {
        if (!valid()) return
        val host = ip.trim()
        val number = port.toInt()
        state = ConnectionState.CONNECTING
        status = "Connecting..."
        Thread {
            val seen = runCatching { TextBridgeClient.readFingerprint(host, number) }.getOrNull()
            main.post {
                if (state != ConnectionState.CONNECTING || client != null) return@post
                when {
                    seen.isNullOrEmpty() ->
                        finishSession("Cannot reach the PC. Check the IP, Wi-Fi and Firewall.")
                    seen == prefs.getString("fp_$host:$number", null) -> open(host, number, seen)
                    else -> {
                        state = ConnectionState.DISCONNECTED
                        status = "Check the security code"
                        trust = Trust(host, number, seen)
                    }
                }
            }
        }.start()
    }

    fun answerTrust(accepted: Boolean) {
        val pending = trust ?: return
        trust = null
        if (accepted) open(pending.host, pending.port, pending.fingerprint)
        else status = "Not connected"
    }

    private fun valid(): Boolean {
        val number = port.toIntOrNull()
        when {
            !isLocalAddress(ip.trim()) -> status = "Enter the PC's local IP, e.g. 192.168.1.105"
            number == null || number !in 1..65535 -> status = "Enter a valid port"
            pin.length != 6 -> status = "The PIN has six digits"
            else -> return true
        }
        return false
    }

    private fun open(host: String, number: Int, fingerprint: String) {
        client?.cancel()
        state = ConnectionState.CONNECTING
        status = "Connecting..."
        main.removeCallbacks(authTimeout)
        main.postDelayed(authTimeout, AUTH_TIMEOUT_MS)
        prefs.edit().putString("ip", host).putString("port", number.toString())
            .putString("pending_fp", fingerprint).apply()
        val next = TextBridgeClient(fingerprint, this)
        client = next
        next.connect(host, number)
    }

    fun disconnect() {
        client?.close()
        finishSession("Not connected")
    }

    // ----- text -------------------------------------------------------------

    fun send() {
        val current = client ?: return
        val text = message
        if (state != ConnectionState.CONNECTED || sending || text.isEmpty()) return
        if (text.toByteArray(Charsets.UTF_8).size > MAX_TEXT_BYTES) {
            showResult(false, "Message is larger than 100 KB")
            return
        }
        val id = messageId.takeIf { messageText == text } ?: UUID.randomUUID().toString()
        messageId = id
        messageText = text
        sending = true
        sendFailed = false
        sendStatus = "Sending..."
        main.postDelayed(sendTimeout, SEND_TIMEOUT_MS)
        val json = JSONObject().put("type", "send_text").put("message_id", id).put("text", text)
        if (!current.send(json)) drop("Could not send the message")
    }

    fun clear() {
        message = ""
        sendStatus = ""
    }

    private fun showResult(success: Boolean, text: String) {
        sendFailed = !success
        sendStatus = text
    }

    // ----- files: phone to PC -------------------------------------------------

    fun sendFiles(uris: List<Uri>) {
        val current = client
        if (current == null || state != ConnectionState.CONNECTED) {
            waiting.addAll(uris)
            waitingCount = waiting.size
            return
        }
        uris.forEach { uri ->
            val id = UUID.randomUUID().toString()
            val queue = LinkedBlockingQueue<JSONObject>()
            replies[id] = queue
            uploads.execute { upload(current, id, uri, queue) }
        }
    }

    /** Runs on the upload thread. */
    private fun upload(
        target: TextBridgeClient,
        id: String,
        uri: Uri,
        queue: LinkedBlockingQueue<JSONObject>,
    ) {
        var row: Transfer? = null
        fun end(success: Boolean, text: String) {
            val finished = row
            main.post {
                finished?.let { finish(it, success, text) } ?: run { status = text }
            }
        }
        try {
            if (target !== client) throw IOException("Not connected")
            val (name, size) = describe(app, uri)
            val added = Transfer(id, name, incoming = false)
            row = added
            main.post { add(added) }
            if (size > MAX_FILE_BYTES) throw IOException("Larger than 4 GB")

            fun await(expected: String, seconds: Long): JSONObject {
                val reply = queue.poll(seconds, TimeUnit.SECONDS)
                    ?: throw IOException("The PC did not respond")
                if (reply.optString("type") != expected) {
                    throw IOException(reply.optString("message", "Cancelled"))
                }
                return reply
            }

            target.send(control("file_offer", id).put("name", name).put("size", size))
            await("file_accept", 30)
            main.post { added.status = "Sending" }
            val input = app.contentResolver.openInputStream(uri)
                ?: throw IOException("Cannot read the file")
            input.use {
                val buffer = ByteArray(CHUNK_BYTES)
                var done = 0L
                var percent = 0
                while (done < size) {
                    if (queue.isNotEmpty()) await("file_accept", 1) // throws with the reason
                    val read = it.read(buffer, 0, minOf(CHUNK_BYTES.toLong(), size - done).toInt())
                    if (read < 0) throw IOException("The file changed while sending")
                    if (!target.sendChunk(id, buffer, read)) throw IOException("Connection lost")
                    done += read
                    val now = (done * 100 / size).toInt()
                    if (now != percent) {
                        percent = now
                        main.post { added.percent = now }
                    }
                }
            }
            target.send(control("file_end", id))
            val result = await("file_result", 120)
            end(result.optBoolean("success", false), result.optString("message"))
        } catch (e: Exception) {
            // Tell the PC to drop a half-received file; harmless if it already has.
            target.send(control("file_cancel", id))
            end(false, e.message ?: "Could not send the file")
        } finally {
            replies.remove(id)
        }
    }

    fun cancel(transfer: Transfer) {
        if (!transfer.active) return
        val stop = control("file_cancel", transfer.id).put("message", "Cancelled")
        if (transfer.incoming) {
            synchronized(this) {
                if (incomingId == transfer.id) endIncoming(false, "Cancelled")
            }
        } else {
            replies[transfer.id]?.offer(stop)
        }
        client?.send(stop)
    }

    // ----- files: PC to phone (reader thread) ----------------------------------

    @Synchronized
    private fun beginIncoming(from: TextBridgeClient, data: JSONObject) {
        if (from !== client) return
        val id = data.optString("transfer_id")
        val size = data.optLong("size", -1)
        if (id.length != ID_BYTES || size < 0 || size > MAX_FILE_BYTES || incomingId != null) {
            from.send(result(id, false, "The phone cannot accept this file now"))
            return
        }
        val name = data.optString("name", "file")
        try {
            download = Download.create(app, name)
        } catch (e: Exception) {
            from.send(result(id, false, "The phone cannot save the file (check storage access)"))
            return
        }
        incomingId = id
        incomingSize = size
        incomingDone = 0
        incomingPercent = 0
        val row = Transfer(id, name, incoming = true)
        incomingRow = row
        main.post { add(row) }
        from.send(control("file_accept", id))
    }

    @Synchronized
    override fun onChunk(client: TextBridgeClient, frame: ByteString) {
        val id = incomingId ?: return
        if (client !== this.client || frame.size < ID_BYTES ||
            frame.substring(0, ID_BYTES).utf8() != id
        ) return
        val data = frame.substring(ID_BYTES)
        try {
            if (incomingDone + data.size > incomingSize) throw IOException("Too much data")
            data.write(download!!.output)
            incomingDone += data.size
        } catch (e: Exception) {
            endIncoming(false, "Could not save the file")
            client.send(result(id, false, "The phone could not save the file"))
            return
        }
        val now = if (incomingSize == 0L) 100 else (incomingDone * 100 / incomingSize).toInt()
        if (now != incomingPercent) {
            incomingPercent = now
            val row = incomingRow
            main.post { row?.percent = now }
        }
    }

    @Synchronized
    private fun completeIncoming(from: TextBridgeClient, id: String) {
        if (from !== client || id != incomingId) return
        val success = incomingDone == incomingSize && runCatching { download?.finish() }.isSuccess
        val text = if (success) "Saved in Download/TextBridge" else "Could not save the file"
        endIncoming(success, text)
        from.send(result(id, success, text))
    }

    @Synchronized
    private fun endIncoming(success: Boolean, text: String) {
        val row = incomingRow ?: return
        if (!success) download?.discard()
        download = null
        incomingId = null
        incomingRow = null
        main.post { finish(row, success, text) }
    }

    // ----- events from the client ----------------------------------------------

    override fun onOpen(client: TextBridgeClient) {
        main.post {
            if (client !== this.client) return@post
            val auth = JSONObject()
                .put("type", "auth")
                .put("pin", pin)
                .put("device_id", deviceId)
                .put("device_name", "${Build.MANUFACTURER} ${Build.MODEL}")
            client.send(auth)
        }
    }

    override fun onMessage(client: TextBridgeClient, data: JSONObject) {
        val id = data.optString("transfer_id")
        when (data.optString("type")) {
            "file_offer" -> beginIncoming(client, data)
            "file_end" -> completeIncoming(client, id)
            "file_cancel" -> synchronized(this) {
                if (id == incomingId) endIncoming(false, "Cancelled on the PC")
            }
            "file_accept" -> replies[id]?.offer(data)
            "file_result" -> replies[id]?.offer(data)
            else -> main.post { if (client === this.client) handle(data) }
        }
    }

    private fun handle(data: JSONObject) {
        when (data.optString("type")) {
            "auth_ok" -> {
                main.removeCallbacks(authTimeout)
                state = ConnectionState.CONNECTED
                status = "Connected"
                pcName = data.optString("pc_name", "PC")
                // Remember this PC only after the PIN was accepted.
                prefs.edit()
                    .putString("fp_${ip.trim()}:$port", prefs.getString("pending_fp", null))
                    .apply()
                runCatching {
                    app.startForegroundService(Intent(app, ConnectionService::class.java))
                }
                val queued = waiting.toList()
                waiting.clear()
                waitingCount = 0
                sendFiles(queued)
            }
            "auth_failed" -> drop(
                when (data.optString("reason")) {
                    "busy" -> "Five phones are already connected"
                    "locked" -> "Too many wrong PINs. Wait one minute."
                    else -> "Wrong PIN"
                },
            )
            "send_result" -> if (sending && data.optString("message_id") == messageId) {
                main.removeCallbacks(sendTimeout)
                sending = false
                val success = data.optBoolean("success", false)
                if (success) {
                    message = ""
                    messageId = null
                    messageText = null
                }
                showResult(success, data.optString("message"))
            }
        }
    }

    override fun onClosed(client: TextBridgeClient, reason: String) {
        main.post { if (client === this.client) finishSession(reason) }
    }

    private fun drop(reason: String) {
        client?.cancel()
        finishSession(reason)
    }

    private fun finishSession(reason: String) {
        main.removeCallbacks(authTimeout)
        main.removeCallbacks(sendTimeout)
        client = null
        state = ConnectionState.DISCONNECTED
        status = reason
        trust = null
        val lost = JSONObject().put("type", "lost").put("message", "Connection lost")
        replies.values.forEach { it.offer(lost) }
        endIncoming(false, "Connection lost")
        app.stopService(Intent(app, ConnectionService::class.java))
        if (sending) {
            sending = false
            showResult(false, "Not confirmed. Your message was kept.")
        }
    }

    // ----- helpers ------------------------------------------------------------

    private fun add(transfer: Transfer) {
        transfers.add(0, transfer)
        while (transfers.size > 20 && !transfers.last().active) transfers.removeAt(transfers.lastIndex)
        wakeLock.acquire(60 * 60 * 1000L)
    }

    private fun finish(transfer: Transfer, success: Boolean, text: String) {
        transfer.active = false
        transfer.status = if (success) text else "Failed: $text"
        if (success) transfer.percent = 100
        if (transfers.none { it.active } && wakeLock.isHeld) wakeLock.release()
    }

    private fun control(type: String, id: String) =
        JSONObject().put("type", type).put("transfer_id", id)

    private fun result(id: String, success: Boolean, text: String) =
        control("file_result", id).put("success", success).put("message", text)

    private fun isLocalAddress(host: String): Boolean {
        val parts = host.split(".").map { it.toIntOrNull() ?: -1 }
        if (parts.size != 4 || parts.any { it !in 0..255 }) return false
        val (a, b) = parts
        return a == 10 || (a == 172 && b in 16..31) || (a == 192 && b == 168) ||
            (a == 169 && b == 254)
    }
}
