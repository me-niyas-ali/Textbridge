# TextBridge

Type on Android, press Send, and the text is pasted into the focused field on Windows.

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
1. PC window shows Running, IP and PIN.
2. Phone connects; PC shows Phone Connected and the device name.
3. Send into Notepad, Chrome's address bar and a Word document. Try English, Malayalam,
   Arabic, Hindi, emoji, several lines and a very long message.
4. Copy something on the PC, send from the phone, press Ctrl+V: your own copy comes back.
5. Turn phone Wi-Fi off: the PC returns to Waiting for Phone within about 20 seconds.
