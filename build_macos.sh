#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

python3 -m pip install --upgrade pip pyinstaller
python3 -m pip install -r requirements.txt

pyinstaller \
  --noconfirm \
  --windowed \
  --name "AirPilot" \
  --osx-bundle-identifier "com.airpilot.desktop" \
  --add-data "assets:assets" \
  --collect-submodules airpilot \
  --collect-submodules pynput \
  --collect-data faster_whisper \
  --hidden-import keyring.backends.macOS \
  --hidden-import sounddevice \
  --hidden-import google.genai \
  --hidden-import openai \
  --hidden-import anthropic \
  airpilot/main.py

PLIST="dist/AirPilot.app/Contents/Info.plist"
if [ -f "$PLIST" ]; then
  /usr/libexec/PlistBuddy -c "Add :NSScreenCaptureUsageDescription string 'AirPilot captures your screen so it can see apps and assist you in real time.'" "$PLIST" || true
  /usr/libexec/PlistBuddy -c "Add :NSMicrophoneUsageDescription string 'AirPilot uses your microphone for real-time voice commands.'" "$PLIST" || true
  /usr/libexec/PlistBuddy -c "Add :NSAppleEventsUsageDescription string 'AirPilot reads Accessibility elements to click buttons accurately.'" "$PLIST" || true
fi

if command -v hdiutil >/dev/null 2>&1; then
  hdiutil create -volname "AirPilot" -srcfolder "dist/AirPilot.app" -ov -format UDZO "dist/AirPilot-macOS.dmg"
  echo "Built dist/AirPilot-macOS.dmg"
fi
