"""Ultra-fast (<5ms) natural-language & multilingual local reflex router."""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from airpilot.core.models import ActionType, AgentAction

FAST_APP_TARGETS = (
    "google chrome",
    "microsoft edge",
    "visual studio code",
    "file explorer",
    "task manager",
    "command prompt",
    "snipping tool",
    "control panel",
    "calculator",
    "calc",
    "notepad",
    "chrome",
    "edge",
    "firefox",
    "explorer",
    "files",
    "terminal",
    "powershell",
    "settings",
    "paint",
    "vscode",
    "vs code",
    "spotify",
    "discord",
    "whatsapp",
    "telegram",
    "powerpoint",
    "word",
    "excel",
    "vlc",
    "zoom",
    "teams",
    "obs",
)

QUICK_URLS = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp": "https://web.whatsapp.com",
}

DEVANAGARI_MAP = {
    "क्रोम": "chrome",
    "नोटपैड": "notepad",
    "कैलकुलेटर": "calculator",
    "यूट्यूब": "youtube",
    "गूगल": "google",
    "व्हाट्सएप": "whatsapp",
    "सेटिंग्स": "settings",
    "फाइल एक्सप्लोरर": "explorer",
    "टर्मिनल": "terminal",
    "खोलो": "kholo",
    "खोल": "kholo",
    "चलाओ": "chalao",
    "लिखो": "likho",
    "लिख": "likho",
    "बंद करो": "band karo",
    "नीचे": "neeche",
    "ऊपर": "upar",
    "स्क्रॉल": "scroll",
    "मेरा": "mera",
    "मेरी": "meri",
    "अभी": "abhi",
    "जरा": "zara",
    "प्लीज": "please",
    "भाई": "bhai",
    "और": "and",
    "सर्च करो": "search",
    "खोजो": "search",
}

FILLER_PHRASES = (
    "that is already open",
    "which is already open",
    "already open",
    "right now",
    "a little",
    "a bit",
    "slightly",
    "thoda",
    "for me",
    "please",
    "kindly",
    "can you",
    "could you",
    "would you",
    "hey airpilot",
    "airpilot",
    "bhai",
    "bro",
    "yaar",
    "just",
    "meri",
    "mera",
    "my",
    "the",
    "abhi",
    "zara",
    "ahora",
    "por favor",
    "s il te plait",
    "bitte",
)


def _normalize_multilingual(text: str) -> str:
    out = text
    for src, dst in DEVANAGARI_MAP.items():
        out = out.replace(src, f" {dst} ")
    return re.sub(r"\s+", " ", out).strip()


def _strip_conversational_fillers(text: str) -> str:
    cleaned = f" {text} "
    for f in FILLER_PHRASES:
        cleaned = re.sub(rf"\b{re.escape(f)}\b", " ", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()


_LEADING_CORRECTIONS_RE = re.compile(
    r"^(?:(?:no[\s,]+)?i\s+(?:said|mean|meant)|actually|okay|ok|alright|so|now|please|can\s+you|could\s+you|go\s+ahead\s+and)\s+",
    flags=re.IGNORECASE,
)

_DANGLING_SEARCH_TOKENS = {
    "about", "the", "a", "an", "for", "of", "in", "on", "to", "with", "at", "by", "from", "my", "this", "that", "something", "me", "it",
}


def _strip_leading_corrections(text: str) -> str:
    cur = text.strip()
    for _ in range(3):
        nxt = _LEADING_CORRECTIONS_RE.sub("", cur).strip()
        if nxt == cur:
            break
        cur = nxt
    return cur


def match_fast_reflex_chain(goal: str) -> list[AgentAction] | None:
    """Match single or compound unambiguous voice commands ('open notepad and type hello') in <5ms."""
    raw = _strip_leading_corrections(_normalize_multilingual(goal.strip()))
    if not raw:
        return None

    # Compound chain 1: "open <app> and type/write <text>"
    cm = re.match(
        r"^(?:please |can you )?(?:open|launch|start|switch to)\s+([a-z0-9\s]+?)\s+(?:and|then)\s+(?:type|write|likho)\s+(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if cm:
        app_part = _strip_conversational_fillers(cm.group(1).lower())
        text_part = cm.group(2).strip()
        if app_part in FAST_APP_TARGETS and len(text_part) <= 160:
            return [
                AgentAction(action=ActionType.OPEN_APP, text=app_part, label=f"Opening {app_part.title()}", reason="Fast chain: open app", provider="reflex", model="local-reflex"),
                AgentAction(action=ActionType.WAIT, seconds=0.6, label="Waiting for window", reason="Wait for app focus", provider="reflex", model="local-reflex"),
                AgentAction(action=ActionType.TYPE, text=text_part, label=f"Typing: {text_part[:24]}", reason="Fast chain: type text", provider="reflex", model="local-reflex"),
            ]

    # Compound chain 2: Chrome / Edge / YouTube / Google search in one smooth sequence
    sm = re.match(
        r"^(?:please |can you )?(?:open|launch|start)\s+(chrome|google chrome|edge|microsoft edge|google|youtube)\s+(?:and|then)\s+(?:search(?:\s+for)?|find|play)\s+(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if sm:
        target_app = sm.group(1).lower()
        query = re.sub(r"\s+(?:on youtube|on google|on chrome)$", "", sm.group(2).strip(), flags=re.IGNORECASE).strip()
        if query and len(query) <= 140:
            url = (
                f"https://www.youtube.com/results?search_query={quote_plus(query)}"
                if "youtube" in target_app
                else f"https://www.google.com/search?q={quote_plus(query)}"
            )
            return [
                AgentAction(action=ActionType.OPEN_APP, text=url, label=f"Searching: {query[:26]}", reason="Fast web search", provider="reflex", model="local-reflex"),
            ]

    # Direct Hindi chain: "<app> kholo and <text> likho"
    hm_chain = re.match(
        r"^([a-z0-9\s]+?)\s+(?:kholo|chalao)\s+(?:aur|and)\s+(?:likho|type|write)\s+(.+)$",
        raw,
        flags=re.IGNORECASE,
    )
    if hm_chain:
        app_part = _strip_conversational_fillers(hm_chain.group(1).lower())
        text_part = hm_chain.group(2).strip()
        if app_part in FAST_APP_TARGETS and len(text_part) <= 160:
            return [
                AgentAction(action=ActionType.OPEN_APP, text=app_part, label=f"Opening {app_part.title()}", reason="Fast Hindi chain", provider="reflex", model="local-reflex"),
                AgentAction(action=ActionType.WAIT, seconds=0.6, label="Waiting for window", reason="Wait for app focus", provider="reflex", model="local-reflex"),
                AgentAction(action=ActionType.TYPE, text=text_part, label=f"Typing: {text_part[:24]}", reason="Fast Hindi type", provider="reflex", model="local-reflex"),
            ]

    # Compound chain 2b: "focus/open <browser> and open/go to <site/url>"
    bm_url = re.match(
        r"^(?:please |can you )?(?:focus|switch to|switch on|open|launch|start)\s+(chrome|google chrome|edge|microsoft edge|firefox)\s+(?:and|then)\s+(?:open|go to|visit|load|launch)\s+([a-z0-9.-]+(?:\.[a-z]{2,})?(?:/\S*)?)$",
        re.sub(r"\.(?=\s|$)", "", raw.lower()),
        flags=re.IGNORECASE,
    )
    if bm_url:
        b_app = bm_url.group(1).strip().lower()
        site = bm_url.group(2).strip().lower()
        url = QUICK_URLS.get(site) or (site if site.startswith(("http://", "https://")) else (f"https://{site}" if "." in site else f"https://www.{site}.com"))
        return [
            AgentAction(action=ActionType.OPEN_APP, text=b_app, label=f"Focus {b_app.title()}", reason="Focus browser", provider="reflex", model="local-reflex"),
            AgentAction(action=ActionType.WAIT, seconds=0.35, label="Wait for focus", reason="Wait for window", provider="reflex", model="local-reflex"),
            AgentAction(action=ActionType.HOTKEY, keys=["ctrl", "l"], label="Focus address bar", reason="Ctrl+L", provider="reflex", model="local-reflex"),
            AgentAction(action=ActionType.TYPE, text=url, label=f"Opening {site}", reason="Type URL", provider="reflex", model="local-reflex"),
            AgentAction(action=ActionType.KEY, key="enter", label="Navigate", reason="Press Enter", provider="reflex", model="local-reflex"),
        ]

    # Compound chain 3: "<browser action> in <browser>" (e.g. "open a new tab in Google Chrome.")
    bm_clean = re.sub(r"\.(?=\s|$)", "", re.sub(r"[!?,;:\"'`~@#$%^&*()\[\]{}<>/\\|_+=—–\-।॥،؟…]+", " ", raw.lower()))
    bm_raw = _strip_conversational_fillers(bm_clean)
    bm = re.match(
        r"^(?:open\s+(?:a\s+)?)?(new tab|naya tab|new window|new incognito window|incognito window|close tab|close this tab|reopen closed tab|open downloads|downloads|open history|history)\s+(?:in|on)\s+([a-z0-9\s]+)$",
        bm_raw,
        flags=re.IGNORECASE,
    )
    if bm:
        b_act = bm.group(1).strip().lower()
        b_app = _strip_conversational_fillers(bm.group(2).strip().lower())
        if b_app in {"chrome", "google chrome", "edge", "microsoft edge", "firefox"}:
            b_hotkeys = {
                "new tab": (["ctrl", "t"], "New tab"),
                "naya tab": (["ctrl", "t"], "New tab"),
                "new window": (["ctrl", "n"], "New window"),
                "new incognito window": (["ctrl", "shift", "n"], "Incognito window"),
                "incognito window": (["ctrl", "shift", "n"], "Incognito window"),
                "close tab": (["ctrl", "w"], "Close tab"),
                "close this tab": (["ctrl", "w"], "Close tab"),
                "reopen closed tab": (["ctrl", "shift", "t"], "Reopen tab"),
                "open downloads": (["ctrl", "j"], "Downloads"),
                "downloads": (["ctrl", "j"], "Downloads"),
                "open history": (["ctrl", "h"], "History"),
                "history": (["ctrl", "h"], "History"),
            }[b_act]
            return [
                AgentAction(action=ActionType.OPEN_APP, text=b_app, label=f"Focus {b_app.title()}", reason="Focus target browser", provider="reflex", model="local-reflex"),
                AgentAction(action=ActionType.WAIT, seconds=0.35, label="Wait for focus", reason="Ensure window is active", provider="reflex", model="local-reflex"),
                AgentAction(action=ActionType.HOTKEY, keys=b_hotkeys[0], label=b_hotkeys[1], reason=f"Browser action: {b_act}", provider="reflex", model="local-reflex"),
            ]

    single = match_fast_reflex(raw)
    return [single] if single is not None else None


def match_fast_reflex(goal: str) -> AgentAction | None:
    """Understand natural conversational speech across languages and execute obvious desktop actions in <5ms."""
    raw = _strip_leading_corrections(_normalize_multilingual(goal.strip()))
    # Strip punctuation & trailing sentence periods (preserving '.' inside URL domains and Unicode vowel matras)
    text = re.sub(r"\.(?=\s|$)", "", re.sub(r"[!?,;:\"'`~@#$%^&*()\[\]{}<>/\\|_+=—–\-।॥،؟…]+", " ", raw.lower())).strip()
    text = re.sub(r"\s+", " ", text)
    if not text:
        return None

    # Instant typing reflex across EN / Hindi-Hinglish / ES / FR / DE / PT / AR-roman
    tm = re.match(r"^(?:please |can you )?(?:type|write|likho|likh|escribe|écris|schreib|escreva)\s+(.+)$", raw, flags=re.IGNORECASE)
    if tm and len(tm.group(1).strip()) <= 160:
        to_type = tm.group(1).strip()
        return AgentAction(
            action=ActionType.TYPE,
            text=to_type,
            label=f"Typing: {to_type[:24]}",
            reason="Instant reflex: type text",
            provider="reflex",
            model="local-reflex",
        )

    # Unambiguous web search ("search about <q>", "search for <q>", "search <q> on google/youtube", "google <q>")
    ys = re.match(r"^(?:search(?:\s+about|\s+for)?|find|play)\s+(.+?)\s+(?:on|in)\s+youtube$", raw, flags=re.IGNORECASE)
    if ys and len(ys.group(1).strip()) <= 140:
        q = ys.group(1).strip().rstrip(".")
        return AgentAction(action=ActionType.OPEN_APP, text=f"https://www.youtube.com/results?search_query={quote_plus(q)}", label=f"YouTube: {q[:24]}", reason="Instant YouTube search", provider="reflex", model="local-reflex")

    gs = re.match(r"^(?:search(?:\s+(?:about|for|on\s+google))?|google)\s+(.+)$", raw, flags=re.IGNORECASE)
    if (
        gs
        and not re.search(r"\b(page|screen|file|folder|tab|screen pe|here|this)\b", gs.group(1), flags=re.IGNORECASE)
        and not re.match(r"^(chrome|docs|drive|meet|maps|translate|calendar|photos|mail)\b", gs.group(1).strip(), flags=re.IGNORECASE)
        and len(gs.group(1).strip()) <= 140
    ):
        q = re.sub(r"^(?:about|for)\s+(?:the\s+)?", "", gs.group(1).strip(), flags=re.IGNORECASE).strip()
        q = re.sub(r"\s+on google$", "", q, flags=re.IGNORECASE).strip().rstrip(".,?!")
        q_tokens = [tok.lower() for tok in q.split() if tok]
        # Never fire Google searches on incomplete speech fragments ("search about", "search about the")
        if q and not all(tok in _DANGLING_SEARCH_TOKENS for tok in q_tokens) and q_tokens[-1] not in _DANGLING_SEARCH_TOKENS:
            return AgentAction(action=ActionType.OPEN_APP, text=f"https://www.google.com/search?q={quote_plus(q)}", label=f"Search: {q[:24]}", reason="Instant web search", provider="reflex", model="local-reflex")

    lean = _strip_conversational_fillers(text.replace(".", " ")).strip()
    lean_url_cand = _strip_conversational_fillers(text).strip()

    # Open / focus / switch to app, quick site, or explicit domain URL
    m = re.match(
        r"^(?:open up|open|launch|start|switch to|switch on|turn on|bring up|bring|show|focus|go to|kholo|chalao|abre|abrir|ouvre|ouvrir|öffne|abra|افتح|افتحي)\s+(.+)$",
        lean_url_cand,
    )
    if m:
        rest_url = m.group(1).strip()
        if re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/\S*)?", rest_url):
            full_url = f"https://{rest_url}" if not rest_url.startswith(("http://", "https://")) else rest_url
            return AgentAction(action=ActionType.OPEN_APP, text=full_url, label=f"Opening {rest_url[:26]}", reason="Instant reflex: open URL", provider="reflex", model="local-reflex")

        rest = rest_url.replace(".", " ").strip()
        if rest in QUICK_URLS:
            return AgentAction(
                action=ActionType.OPEN_APP,
                text=QUICK_URLS[rest],
                label=f"Opening {rest.title()}",
                reason=f"Instant reflex: open {rest}",
                provider="reflex",
                model="local-reflex",
            )
        for app in FAST_APP_TARGETS:
            if rest == app or rest in {f"{app} app", f"{app} browser", f"{app} window"}:
                return AgentAction(
                    action=ActionType.OPEN_APP,
                    text=app,
                    label=f"Opening {app.title()}",
                    reason=f"Instant reflex: open {app}",
                    provider="reflex",
                    model="local-reflex",
                )

    # Hindi/Hinglish/Urdu suffix "<app> kholo / chalu karo / dikhao"
    hm = re.match(r"^(.+?)\s+(?:kholo|khol|chalao|chalu karo|open karo|dikhao)$", lean)
    if hm:
        target = hm.group(1).strip()
        if target in QUICK_URLS:
            return AgentAction(action=ActionType.OPEN_APP, text=QUICK_URLS[target], label=f"Opening {target.title()}", reason="Instant reflex", provider="reflex", model="local-reflex")
        if target in FAST_APP_TARGETS:
            return AgentAction(action=ActionType.OPEN_APP, text=target, label=f"Opening {target.title()}", reason="Instant reflex", provider="reflex", model="local-reflex")

    if any(p in lean for p in ("minimize screen", "minimize window", "screen chhota karo", "window chhota karo")):
        return AgentAction(action=ActionType.HOTKEY, keys=["win", "down"], label="Minimizing window", reason="Instant reflex: Win+Down", provider="reflex", model="local-reflex")
    if any(p in lean for p in ("maximize screen", "maximize window", "screen bada karo", "window bada karo", "full screen")):
        return AgentAction(action=ActionType.HOTKEY, keys=["win", "up"], label="Maximizing window", reason="Instant reflex: Win+Up", provider="reflex", model="local-reflex")

    simple_hotkeys: list[tuple[tuple[str, ...], list[str], str]] = [
        (("scroll down", "page down", "scroll a bit more", "neeche scroll", "neeche jao", "niche jao", "bajar", "descendre"), ["pagedown"], "Scrolling down"),
        (("scroll up", "page up", "upar scroll", "upar jao", "subir", "monter"), ["pageup"], "Scrolling up"),
        (("scroll to top", "go to top", "top pe jao"), ["home"], "Scrolling to top"),
        (("scroll to bottom", "go to bottom", "neeche end pe jao"), ["end"], "Scrolling to bottom"),
        (("new tab", "open new tab", "naya tab"), ["ctrl", "t"], "Opening new tab"),
        (("close tab", "close this tab", "tab band karo"), ["ctrl", "w"], "Closing tab"),
        (("next tab", "switch tab", "agla tab"), ["ctrl", "tab"], "Next tab"),
        (("previous tab", "prev tab", "pichla tab"), ["ctrl", "shift", "tab"], "Previous tab"),
        (("reopen tab", "reopen closed tab", "restore tab"), ["ctrl", "shift", "t"], "Reopening tab"),
        (("new incognito", "incognito kholo", "private window"), ["ctrl", "shift", "n"], "Incognito window"),
        (("open downloads", "downloads kholo"), ["ctrl", "j"], "Downloads"),
        (("open history", "history kholo"), ["ctrl", "h"], "History"),
        (("fullscreen mode", "toggle fullscreen", "f11"), ["f11"], "Toggle fullscreen"),
        (("go back", "navigate back", "wapas jao", "piche jao", "atrás", "atras", "retour"), ["alt", "left"], "Going back"),
        (("go forward", "aage jao"), ["alt", "right"], "Going forward"),
        (("refresh", "reload page", "reload", "refresh karo", "actualizar"), ["f5"], "Refreshing"),
        (("switch window", "next window", "alt tab", "window badlo"), ["alt", "tab"], "Switching window"),
        (("show desktop", "minimize all", "hide windows"), ["win", "d"], "Showing desktop"),
        (("copy that", "copy", "copy karo", "copiar", "copier"), ["ctrl", "c"], "Copied"),
        (("paste that", "paste", "paste karo", "pegar", "coller"), ["ctrl", "v"], "Pasted"),
        (("cut that", "cut", "cut karo"), ["ctrl", "x"], "Cut"),
        (("undo that", "undo", "undo karo", "deshacer"), ["ctrl", "z"], "Undone"),
        (("redo that", "redo", "redo karo"), ["ctrl", "y"], "Redone"),
        (("save this", "save file", "save", "save karo", "guardar"), ["ctrl", "s"], "Saved"),
        (("select all", "sab select karo"), ["ctrl", "a"], "Selected all"),
        (("zoom in", "bada dekho"), ["ctrl", "="], "Zooming in"),
        (("zoom out", "chhota dekho"), ["ctrl", "-"], "Zooming out"),
        (("close window", "close this window", "band karo"), ["alt", "f4"], "Closing window"),
        (("find", "search page"), ["ctrl", "f"], "Opening Find"),
        (("next video", "agla video"), ["shift", "n"], "Next video"),
    ]
    for phrases, keys, label in simple_hotkeys:
        if lean in phrases or text in phrases:
            return AgentAction(
                action=ActionType.HOTKEY,
                keys=keys,
                label=label,
                reason=f"Instant reflex: {'+'.join(keys)}",
                provider="reflex",
                model="local-reflex",
            )

    single_keys: list[tuple[tuple[str, ...], str, str]] = [
        (("press enter", "hit enter", "enter dabao", "enter"), "enter", "Pressed Enter"),
        (("press escape", "hit escape", "escape dabao", "cancel dialog"), "esc", "Pressed Escape"),
        (("volume up", "increase volume", "awaz badhao", "sound badhao"), "volume_up", "Volume up"),
        (("volume down", "decrease volume", "awaz kam karo", "sound kam karo"), "volume_down", "Volume down"),
        (("mute", "mute audio", "unmute", "awaz band karo", "mute karo"), "volume_mute", "Toggled mute"),
        (("play pause video", "play video", "play the video", "pause video", "pause the video", "resume video", "video roko", "video chalao"), "media_play_pause", "Play/Pause"),
        (("skip forward", "forward 10 seconds", "aage karo", "skip ahead"), "l", "Skipped forward"),
        (("rewind", "go back 10 seconds", "back 10 seconds", "piche karo"), "j", "Rewound 10s"),
        (("toggle captions", "subtitles", "captions on", "captions off"), "c", "Toggled captions"),
    ]
    for phrases, kname, label in single_keys:
        if lean in phrases or text in phrases:
            return AgentAction(
                action=ActionType.KEY,
                key=kname,
                label=label,
                reason=f"Instant reflex: key {kname}",
                provider="reflex",
                model="local-reflex",
            )

    return None
