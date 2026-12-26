package com.niyas.textbridge

import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import org.json.JSONException
import org.json.JSONObject

private const val MAX_QUEUED_BYTES = 1024 * 1024L

/**
 * One encrypted WebSocket session. The PC uses a self-signed certificate, so the
 * app trusts exactly the certificate whose SHA-256 [fingerprint] was paired.
 */
class TextBridgeClient(private val fingerprint: String, private val listener: Listener) {

    /** Called on OkHttp's reader thread, in the order the PC sent things. */
    interface Listener {
        fun onOpen(client: TextBridgeClient)
        fun onMessage(client: TextBridgeClient, data: JSONObject)
        fun onChunk(client: TextBridgeClient, frame: ByteString)
        fun onClosed(client: TextBridgeClient, reason: String)
    }

    @Volatile
    private var socket: WebSocket? = null

    fun connect(host: String, port: Int) {
        val trust = PinningTrustManager(fingerprint)
        val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
        val http = OkHttpClient.Builder()
            .sslSocketFactory(context.socketFactory, trust)
            // The certificate itself is pinned, so its host name is irrelevant.
            .hostnameVerifier { _, _ -> true }
            .connectTimeout(8, TimeUnit.SECONDS)
            .pingInterval(30, TimeUnit.SECONDS)
            .build()
        val request = Request.Builder().url("https://$host:$port").build()
        socket = http.newWebSocket(request, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                socket = webSocket
                listener.onOpen(this@TextBridgeClient)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                val data = try {
                    JSONObject(text)
                } catch (e: JSONException) {
                    return
                }
                listener.onMessage(this@TextBridgeClient, data)
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) =
                listener.onChunk(this@TextBridgeClient, bytes)

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                listener.onClosed(this@TextBridgeClient, "Disconnected by the PC")
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                listener.onClosed(
                    this@TextBridgeClient,
                    "Connection failed. Check Wi-Fi and Windows Firewall, or scan the QR again.",
                )
            }
        })
    }

    /** Returns false if the message could not be queued. */
    fun send(message: JSONObject): Boolean = socket?.send(message.toString()) ?: false

    /** Queues one file chunk, waiting while the network is behind. Not for the UI thread. */
    fun sendChunk(transferId: String, data: ByteArray, length: Int): Boolean {
        val current = socket ?: return false
        while (current.queueSize() > MAX_QUEUED_BYTES) {
            if (socket == null) return false
            Thread.sleep(10)
        }
        val frame = ByteArray(transferId.length + length)
        transferId.toByteArray(Charsets.US_ASCII).copyInto(frame)
        data.copyInto(frame, transferId.length, 0, length)
        return current.send(frame.toByteString())
    }

    fun close() {
        socket?.close(1000, null)
        socket = null
    }

    fun cancel() {
        socket?.cancel()
        socket = null
    }

    companion object {
        /**
         * Reads the PC's certificate fingerprint without sending anything, so the
         * user can compare it before a first manual connection. Blocks.
         */
        fun readFingerprint(host: String, port: Int): String {
            var seen = ""
            val trust = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>, type: String) =
                    throw CertificateException()

                override fun checkServerTrusted(chain: Array<out X509Certificate>, type: String) {
                    seen = sha256(chain[0])
                }

                override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
            }
            val context = SSLContext.getInstance("TLS").apply { init(null, arrayOf(trust), null) }
            val plain = java.net.Socket()
            plain.connect(java.net.InetSocketAddress(host, port), 8000)
            plain.soTimeout = 8000
            (context.socketFactory.createSocket(plain, host, port, true) as SSLSocket).use {
                it.startHandshake()
            }
            return seen
        }

        private fun sha256(certificate: X509Certificate): String =
            MessageDigest.getInstance("SHA-256").digest(certificate.encoded)
                .joinToString("") { "%02x".format(it) }
    }

    private class PinningTrustManager(private val expected: String) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) =
            throw CertificateException()

        override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) {
            if (chain.isEmpty() || !sha256(chain[0]).equals(expected, ignoreCase = true)) {
                throw CertificateException("This is not the paired PC")
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }
}
