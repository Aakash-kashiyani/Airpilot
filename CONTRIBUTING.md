# Contributing to AirPilot

Thanks for helping make **AirPilot** faster, smarter, and accessible across every language and desktop!

## Quick Development Setup
```bash
git clone https://github.com/Aakash-kashiyani/Airpilot.git
cd Airpilot
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS:   source .venv/bin/activate
pip install -r requirements.txt
pytest -v
```

## Ideas Always Welcome
- New multilingual conversational reflexes (`airpilot/core/reflex.py`) and built-in skills (`airpilot/core/memory.py`)
- Better Accessibility / UI Automation adapters (`airpilot/platform/windows.py`, `airpilot/platform/macos.py`)
- Custom app tool packs (`tools.json`)
- Packaging, docs, translations, and bug reports with sample logs (`~/.airpilot/audit/`)
