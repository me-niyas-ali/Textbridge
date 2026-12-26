# TextBridge for Windows

Send text and files between your Windows PC and up to 5 Android phones on the same Wi-Fi.

## Use
1. Run `TextBridge.exe` (no Python needed). The server starts by itself.
2. When Windows Firewall asks, allow access on **Private networks** only.
3. On the phone tap **Scan QR code** and point it at the PC window.
   Or type the IP, port and PIN, turn on the switch, and check that the security code
   on the phone matches the one on the PC.
4. **Text:** click into a text field on the PC, then tap **Send to PC** on the phone.
5. **Phone to PC:** tap **Send files to PC**, or use Share > TextBridge in any app.
   Files arrive in `Downloads\TextBridge`.
6. **PC to phone:** click **Send file** on the phone's card, or drop files onto the card.
   Files arrive in `Download/TextBridge` on the phone.

The switch on a phone's card stops that phone from sending or receiving until you turn
it back on, or restart the server app. A new PIN is generated each time the app starts.

## Run from source / build the EXE
Python 3.10+:

    pip install -r requirements.txt
    python main.py

Double-click `build.bat` to create `dist\TextBridge.exe`.

## Security
- Traffic is encrypted (TLS). The PC makes its own certificate, kept in `%APPDATA%\TextBridge`,
  and the phone trusts only that one. The QR code carries its fingerprint.
- The QR code contains the PIN. Do not let others photograph it.
- Use it on private networks you trust, and never forward port 8765 on your router.
- Non-private addresses and browser connections are refused. Five wrong PINs block a
  device for a minute.
- Received files are saved, never opened or run. Open them with the usual care.
- Pasting into a terminal can run text, so check where your cursor is.

## Limits
- Up to 5 phones and 4 GB per file. A broken transfer starts again from the beginning.
- "Text pasted successfully" means Ctrl+V was sent to the focused window.
- Apps running as administrator cannot be pasted into (Windows blocks it).

## Troubleshooting
- **Phone cannot connect:** same Wi-Fi on both; Windows network set to Private; router
  "AP/client isolation" off; turn off any VPN.
- **"Failed" after reinstalling the PC app:** scan the QR code again.
- **Wrong IP shown:** with VPNs or virtual adapters, check `ipconfig` for the Wi-Fi IPv4 address.
- **Port in use:** close the other TextBridge window.
