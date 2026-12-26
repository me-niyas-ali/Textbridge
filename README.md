# TextBridge

Send text and files between Android phones (up to 5) and a Windows PC over Wi-Fi, encrypted.
Update the PC and phone apps together: version 2 does not talk to version 1.

- `TextBridge-Windows/` – desktop receiver (see its README)
- `TextBridge-Android/` – Android app (Android 8.0+)

## Get the EXE and APK with GitHub (nothing to install)
1. Create a **private** GitHub repository and push this whole folder, including `.github`.
2. Open **Actions → Build TextBridge** and wait for it to finish.
3. Download the two artifacts: `TextBridge.exe`, and the debug APK (plus the release APK
   if you added the secrets below).

### Signed release APK
Create a key once and keep it safe (updates must be signed with the same key):

    keytool -genkeypair -v -keystore release.jks -alias textbridge -keyalg RSA -keysize 2048 -validity 10000

In the repository: **Settings → Secrets and variables → Actions**, add
`KEYSTORE_PASSWORD` (the password you chose) and `KEYSTORE_BASE64`. To get the latter in PowerShell:

    [Convert]::ToBase64String([IO.File]::ReadAllBytes("release.jks")) | Set-Clipboard

## Or build on your own PC
- **EXE:** install Python 3.10+, run `TextBridge-Windows\build.bat`.
- **APK:** open `TextBridge-Android` in Android Studio, let it sync, then
  **Build → Build APK(s)**. For a signed release use **Build → Generate Signed App Bundle / APK**.

## Install on the phone
Copy the APK to the phone, open it, and allow "Install unknown apps" for the app you
opened it from. With USB debugging: `adb install app-debug.apk`.
If you switch from the debug to the release APK, uninstall the old one first.

## Acceptance test (run after building)
1. PC shows Running, a QR code, IP, PIN and security code.
2. Scan the QR code. A card for the phone appears on the PC.
3. Also connect once by typing the details; compare the security codes.
4. Send text into Notepad and Chrome (English, Malayalam, Arabic, Hindi, emoji, several lines).
5. Send a photo and a large video each way. Try Cancel, and Share from the Gallery.
6. Put the app in the background and send a file from the PC.
7. Connect a second phone and use both.
8. Turn phone Wi-Fi off: its card disappears from the PC within about a minute.
