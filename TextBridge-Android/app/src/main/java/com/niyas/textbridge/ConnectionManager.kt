package com.niyas.textbridge

import android.app.Application
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import java.util.UUID

const val MAX_TEXT_BYTES = 100 * 1024
private const val AUTH_TIMEOUT_MS = 12_000L
private const val SEND_TIMEOUT_MS = 15_000L

enum class ConnectionState { DISCONNECTED, CONNECTING, CONNECTED }

/** Screen state and connection logic. Survives rotation. State changes on the main thread only. */
class ConnectionManager(app: Application) : AndroidViewModel(app), TextBridgeClient.Listener {

    private val prefs = app.getSharedPreferences("connection", Context.MODE_PRIVATE)
    private val main = Handler(Looper.getMainLooper())
    private var client: TextBridgeClient? = null

    var ip by mutableStateOf(prefs.getString("ip", "") ?: "")
    var port by mutableStateOf(prefs.getString("port", "8765") ?: "8765")
    var pin by mutableStateOf("")
    var message by mutableStateOf("")

    var state by mutableStateOf(ConnectionState.DISCONNECTED)
        private set
    var status by mutableStateOf("Not connected")
        private set
    var sending by mutableStateOf(false)
        private set
    var sendStatus by mutableStateOf("")
        private set
    var sendFailed by mutableStateOf(false)
        private set

    // Kept after a failure so that retrying the same text reuses the id
    // and the PC never pastes it twice.
    private var messageId: String? = null
    private var messageText: String? = null

    private val authTimeout = Runnable { drop("The PC did not respond") }
    private val sendTimeout = Runnable { drop("No confirmation from the PC. Reconnect and retry.") }

    fun connect() {
        val host = ip.trim()
        val portNumber = port.toIntOrNull()
        when {
            !isLocalAddress(host) -> status = "Enter the PC's local IP, e.g. 192.168.1.105"
            portNumber == null || portNumber !in 1..65535 -> status = "Enter a valid port"
            pin.length != 6 -> status = "The PIN has six digits"
            else -> {
                prefs.edit().putString("ip", host).putString("port", port).apply()
                client?.cancel()
                state = ConnectionState.CONNECTING
                status = "Connecting..."
                main.postDelayed(authTimeout, AUTH_TIMEOUT_MS)
                client = TextBridgeClient(this).also {
                    it.connect(host, portNumber, pin, "${Build.MANUFACTURER} ${Build.MODEL}")
                }
            }
        }
    }

    fun disconnect() {
        client?.close()
        finishSession("Not connected")
    }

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
        if (!current.sendText(id, text)) drop("Could not send the message")
    }

    fun clear() {
        message = ""
        sendStatus = ""
    }

    override fun onAuthenticated(client: TextBridgeClient) = onCurrent(client) {
        main.removeCallbacks(authTimeout)
        state = ConnectionState.CONNECTED
        status = "Connected"
    }

    override fun onSendResult(
        client: TextBridgeClient,
        messageId: String,
        success: Boolean,
        message: String,
    ) = onCurrent(client) {
        if (sending && messageId == this.messageId) {
            main.removeCallbacks(sendTimeout)
            sending = false
            if (success) {
                this.message = ""
                this.messageId = null
                messageText = null
            }
            showResult(success, message)
        }
    }

    override fun onClosed(client: TextBridgeClient, reason: String) = onCurrent(client) {
        finishSession(reason)
    }

    /** Runs on the main thread, ignoring events from replaced sessions. */
    private fun onCurrent(source: TextBridgeClient, block: () -> Unit) {
        main.post { if (source === client) block() }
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
        if (sending) {
            sending = false
            showResult(false, "Not confirmed. Your message was kept.")
        }
    }

    private fun showResult(success: Boolean, text: String) {
        sendFailed = !success
        sendStatus = text
    }

    override fun onCleared() {
        main.removeCallbacksAndMessages(null)
        client?.close()
    }

    private fun isLocalAddress(host: String): Boolean {
        val parts = host.split(".").map { it.toIntOrNull() ?: -1 }
        if (parts.size != 4 || parts.any { it !in 0..255 }) return false
        val (a, b) = parts
        return a == 10 || (a == 172 && b in 16..31) || (a == 192 && b == 168) ||
            (a == 169 && b == 254)
    }
}
