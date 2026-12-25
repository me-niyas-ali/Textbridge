# TextBridge for Windows

Receives text from the TextBridge Android app and pastes it where your cursor is.

## Use
1. Run `TextBridge.exe` (no Python needed). The server starts by itself.
2. When Windows Firewall asks, allow access on **Private networks** only.
3. On the phone enter the IP, port and PIN shown on the PC, then tap Connect.
4. Click into a text field on the PC, then tap **Send to PC** on the phone.

A new PIN is generated each time the app starts.

## Run from source / build the EXE
Python 3.10+:

    pip install -r requirements.txt
    python main.py

Double-click `build.bat` to create `dist\TextBridge.exe`.

## Security: trusted private networks only
Traffic is plain `ws://`, **not encrypted**. Anyone able to watch your Wi-Fi could read
the PIN and your text. Do not use it on public Wi-Fi and never forward port 8765 on
your router. The receiver refuses non-private addresses and browser connections,
allows one phone, and blocks a device for a minute after five wrong PINs.
Received text is only pasted, never executed by TextBridge. Note that pasting into a
terminal can run it, so check where your cursor is.

## Limits
- "Text pasted successfully" means Ctrl+V was sent to the focused window. Windows cannot
  confirm that a text field had the cursor.
- Apps running as administrator cannot be pasted into (Windows blocks it).
- Some terminals use a different paste shortcut than Ctrl+V.
- The old clipboard is restored after the paste, unless you copied something in between.
  A few special formats (some application-private objects) cannot be preserved.

## Troubleshooting
- **Phone cannot connect:** same Wi-Fi on both; Windows network set to Private; router
  "AP/client isolation" off; turn off any VPN.
- **Wrong IP shown:** with VPNs or virtual adapters, check `ipconfig` for the Wi-Fi IPv4 address.
- **Port in use:** close the other TextBridge window.
