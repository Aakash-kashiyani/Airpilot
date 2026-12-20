<p align="center">
  <img src="assets/banner.png" alt="AirPilot — Open-Source Voice & Vision Desktop Copilot" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/Aakash-kashiyani/Airpilot/releases/latest"><img src="https://img.shields.io/github/v/release/Aakash-kashiyani/Airpilot?style=for-the-badge&color=0284C7&label=Download" alt="Latest Release" /></a>
  <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20macOS-38BDF8?style=for-the-badge" alt="Platform" />
  <img src="https://img.shields.io/badge/Languages-99%2B%20Voice%20Auto--Detect-8B5CF6?style=for-the-badge" alt="99+ Languages" />
  <img src="https://img.shields.io/badge/License-MIT-10B981?style=for-the-badge" alt="MIT License" />
  <a href="https://github.com/Aakash-kashiyani/Airpilot/actions/workflows/build.yml"><img src="https://img.shields.io/github/actions/workflow/status/Aakash-kashiyani/Airpilot/build.yml?style=for-the-badge&label=Build" alt="Build Status" /></a>
</p>

<h3 align="center">Hands-free AI desktop & browser copilot — talk naturally in <i>any</i> language while AirPilot sees your screen, glides your real cursor, clicks exact UI elements, types live, and stops the instant you touch your mouse.</h3>

---

## Why AirPilot?
* **Zero Vendor Lock-In:** Works with **free Groq LPU** (`~0.4s` cloud vision on `qwen/qwen3.8-27b` + `whisper-large-v3-turbo` STT), **100% offline local Ollama** (`qwen3-vl`), **Google Gemini** (Live Duplex Audio + Computer Use), **OpenAI** (Responses + Realtime Voice), **Anthropic Claude**, or **OpenRouter**.
* **Understands ~99 Languages Naturally:** Speak English, Hindi/Devanagari, Hinglish, Urdu, Spanish, French, German, Arabic, Japanese, and mixed speech effortlessly with live voice barge-in and anti-echo/noise gating.
* **Ultra-Minimal Floating Orb UI:** One small glowing blue orb at the top-center of your screen — no cluttered dashboard blocking your apps.
* **True Native OS Control:** 120Hz quintic hardware cursor gliding, Windows **UI Automation (`IUIAutomation`)** & macOS Accessibility detection, multi-step batching (`ctrl+l` → URL → `enter` in one turn), and zero-change screen verification.
* **Instant Takeover & Safety:** Moving your physical mouse (or pressing `Esc` twice / saying `"stop"` / `"ruko"`) halts AirPilot **immediately**. High-risk commands ask first, and password managers are blocked by default.

---

## 30-Second Quickstart (Download App or Run 1-Line Installer)

### Option 1: Standalone Desktop App (Recommended — No Python Needed)
* **Windows:**
  1. Download **`AirPilot-Windows.zip`** from [**Releases**](https://github.com/Aakash-kashiyani/Airpilot/releases/latest).
  2. Unzip and double-click **`AirPilot.exe`**.
* **macOS:**
  1. Download **`AirPilot-macOS.dmg`** from [**Releases**](https://github.com/Aakash-kashiyani/Airpilot/releases/latest).
  2. Drag **AirPilot.app** into **Applications** and allow **Screen Recording**, **Accessibility**, and **Microphone** in **System Settings → Privacy & Security**.

### Option 2: 1-Line GitHub Source Install
* **Windows (PowerShell):**
  ```powershell
  powershell -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/Aakash-kashiyani/Airpilot/main/install_windows.ps1 | iex"
  ```
* **macOS (Terminal):**
  ```bash
  curl -fsSL https://raw.githubusercontent.com/Aakash-kashiyani/Airpilot/main/install_macos.sh | bash
  ```
* **Or clone manually / install via `pip`:**
  ```bash
  pip install "git+https://github.com/Aakash-kashiyani/Airpilot.git"
  airpilot
  ```

---

## Free API & Local Setup (Pick Any One)
Double-click the glowing orb (or press **`Ctrl+Space`**) → **Settings → Providers**:

1. **Free Fast Cloud — Groq (Recommended):** Get a free API key at [console.groq.com](https://console.groq.com), paste into the **Groq** slot (`qwen/qwen3.8-27b` + `whisper-large-v3-turbo`), click **Save**.
2. **100% Offline Zero-Key — Ollama:** Install [Ollama](https://ollama.com), run `ollama pull qwen3-vl:2b-instruct`, and click **Auto-Detect Ollama** in Settings.
3. **Full Live Voice Duplex — Gemini / OpenAI / Claude:** Add your API key for real-time WebSocket voice conversations + computer use.

---

## Controls & Everyday Voice Commands
| Control | Action |
| :--- | :--- |
| **Click top-center orb** | Start / stop hands-free listening |
| **Move physical mouse (32px+)** | **Emergency stop** — instant human takeover |
| **Double-click `Esc` or click `×`** | Cancel current task immediately |
| **Double-click orb / `Ctrl+Space`** | Open command bar & Settings |

Try saying in **any language**:
> *"Switch on Google Chrome and open a new tab"* • *"Play lo-fi beats on YouTube"* • *"Open Notepad and type meeting notes"* • *"क्रोम खोलो"* • *"Screen pe kya khula hai?"* • *"Scroll down"* • *"Split window left"* • *"Ruko bhai / Stop"*

---

## How It Works
```mermaid
flowchart LR
    V["Voice / Mic (99+ Languages)\nNoise Gate + Whisper Turbo / Local"] --> O["Orchestrator\n<5ms Reflex + Cross-Lingual Skill Memory"]
    S["Screen Capture + UI Automation\n(Win32 IUIAutomation / macOS AX)"] --> R["Multi-Provider Router\nGroq / Gemini / OpenAI / Claude / Ollama"]
    O -->|Unmatched Complex Goal| R
    R -->|Batched JSON Steps| E["Native OS Executor\n120Hz Cursor Glide + Typing + Hotkeys"]
    M["Hardware Mouse Watch (40ms)"] -->|User Moves Mouse| E
```

---

## Development & Tests
```powershell
git clone https://github.com/Aakash-kashiyani/Airpilot.git
cd Airpilot
python -m venv .venv
.\.venv\Scripts\pytest.exe -v
```
See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines. Tagging `v*` triggers [GitHub Actions](.github/workflows/build.yml) to test and publish fresh Windows & macOS binaries automatically.

<p align="center">
  If AirPilot saves you time, give it a ⭐ on <a href="https://github.com/Aakash-kashiyani/Airpilot">GitHub</a>! • <a href="LICENSE">MIT License</a>
</p>
