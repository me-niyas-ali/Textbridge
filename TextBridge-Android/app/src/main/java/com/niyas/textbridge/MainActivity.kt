package com.niyas.textbridge

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions

private val Teal = Color(0xFF22D3C5)

private val Dark = darkColorScheme(
    primary = Teal, onPrimary = Color.Black,
    background = Color(0xFF050506), onBackground = Color.White,
    surface = Color(0xFF19191C), onSurface = Color.White,
    onSurfaceVariant = Color(0xFF8E8E93), outline = Color(0xFF3A3A40),
)

private val Light = lightColorScheme(
    primary = Color(0xFF0B8F85), onPrimary = Color.White,
    background = Color(0xFFEEF0F3), onBackground = Color(0xFF111113),
    surface = Color.White, onSurface = Color(0xFF111113),
    onSurfaceVariant = Color(0xFF6E6E73), outline = Color(0xFFC7C9CE),
)

private val manager = ConnectionManager

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        manager.init(this)
        if (savedInstanceState == null) receiveShare(intent)
        setContent {
            val dark = manager.darkTheme ?: isSystemInDarkTheme()
            LaunchedEffect(dark) {
                val bars = if (dark) SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
                else SystemBarStyle.light(
                    android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT,
                )
                enableEdgeToEdge(bars, bars)
            }
            MaterialTheme(colorScheme = if (dark) Dark else Light) { MainScreen(dark) }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        receiveShare(intent)
    }

    /** Files or text shared from another app. */
    @Suppress("DEPRECATION")
    private fun receiveShare(intent: Intent) {
        val uris: List<Uri> = when (intent.action) {
            Intent.ACTION_SEND ->
                listOfNotNull(intent.getParcelableExtra<Uri>(Intent.EXTRA_STREAM))
            Intent.ACTION_SEND_MULTIPLE ->
                intent.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM).orEmpty()
            else -> return
        }
        // Only content shared through a provider: never a path into this app's own files.
        val safe = uris.filter { it.scheme == "content" }
        if (safe.isNotEmpty()) manager.sendFiles(safe)
        else intent.getStringExtra(Intent.EXTRA_TEXT)?.let { manager.message = it }
    }
}

@Composable
private fun MainScreen(dark: Boolean) {
    val permissions = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) {}
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33) {
            permissions.launch(arrayOf(Manifest.permission.POST_NOTIFICATIONS))
        } else if (Build.VERSION.SDK_INT <= 28) {
            permissions.launch(arrayOf(Manifest.permission.WRITE_EXTERNAL_STORAGE))
        }
    }
    Scaffold(containerColor = MaterialTheme.colorScheme.background) { insets ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(insets)
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "TextBridge", Modifier.weight(1f), fontSize = 26.sp,
                    fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.onBackground,
                )
                OutlinedButton({ manager.setDark(!dark) }) {
                    Text(if (dark) "Light mode" else "Dark mode")
                }
            }
            ConnectionCard()
            MessageCard()
            FilesCard()
        }
    }
    manager.trust?.let { trust ->
        AlertDialog(
            onDismissRequest = { manager.answerTrust(false) },
            title = { Text("Is this your PC?") },
            text = {
                Text(
                    "Connect only if the security code in the TextBridge window on the PC is:" +
                        "\n\n${trust.code}",
                )
            },
            confirmButton = { TextButton({ manager.answerTrust(true) }) { Text("It matches") } },
            dismissButton = { TextButton({ manager.answerTrust(false) }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun Tile(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(
        modifier.fillMaxWidth(),
        shape = RoundedCornerShape(22.dp),
        color = MaterialTheme.colorScheme.surface,
    ) {
        Column(Modifier.padding(16.dp), Arrangement.spacedBy(10.dp), content = content)
    }
}

@Composable
private fun Muted(text: String) {
    Text(
        text, color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodySmall,
    )
}

@Composable
private fun ConnectionCard() {
    val idle = manager.state == ConnectionState.DISCONNECTED
    val scanner = rememberLauncherForActivityResult(ScanContract()) { result ->
        result.contents?.let(manager::pair)
    }
    Tile {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(
                    when (manager.state) {
                        ConnectionState.CONNECTED -> manager.pcName
                        ConnectionState.CONNECTING -> "Connecting..."
                        ConnectionState.DISCONNECTED -> "Disconnected"
                    },
                    style = MaterialTheme.typography.titleLarge,
                )
                Muted(manager.status)
            }
            Switch(
                checked = !idle,
                onCheckedChange = { if (it) manager.connect() else manager.disconnect() },
                colors = SwitchDefaults.colors(
                    checkedTrackColor = Teal, checkedThumbColor = Color.White,
                ),
            )
        }
        if (idle) {
            Button(
                {
                    scanner.launch(
                        ScanOptions()
                            .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                            .setPrompt("Scan the QR code on your PC")
                            .setBeepEnabled(false)
                            .setOrientationLocked(false),
                    )
                },
                Modifier.fillMaxWidth(),
                colors = ButtonDefaults.buttonColors(containerColor = Teal, contentColor = Color.Black),
            ) { Text("Scan QR code") }
            Muted("Or enter the details, then turn on the switch.")
            // Some keyboards only offer a comma on the number pad.
            Field("PC IP address", manager.ip, KeyboardType.Decimal) {
                manager.ip = it.replace(',', '.')
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Field("Port", manager.port, KeyboardType.Number, Modifier.weight(1f)) {
                    manager.port = it.filter(Char::isDigit).take(5)
                }
                Field("PIN", manager.pin, KeyboardType.NumberPassword, Modifier.weight(1f)) {
                    manager.pin = it.filter(Char::isDigit).take(6)
                }
            }
        }
    }
}

@Composable
private fun Field(
    label: String,
    value: String,
    keyboard: KeyboardType,
    modifier: Modifier = Modifier.fillMaxWidth(),
    onChange: (String) -> Unit,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        modifier = modifier,
        label = { Text(label) },
        singleLine = true,
        shape = RoundedCornerShape(14.dp),
        keyboardOptions = KeyboardOptions(keyboardType = keyboard),
    )
}

@Composable
private fun MessageCard() {
    val text = manager.message
    Tile {
        Text("Text", style = MaterialTheme.typography.titleMedium)
        OutlinedTextField(
            value = text,
            onValueChange = { manager.message = it },
            modifier = Modifier.fillMaxWidth().heightIn(min = 140.dp, max = 320.dp),
            readOnly = manager.sending,
            placeholder = { Text("Type your message here...") },
            shape = RoundedCornerShape(14.dp),
        )
        Muted("${text.codePointCount(0, text.length)} characters")
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            OutlinedButton(manager::clear, enabled = text.isNotEmpty() && !manager.sending) {
                Text("Clear")
            }
            Button(
                manager::send,
                Modifier.weight(1f),
                enabled = manager.state == ConnectionState.CONNECTED &&
                    text.isNotEmpty() && !manager.sending,
            ) { Text(if (manager.sending) "Sending..." else "Send to PC") }
        }
        if (manager.sendStatus.isNotEmpty()) {
            Text(
                manager.sendStatus,
                color = if (manager.sendFailed) MaterialTheme.colorScheme.error
                else MaterialTheme.colorScheme.primary,
            )
        }
    }
}

@Composable
private fun FilesCard() {
    val picker = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments(),
    ) { manager.sendFiles(it) }
    Tile {
        Text("Files", style = MaterialTheme.typography.titleMedium)
        Button(
            { picker.launch(arrayOf("*/*")) },
            Modifier.fillMaxWidth(),
            enabled = manager.state == ConnectionState.CONNECTED,
        ) { Text("Send files to PC") }
        if (manager.waitingCount > 0) {
            Muted("${manager.waitingCount} shared file(s) will be sent when you connect.")
        }
        Muted("Files from the PC are saved in Download/TextBridge.")
        manager.transfers.forEach { transfer ->
            Spacer(Modifier.height(2.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(transfer.name, maxLines = 1)
                    Muted("${transfer.status} · ${transfer.percent}%")
                }
                if (transfer.active) {
                    TextButton({ manager.cancel(transfer) }) { Text("Cancel") }
                }
            }
            if (transfer.active) {
                LinearProgressIndicator(
                    progress = { transfer.percent / 100f },
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
    }
}
