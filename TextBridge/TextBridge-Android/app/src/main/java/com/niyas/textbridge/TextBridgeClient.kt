package com.niyas.textbridge

import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONException
import org.json.JSONObject

/** One WebSocket session speaking the TextBridge JSON protocol. */
class TextBridgeClient(private val listener: Listener) {

    /** Called on OkHttp's threads. */
    interface Listener {
        fun onAuthenticated(client: TextBridgeClient)
        fun onSendResult(client: TextBridgeClient, messageId: String, success: Boolean, message: String)
        fun onClosed(client: TextBridgeClient, reason: String)
    }

    private var socket: WebSocket? = null

    fun connect(host: String, port: Int, pin: String, deviceName: String) {
        val request = Request.Builder().url("ws://$host:$port").build()
        socket = http.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                val auth = JSONObject()
                    .put("type", "auth")
                    .put("pin", pin)
                    .put("device_name", deviceName)
                webSocket.send(auth.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) = handle(text)

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                listener.onClosed(this@TextBridgeClient, "Disconnected by the PC")
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                listener.onClosed(
                    this@TextBridgeClient,
                    "Connection failed. Check the IP, port, Wi-Fi and Windows Firewall.",
                )
            }
        })
    }

    private fun handle(raw: String) {
        val data = try {
            JSONObject(raw)
        } catch (e: JSONException) {
            return
        }
        when (data.optString("type")) {
            "auth_ok" -> listener.onAuthenticated(this)
            "auth_failed" -> listener.onClosed(
                this,
                when (data.optString("reason")) {
                    "busy" -> "Another phone is already connected"
                    "locked" -> "Too many wrong PINs. Wait one minute."
                    else -> "Wrong PIN"
                },
            )
            "send_result" -> listener.onSendResult(
                this,
                data.optString("message_id"),
                data.optBoolean("success", false),
                data.optString("message"),
            )
        }
    }

    /** Returns false if the message could not be queued. */
    fun sendText(messageId: String, text: String): Boolean {
        val message = JSONObject()
            .put("type", "send_text")
            .put("message_id", messageId)
            .put("text", text)
        return socket?.send(message.toString()) ?: false
    }

    fun close() {
        socket?.close(1000, null)
        socket = null
    }

    fun cancel() {
        socket?.cancel()
        socket = null
    }

    private companion object {
        val http: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(8, TimeUnit.SECONDS)
            .pingInterval(10, TimeUnit.SECONDS)
            .build()
    }
}
