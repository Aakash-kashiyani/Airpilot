#!/usr/bin/env bash
set -euo pipefail

# GitHub / local installer for AirPilot on macOS
DEFAULT_REPO="https://github.com/Aakash-kashiyani/Airpilot.git"
REPO_URL="${1:-$DEFAULT_REPO}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)"

if [ -f "$SCRIPT_DIR/airpilot/main.py" ]; then
  TARGET_DIR="$SCRIPT_DIR"
else
  TARGET_DIR="$HOME/Applications/AirPilotSource"
  if [ -d "$TARGET_DIR/.git" ]; then
    git -C "$TARGET_DIR" pull --ff-only
  else
    rm -rf "$TARGET_DIR"
    git clone "$REPO_URL" "$TARGET_DIR"
  fi
fi

cd "$TARGET_DIR"
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
python3 -m pip install --no-deps -e .

# Create a double-clickable macOS Application bundle in /Applications/AirPilot.app
APP_DIR="/Applications/AirPilot.app"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"
cat > "$APP_DIR/Contents/MacOS/AirPilot" <<EOF
#!/usr/bin/env bash
exec "$TARGET_DIR/.venv/bin/python" -m airpilot.main "\$@"
EOF
chmod +x "$APP_DIR/Contents/MacOS/AirPilot"

cat > "$APP_DIR/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>AirPilot</string>
  <key>CFBundleIdentifier</key><string>com.airpilot.desktop</string>
  <key>CFBundleVersion</key><string>0.1.0</string>
  <key>CFBundleExecutable</key><string>AirPilot</string>
  <key>LSUIElement</key><true/>
  <key>NSScreenCaptureUsageDescription</key><string>AirPilot sees your screen to click, navigate, and assist you.</string>
  <key>NSMicrophoneUsageDescription</key><string>AirPilot listens to your voice commands hands-free.</string>
  <key>NSAppleEventsUsageDescription</key><string>AirPilot reads Accessibility controls to click buttons accurately.</string>
</dict>
</plist>
PLIST

echo "Installed AirPilot! Open /Applications/AirPilot.app (and allow Accessibility, Screen Recording, and Microphone in System Settings)."
