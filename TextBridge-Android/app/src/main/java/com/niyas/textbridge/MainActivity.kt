package com.niyas.textbridge

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val colors = if (isSystemInDarkTheme()) darkColorScheme() else lightColorScheme()
            MaterialTheme(colorScheme = colors) { MainScreen() }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun MainScreen(manager: ConnectionManager = viewModel()) {
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("TextBridge") },
                actions = { Indicator(manager.state, Modifier.padding(end = 16.dp)) },
            )
        },
    ) { insets ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(insets)
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            ConnectionCard(manager)
            MessageEditor(manager)
        }
    }
}

@Composable
private fun Indicator(state: ConnectionState, modifier: Modifier = Modifier) {
    val (color, label) = when (state) {
        ConnectionState.CONNECTED -> Color(0xFF22A05A) to "Connected"
        ConnectionState.CONNECTING -> Color.Gray to "Connecting"
        ConnectionState.DISCONNECTED -> Color.Gray to "Disconnected"
    }
    Row(
        modifier,
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Canvas(Modifier.size(10.dp)) { drawCircle(color) }
        Text(label, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
private fun ConnectionCard(manager: ConnectionManager) {
    val idle = manager.state == ConnectionState.DISCONNECTED
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Field("PC IP address", manager.ip, idle, KeyboardType.Decimal) {
                // Some keyboards only offer a comma on the number pad.
                manager.ip = it.replace(',', '.')
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Field("Port", manager.port, idle, KeyboardType.Number, Modifier.weight(1f)) {
                    manager.port = it.filter(Char::isDigit).take(5)
                }
                Field("PIN", manager.pin, idle, KeyboardType.NumberPassword, Modifier.weight(1f)) {
                    manager.pin = it.filter(Char::isDigit).take(6)
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Button(manager::connect, Modifier.weight(1f), enabled = idle) { Text("Connect") }
                OutlinedButton(manager::disconnect, Modifier.weight(1f), enabled = !idle) {
                    Text("Disconnect")
                }
            }
            Text(manager.status, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun Field(
    label: String,
    value: String,
    enabled: Boolean,
    keyboard: KeyboardType,
    modifier: Modifier = Modifier.fillMaxWidth(),
    onChange: (String) -> Unit,
) {
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        modifier = modifier,
        enabled = enabled,
        label = { Text(label) },
        singleLine = true,
        shape = RoundedCornerShape(14.dp),
        keyboardOptions = KeyboardOptions(keyboardType = keyboard),
    )
}

@Composable
private fun MessageEditor(manager: ConnectionManager) {
    val text = manager.message
    OutlinedTextField(
        value = text,
        onValueChange = { manager.message = it },
        modifier = Modifier.fillMaxWidth().heightIn(min = 180.dp, max = 360.dp),
        readOnly = manager.sending,
        placeholder = { Text("Type your message here...") },
        shape = RoundedCornerShape(14.dp),
    )
    Text(
        "${text.codePointCount(0, text.length)} characters",
        style = MaterialTheme.typography.labelMedium,
    )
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
