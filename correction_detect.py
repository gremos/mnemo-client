"""Is a user prompt a correction of Claude's last move? Used by track-correction.py.

English phrasings, Greek ones (engineers wrote 94% of their judge-labelled corrections in Greek,
audit 2026-10-14), and English typed with the keyboard left on the Greek layout ("νο τηατ'σ ωρονγ").
Greek is matched without accents and with final sigma folded, since prompts are typed both ways.
"""
from __future__ import annotations

import json
import re
import unicodedata

_FP_PATTERNS = [
    r"\bno\s+(problem|worries|issue|big deal|way)\b",
    r"\bno\s+need\b",
    r"that'?s\s+(fine|great|good|perfect|ok|okay|correct|right|exactly)\b",
    r"\bdon'?t\s+(worry|bother|hesitate|mind|sweat)\b",
    r"\b(never ?mind|no need to)\b",
]

_CORRECTION_PATTERNS = [
    r"^\s*no[.!,]?\s*$",
    r"\b(no|nope)[,.!]?\s+(that|this|you|don'?t|please|stop|more|again)\b",
    r"\bdon'?t\s+(do|say|use|write|add|include|create|make|change|remove|delete|run|call)\b",
    r"\bstop\s+(doing|using|adding|writing|saying|that|it|this)\b",
    r"\b(wrong|incorrect|that'?s not right|not correct)\b",
    r"\b(undo|revert|rollback|roll back)\b",
    r"\bthat'?s\s+(not|wrong)\b",
    r"\bactually[,\s]+(no|don'?t|use|do|instead)\b",
    r"\bi\s+(said|meant|asked for|told you|wanted)\b",
    r"\bplease\s+(stop|don'?t)\b",
    # Missed phrasings from session history
    r"\bwait[,.]?\s*(no|actually|that|hold on)\b",
    r"\bno[,.]?\s+actually\b",
    r"\bnot\s+quite\b",
    r"\b(you\s+)?(missed|forgot|skipped)\s+(the|that|this|a|to)\b",
    r"\bthat\s+(doesn'?t|didn'?t|won'?t)\s+work\b",
    r"\bthat'?s\s+(not\s+what\s+i|incomplete|not\s+right)\b",
    r"\bthat'?s\s+not\s+what\s+i\s+(meant|asked|wanted|said)\b",
]

# Feedback on writing: style, tone, register (101 2026-10-14: "they doesn reflect the communication style").
# Checked on the typed text only: on Greek-layout text they matched 2 non-corrections (eval 2026-10-18).
_STYLE_PATTERNS = [
    r"\b(doesn'?t|doesn|don'?t|didn'?t|does\s+not|do\s+not)\s+(reflect|match|fit|follow|sound\s+like|read\s+like)\s+"
    r"(the\s+|our\s+|a\s+)?(\w+\s+)?(style|tone|register|voice|communication|greek|native)\b",
    r"\b(wrong|not\s+the\s+right|not\s+the\s+correct|not\s+a\s+good)\s+(tone|style|register|wording)\b",
    r"\breads?\s+(translated|unnatural|weak|like\s+a\s+translation)\b",
]

# Greek, matched on _fold(text): lower case, accents stripped, ς -> σ.
_GR_FP_PATTERNS = [
    r"\bδεν\s+(πειραζ|εχει\s+σημασια)",
    r"\bοχι\s+(απαραιτητα|ακομα|ακομη)\b",
    r"\b(κανενα|κανεναν)\s+προβλημα\b",
]

# A bare "οχι" (an answer to a question) and "δεν δουλευει" (a fault report) were tried and dropped: on the
# judge-labelled pool (~/.mnemo-eval, 2026-10-14) each matched 0 corrections and 2 other prompts.
_GR_CORRECTION_PATTERNS = [
    r"\bοχι[,.!]?\s+(αυτο|αυτα|ετσι|δεν|μην|μη|ξανα|παλι|εγω|σου|θελω|ειπα|το|τα|λαθοσ)\b",
    r"\bλαθοσ\b|\bλαθη\b|\bλανθασμεν",
    r"\bδεν\s+(ειναι|ηταν)\s+(σωστ|αυτο|αυτα|ετσι|κατανοητ)",
    r"\bδεν\s+(εκανεσ|ζητησα|ειπα)\b",
    r"(?<!\bνα\s)\bμην?\s+(το|τα|τον|την|τουσ|κανεισ|βαζεισ|γραφεισ|σβησεισ|σβηνεισ|αλλαξεισ|αλλαζεισ|"
    r"τρεξεισ|τρεχεισ|χρησιμοποιεισ|προσθετεισ|πειραξεισ|πειραζεισ|ξανα)\b",
    r"\bσταματ(α|ησε|ηστε)\b",
    r"\b(αναιρεσε|αναιρεστε|επαναφερε|γυρνα\s+πισω|γυρισε\s+πισω)\b",
    r"\b(σου|σασ)\s+(ειπα|εγραψα|ζητησα)\b",
    r"\b(εννοουσα|ζητησα)\b",
    r"\b(ακομα|ακομη)\s+δεν\b",
    r"\b(ξεχασεσ|παρελειψεσ|εχασεσ)\b",
    r"\bπαλι\s+(το\s+ιδιο|λαθοσ|δεν)\b",
    # Writing critique: «δεν ακούγεται / δεν ταιριάζει / δεν αποδίδει», «μεταφρασμένο».
    r"\bδεν\s+(ακουγεται|ταιριαζ|αντικατοπτριζ|αποδιδ|στεκ)",
    r"\bμεταφρασμεν|\bσαν\s+μεταφραση\b",
]

# Greek keyboard layout -> the Latin key under each letter.
_LAYOUT = str.maketrans(";ςερτυθιοπασδφγηξκλζχψωβνμ", "qwertyuiopasdfghjklzxcvbnm")
_GREEK = re.compile(r"[\u0370-\u03ff]")


def _fold(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").replace("ς", "σ")


def _english(text: str) -> bool:
    if any(re.search(p, text) for p in _FP_PATTERNS):
        return False
    return any(re.search(p, text) for p in _CORRECTION_PATTERNS)


def is_correction(text: str) -> bool:
    text = text.strip().lower()[:500]
    if _english(text) or any(re.search(p, text) for p in _STYLE_PATTERNS):
        return True
    if not _GREEK.search(text):
        return False
    folded = _fold(text)
    if not any(re.search(p, folded) for p in _GR_FP_PATTERNS) and \
            any(re.search(p, folded) for p in _GR_CORRECTION_PATTERNS):
        return True
    # English typed on the Greek layout carries no accents; real Greek nearly always does.
    accentless = unicodedata.normalize("NFD", text) == text
    return accentless and _english(text.translate(_LAYOUT))


_INTERRUPT = "[Request interrupted by user"


def after_interrupt(transcript_path: str, prompt: str, tail_bytes: int = 262144) -> bool:
    """Was the turn before this prompt interrupted by the user? Judge-labelled sessions (2026-12-05): the prompt after
    an interrupt was a correction 30% of the time on 101 (36/120) vs 8% otherwise; the word patterns caught 1 of 36.
    Reads only the transcript's tail (256 KB: api-request records can follow the marker); False on any error.
    A slash command (/compact, /model) after an interrupt is not a correction."""
    try:
        return not prompt.lstrip().startswith("/") and _after_interrupt(transcript_path, prompt, tail_bytes)
    except Exception:
        return False


def _after_interrupt(transcript_path: str, prompt: str, tail_bytes: int) -> bool:
    try:
        with open(transcript_path, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - tail_bytes))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except (OSError, TypeError):
        return False
    for line in reversed(lines):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict) or rec.get("type") not in ("user", "assistant"):
            continue
        if rec["type"] == "assistant":
            return False                       # Claude answered after the last user turn: nothing was interrupted
        content = (rec.get("message") or {}).get("content")
        if isinstance(content, str):
            if content.strip() == prompt.strip() or rec.get("isMeta") or content.lstrip().startswith("<"):
                continue                       # this prompt itself, or a meta / command / queued-notice record
            return False
        if isinstance(content, list):
            texts = [b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"]
            if any(t.startswith(_INTERRUPT) for t in texts):
                return True
            if texts:
                return False
            # tool_result only: keep looking back
    return False
