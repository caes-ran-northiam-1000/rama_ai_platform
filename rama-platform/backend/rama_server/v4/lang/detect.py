"""Heuristic language detection — no external dependencies.

Two complementary signals:

1. **Script detection** — Unicode range census over the text. Scripts that map
   unambiguously to a language family (Hangul -> ko, Kana -> ja, Han -> zh,
   Thai -> th, ...) short-circuit with high confidence.
2. **Stopword scoring** — for space-delimited Latin/Cyrillic/Arabic/Greek/
   Hebrew/Devanagari scripts, count occurrences of per-language function-word
   stopword lists. Thai (no whitespace) uses a substring fallback.

The result is a :class:`LanguageDetection` carrying an ISO-639-1-ish code,
a confidence in ``[0, 1]``, the dominant script, text direction, and the
top runner-up languages for downstream disambiguation.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Unicode script ranges
# ---------------------------------------------------------------------------
# (lo, hi, script_name)
_RANGES: tuple[tuple[int, int, str], ...] = (
    (0x0000, 0x024F, "latin"),      # Basic Latin + Latin-1 + Extended-A/B
    (0x1E00, 0x1EFF, "latin"),      # Latin Extended Additional (diacritics)
    (0x0370, 0x03FF, "greek"),
    (0x0400, 0x04FF, "cyrillic"),
    (0x0530, 0x058F, "armenian"),
    (0x0590, 0x05FF, "hebrew"),
    (0x0600, 0x06FF, "arabic"),     # Arabic
    (0x0750, 0x077F, "arabic"),     # Arabic Supplement
    (0x08A0, 0x08FF, "arabic"),     # Arabic Extended-A
    (0x0900, 0x097F, "devanagari"),
    (0x0E00, 0x0E7F, "thai"),
    (0x10A0, 0x10FF, "georgian"),
    (0x1100, 0x11FF, "hangul_jamo"),
    (0x3040, 0x309F, "hiragana"),
    (0x30A0, 0x30FF, "katakana"),
    (0x3400, 0x4DBF, "han"),
    (0x4E00, 0x9FFF, "han"),
    (0xAC00, 0xD7AF, "hangul"),
    (0xF900, 0xFAFF, "han"),
    (0xFB50, 0xFDFF, "arabic"),     # Arabic Presentation Forms-A
    (0xFE70, 0xFEFF, "arabic"),     # Arabic Presentation Forms-B
)

_WORD_RE = re.compile(r"[\w'-]+", re.UNICODE)

# Letters/punctuation that should not influence script census.
_NEUTRAL_CATEGORIES = {"Mn", "Mc", "Me", "Cf", "Cs"}


def _script_of(ch: str) -> str | None:
    cp = ord(ch)
    for lo, hi, name in _RANGES:
        if lo <= cp <= hi:
            return name
    return None


def _script_census(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in _NEUTRAL_CATEGORIES or cat.startswith("P") or cat.startswith("S"):
            continue
        script = _script_of(ch)
        if script:
            counts[script] = counts.get(script, 0) + 1
    return counts


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _WORD_RE.findall(text)]


# ---------------------------------------------------------------------------
# Stopword tables — compact function-word lists per language.
# ---------------------------------------------------------------------------
# Latin-script languages (top ~15 covered by latin stopwords + cyrillic/ar/...
# handled separately below).
STOPWORDS: dict[str, frozenset[str]] = {
    "en": frozenset(["the", "a", "an", "and", "or", "but", "if", "then", "else", "when", "at", "by", "for", "with", "about", "against", "between", "into", "through", "during", "before", "after", "above", "below", "to", "from", "up", "down", "in", "out", "on", "off", "over", "under", "again", "further", "once", "here", "there", "all", "any", "both", "each", "few", "more", "most", "other", "some", "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very", "can", "will", "just", "should", "now", "is", "are", "was", "were", "be", "been", "being", "have", "has", "had", "having", "do", "does", "did", "doing", "would", "could", "ought", "i", "you", "he", "she", "it", "we", "they", "them", "his", "her", "its", "our", "their", "this", "that", "these", "those", "am", "as", "of"]),
    "es": frozenset(["el", "la", "los", "las", "un", "una", "unos", "unas", "y", "o", "pero", "si", "entonces", "cuando", "a", "con", "sin", "sobre", "entre", "hacia", "durante", "antes", "despues", "arriba", "abajo", "para", "por", "de", "del", "en", "con", "fuera", "dentro", "es", "son", "fue", "eran", "ser", "estar", "sido", "siendo", "hay", "tiene", "tienen", "he", "has", "ha", "hemos", "han", "hacer", "hecho", "puede", "pueden", "deberia", "como", "muy", "mas", "menos", "ya", "no", "si", "sino", "este", "esta", "estos", "estas", "eso", "esa", "ese", "aquel"]),
    "fr": frozenset(["le", "la", "les", "un", "une", "des", "et", "ou", "mais", "si", "alors", "quand", "a", "avec", "sans", "sur", "entre", "vers", "pendant", "avant", "apres", "au", "dessus", "dessous", "pour", "par", "de", "du", "en", "dans", "hors", "est", "sont", "etre", "ete", "etant", "avoir", "a", "eu", "avons", "ont", "faire", "fait", "peut", "peuvent", "devrait", "comme", "tres", "plus", "moins", "deja", "ne", "pas", "oui", "ce", "cette", "ces", "cela", "celui", "celle", "ceux", "celles", "je", "tu", "il", "elle", "nous", "vous", "ils", "elles", "on"]),
    "de": frozenset(["der", "die", "das", "den", "dem", "ein", "eine", "einen", "einem", "einer", "und", "oder", "aber", "wenn", "dann", "als", "bei", "mit", "ohne", "uber", "unter", "zwischen", "durch", "wahrend", "vor", "nach", "uber", "hinaus", "ist", "sind", "war", "waren", "sein", "gewesen", "haben", "hat", "hatte", "konnen", "muss", "sollte", "wie", "sehr", "mehr", "weniger", "schon", "nicht", "kein", "ja", "dieser", "diese", "dieses", "jener", "jene", "jenes", "ich", "du", "er", "sie", "es", "wir", "ihr", "sie", "und", "auch", "nur", "noch"]),
    "pt": frozenset(["o", "a", "os", "as", "um", "uma", "uns", "umas", "e", "ou", "mas", "se", "entao", "quando", "a", "com", "sem", "sobre", "entre", "para", "por", "de", "do", "da", "em", "no", "na", "fora", "dentro", "e", "sao", "foi", "eram", "ser", "estar", "sido", "sendo", "ha", "tem", "tem", "feito", "pode", "podem", "deveria", "como", "muito", "mais", "menos", "ja", "nao", "este", "esta", "estes", "estas", "isso", "esse", "essa", "aquele", "eu", "voce", "ele", "ela", "nos", "voces", "eles", "elas", "seu", "sua", "seus", "suas", "meu", "minha"]),
    "it": frozenset(["il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "e", "o", "ma", "se", "quando", "a", "con", "senza", "su", "tra", "fra", "per", "di", "del", "della", "in", "su", "giu", "sopra", "sotto", "e", "sono", "era", "erano", "essere", "stato", "avendo", "avere", "ha", "hanno", "fatto", "puo", "possono", "dovrebbe", "come", "molto", "piu", "meno", "gia", "non", "si", "questo", "questa", "questi", "queste", "quello", "quella", "quelli", "quelle", "io", "tu", "lui", "lei", "noi", "voi", "loro", "suo", "sua", "suoi", "sue", "mio", "mia", "miei", "mie"]),
    "nl": frozenset(["de", "het", "een", "en", "of", "maar", "als", "dan", "bij", "met", "zonder", "over", "onder", "tussen", "door", "tijdens", "voor", "na", "boven", "onder", "is", "zijn", "was", "waren", "zijn", "geweest", "hebben", "heeft", "hadden", "kunnen", "moet", "zou", "hoe", "zeer", "meer", "minder", "al", "niet", "geen", "ja", "deze", "dit", "dat", "diegene", "ik", "jij", "hij", "zij", "het", "wij", "jullie", "zij", "en", "ook", "maar", "nog", "wel", "er", "hier", "daar", "waar", "wanneer", "wat", "wie", "hoe", "waarom"]),
    "pl": frozenset(["i", "w", "lub", "ale", "jesli", "gdy", "z", "bez", "nad", "pod", "miedzy", "przez", "podczas", "przed", "po", "w", "gore", "w", "dol", "jest", "sa", "byl", "bylaby", "byc", "mial", "miala", "miec", "moga", "mogl", "powinien", "powinno", "jak", "bardzo", "wiecej", "mniej", "juz", "nie", "tak", "ten", "ta", "to", "te", "tamten", "tamta", "tamto", "my", "wy", "oni", "one", "pan", "pani", "panstwo", "ja", "ty", "on", "ona", "my", "wasz", "ich", "jego", "jej", "nasz", "wasz", "sie", "sie", "ze", "ze"]),
    "sv": frozenset(["och", "eller", "men", "om", "nar", "med", "utan", "over", "under", "mellan", "genom", "under", "fore", "efter", "ovanfor", "nedanfor", "ar", "var", "varit", "vara", "ha", "har", "hade", "kunna", "kan", "borde", "hur", "mycket", "mer", "mindre", "redan", "inte", "ingen", "ja", "den", "det", "dessa", "den", "har", "dessa", "vi", "ni", "de", "han", "hon", "jag", "du", "er", "ett", "till", "av", "pa", "i", "om", "av", "som", "for", "med", "till", "jag", "man"]),
    "tr": frozenset(["ve", "veya", "ama", "eger", "ne", "zaman", "ile", "olmadan", "uzer", "alt", "arasinda", "boyunca", "once", "sonra", "yukarida", "asagida", "icin", "-den", "-dan", "-in", "-in", "-un", "-un", "-nun", "-nun", "var", "idi", "olmak", "olmak", "var", "olmak", "olabilir", "lazim", "nasil", "cok", "daha", "az", "zaten", "hayir", "bu", "su", "o", "benim", "sen", "onun", "biz", "sizin", "onlar", "benim", "onun", "biz", "sizin", "onlar"]),
    "vi": frozenset(["va", "hoac", "nhung", "neu", "khi", "voi", "khong", "tren", "duoi", "giua", "qua", "trong", "truoc", "sau", "tren", "duoi", "la", "la", "co", "la", "duoc", "co", "the", "phai", "rat", "nhieu", "hon", "it", "da", "khong", "co", "phai", "day", "do", "kia", "nay", "kia", "toi", "ban", "anh", "chi", "no", "chung", "toi", "cac", "mot", "hai", "ba", "bon", "nam", "sau", "bay", "tam", "chin", "muoi"]),
    "id": frozenset(["dan", "atau", "tetapi", "jika", "ketika", "dengan", "tanpa", "di", "atas", "bawah", "antara", "selama", "sebelum", "sesudah", "ke", "dari", "pada", "adalah", "adalah", "ada", "adalah", "ada", "menjadi", "telah", "bisa", "dapat", "harus", "seberapa", "sangat", "lebih", "kurang", "sudah", "tidak", "ya", "ini", "itu", "dia", "kami", "kita", "mereka", "saya", "anda", "dia", "untuk", "dari", "pada", "dalam", "luar"]),
    "cs": frozenset(["a", "i", "nebo", "ale", "jestli", "kdyz", "s", "bez", "nad", "pod", "mezi", "behem", "pred", "po", "nahoru", "dolu", "je", "jsou", "byl", "byval", "byt", "mit", "mel", "muz", "byl", "by", "mel", "jak", "velmi", "vice", "menez", "jiz", "ne", "ano", "tento", "tato", "toto", "tamten", "tamta", "tamto", "my", "vy", "oni", "ja", "ty", "on", "ona", "ono", "jeho", "jeji", "nas", "vas", "si", "ze"]),
    "ro": frozenset(["si", "sau", "dar", "daca", "cand", "cu", "fara", "peste", "sub", "intre", "in", "timpul", "inainte", "dupa", "deasupra", "dedesubt", "este", "sunt", "era", "erau", "fiind", "a", "avea", "are", "au", "putea", "ar", "trebui", "cum", "foarte", "mai", "putin", "deja", "nu", "da", "aceasta", "acesta", "acesta", "acele", "eu", "tu", "el", "ea", "noi", "voi", "ei", "ea", "al", "meu", "a", "ta", "al", "sau", "mea", "ta", "sa"]),
    "hu": frozenset(["es", "vagy", "de", "ha", "amikor", "-val", "-vel", "-nal", "-nel", "felett", "alatt", "kozott", "under", "soran", "elott", "utan", "fent", "lent", "van", "volt", "lenni", "voltak", "lehet", "tudhatna", "kellene", "hogyan", "nagyon", "tobb", "kevesebb", "mar", "nem", "igen", "ez", "az", "ezek", "azok", "en", "te", "o", "mi", "ti", "ok", "az", "o", "azok", "en", "az", "ennek", "ennek", "nekem", "neked", "neki", "nekunk", "nektek", "nekik"]),
    # Non-Latin scripts with whitespace tokenization.
    "ru": frozenset(["и", "в", "во", "не", "что", "он", "на", "я", "с", "со", "как", "а", "то", "все", "она", "так", "его", "но", "да", "ты", "к", "у", "же", "вы", "за", "бы", "по", "только", "ее", "мне", "было", "вот", "от", "меня", "еще", "нет", "о", "из", "ему", "теперь", "когда", "даже", "ну", "вдруг", "ли", "если", "уже", "или", "ни", "быть", "был", "него", "до", "вас", "нибудь", "опять", "уж", "вам", "ведь", "там", "потом", "себя", "ничего", "ей", "может", "они", "тут", "где", "есть", "надо", "ней", "для", "мы", "тебя", "их", "чем", "была", "сам", "чтоб", "без", "будто", "чего", "раз", "тоже", "себе", "под", "будет", "ж", "тогда", "кто", "этот", "того", "потому", "этого", "какой", "совсем", "ним", "здесь", "этом", "один", "почти", "мой", "тем", "чтобы", "нее", "сейчас", "были", "куда", "зачем", "всех", "никогда", "можно", "при", "наконец", "два", "об", "другой", "хоть", "после", "над", "больше", "тот", "через", "эти", "нас", "про", "всего", "них", "какая", "много", "разве", "три", "эту", "моя", "впрочем", "хорошо", "свою", "этой", "перед", "иногда", "лучше", "чуть", "том", "нельзя", "такой", "им", "более", "всегда", "конечно", "всю", "между", "когда", "так", "там", "должны", "который", "мой", "самого", "ей", "зато", "этого", "давай", "говорю", "этого", "мой", "этой", "самого", "эту", "во", "всех", "для", "этого", "ни", "раз", "я", "бы"]),
    "uk": frozenset(["і", "в", "у", "не", "що", "він", "на", "я", "з", "зі", "як", "а", "то", "все", "вона", "так", "його", "але", "так", "ви", "за", "би", "по", "тільки", "її", "мені", "було", "ось", "від", "мене", "ще", "ні", "про", "в", "з", "йому", "тепер", "коли", "навіть", "ну", "раптом", "чи", "якщо", "вже", "або", "ні", "бути", "був", "нього", "до", "вас", "нібудь", "знову", "ж", "вам", "адже", "там", "потім", "себе", "нічого", "їй", "може", "вони", "тут", "де", "є", "треба", "неї", "для", "ми", "тебе", "їх", "чим", "була", "сам", "щоб", "без", "ніби", "чого", "раз", "теж", "собі", "під", "буде", "ж", "тоді", "хто", "цей", "того", "який", "зовсім", "ним", "тут", "цьому", "один", "майже", "мій", "тим", "щоб", "неї", "зараз", "були", "куди", "навіщо", "всіх", "ніколи", "можна", "при", "нарешті", "два", "об", "інший", "хоч", "після", "над", "більше", "той", "через", "ці", "нас", "про", "всього", "них", "яка", "багато", "хіба", "три", "цю", "моя", "втім", "добре", "свою", "цієї", "перед", "іноді", "краще", "трохи", "тому", "не", "можна", "такий", "їм", "більш", "завжди", "звісно", "всю", "між", "коли", "там", "повинні", "який", "мій", "самого", "їй", "зате", "цього", "давай", "кажу", "цього", "мій", "цієї", "самого", "цю", "у", "всіх", "для", "цього", "ні", "раз", "я", "би"]),
    "el": frozenset(["και", "η", "το", "τα", "οι", "των", "με", "χωρις", "σε", "για", "απο", "κατα", "κατα", "την", "τον", "την", "ειναι", "ηταν", "ειναι", "εχει", "ειχε", "μπορω", "μπορει", "πρεπει", "πως", "πολυ", "περισσοτερο", "λιγοτερο", "ηδη", "οχι", "να", "αυτο", "αυτοι", "αυτα", "εγω", "εσυ", "αυτος", "αυτη", "αυτο", "εμεις", "εσεις", "αυτοι", "αυτες", "μου", "σου", "του", "της", "μας", "σας", "τους"]),
    "he": frozenset(["ו", "או", "אבל", "אם", "כאשר", "עם", "בלי", "על", "מתחת", "בין", "דרך", "לפני", "אחרי", "מעל", "מתחת", "הוא", "היא", "הם", "הן", "זה", "זו", "אלה", "אני", "אתה", "הוא", "היא", "אנחנו", "אתם", "הן", "שלו", "שלה", "שלהם", "שלי", "שלך", "שלי", "שלי", "אתה", "לא", "כן", "גם", "רק", "עוד", "כבר", "אז", "לכן", "כי", "מה", "מי", "איפה", "מתי", "איך", "למה"]),
    "ar": frozenset(["و", "او", "لكن", "اذا", "عندما", "مع", "بدون", "على", "تحت", "بين", "عبر", "قبل", "بعد", "فوق", "الاسفل", "هو", "هي", "هم", "هن", "هذا", "هذه", "ذلك", "تلك", "انا", "انت", "هو", "هي", "نحن", "انتم", "هم", "له", "لها", "لهم", "لي", "لك", "لنا", "لكم", "لهم", "لا", "نعم", "ايضا", "فقط", "بعد", "الان", "ثم", "لذلك", "لان", "ماذا", "من", "اين", "متى", "كيف", "لماذا"]),
    "hi": frozenset(["और", "या", "लेकिन", "यदि", "जब", "के", "साथ", "बिना", "पर", "में", "से", "के", "लिए", "द्वारा", "पहले", "बाद", "ऊपर", "नीचे", "है", "था", "थी", "थे", "होना", "होना", "है", "होना", "सकता", "सकता", "चाहिए", "कितना", "ज़्यादा", "कम", "पहले", "ही", "नहीं", "हाँ", "यह", "वह", "ये", "वे", "मैं", "तुम", "वह", "यह", "हम", "आप", "वे", "उसका", "उसकी", "उसका", "मेरा", "मेरा", "हमारा", "आपका", "आपका", "उनका", "उनका", "नहीं", "भी", "तो", "ही", "भी", "में", "से", "को", "ने", "पर"]),
    # Thai has no whitespace tokenization — handled via substring probe.
    "th": frozenset(["และ", "หรือ", "แต่", "ถ้า", "เมื่อ", "กับ", "โดย", "ไม่มี", "บน", "ใต้", "ระหว่าง", "ผ่าน", "ก่อน", "หลัง", "เหนือ", "ใต้", "คือ", "เป็น", "มี", "เป็นได้", "สามารถ", "ควร", "มาก", "กว่า", "น้อย", "แล้ว", "ไม่", "ใช่", "นี้", "นั้น", "ฉัน", "คุณ", "เขา", "เรา", "พวกเขา", "ของ", "ฉัน", "ของคุณ", "ของเขา", "ของเรา", "ใน", "จาก", "ไป", "มา", "ได้", "ไม่ได้", "แล้วก็"]),
}

# Language -> candidate scripts (when stopword score is ambiguous).
_LANG_SCRIPTS: dict[str, str] = {
    "en": "latin", "es": "latin", "fr": "latin", "de": "latin",
    "pt": "latin", "it": "latin", "nl": "latin", "pl": "latin",
    "sv": "latin", "tr": "latin", "vi": "latin", "id": "latin",
    "cs": "latin", "ro": "latin", "hu": "latin",
    "ru": "cyrillic", "uk": "cyrillic",
    "el": "greek", "he": "hebrew", "ar": "arabic", "hi": "devanagari",
    "th": "thai",
}

# Direct script -> language mapping (high confidence, no stopwords needed).
_SCRIPT_DIRECT: dict[str, str] = {
    "hangul": "ko",
    "hangul_jamo": "ko",
    "hiragana": "ja",
    "katakana": "ja",
    "thai": "th",
    "devanagari": "hi",
    "hebrew": "he",
    "armenian": "hy",
    "georgian": "ka",
}

# CJK detection: Han ideographs alone default to zh; Han+Kana -> ja;
# Han+Hangul is rare but treated as zh (ko uses Hangul primarily).
def _resolve_script(census: dict[str, int]) -> tuple[str | None, str]:
    """Return (script, language_hint)."""
    if not census:
        return None, ""
    dominant = max(census, key=census.get)
    total = sum(census.values())
    # CJK combos first.
    if census.get("han", 0) and (census.get("hiragana", 0)
                                 or census.get("katakana", 0)):
        return "cjk", "ja"
    if census.get("han", 0) and census.get("hangul", 0) == 0 \
            and dominant == "han":
        return "han", "zh"
    if dominant == "han":
        return "han", "zh"
    return dominant, _SCRIPT_DIRECT.get(dominant, "")


def _score_stopwords(text: str) -> dict[str, int]:
    """Raw hit counts per language."""
    tokens = _tokens(text)
    scores: dict[str, int] = {}
    token_set = set(tokens)
    for lang, words in STOPWORDS.items():
        if lang == "th":
            # Thai: substring probe over the raw text for function words.
            hits = sum(1 for w in words if w and w in text)
            if hits:
                scores[lang] = hits
            continue
        hits = sum(1 for t in tokens if t in words)
        if hits:
            scores[lang] = hits
    # Normalize by token count so short texts aren't over-penalized.
    n = max(1, len(tokens))
    return {k: v / n for k, v in scores.items()}


def _confidence(top: float, second: float, hits: int,
                method: str) -> float:
    if method == "script":
        base = 0.55
    elif method == "script+stopwords":
        base = 0.62
    else:
        base = 0.45
    if second <= 0:
        margin = 1.0
    else:
        margin = (top - second) / max(top, 1e-9)
    conf = base + 0.30 * min(1.0, margin) + min(0.08, 0.01 * hits)
    return round(min(0.98, conf), 3)


@dataclass
class LanguageDetection:
    """Result of :func:`detect_language`."""

    code: str                      # ISO-639-1-ish; "und" when undetermined
    confidence: float              # 0..1
    script: str = ""               # dominant script name (latin, han, ...)
    direction: str = "ltr"         # "ltr" | "rtl" | "mixed"
    method: str = "fallback"       # script | script+stopwords | stopwords | fallback
    alternatives: dict[str, float] = field(default_factory=dict)

    @property
    def is_rtl(self) -> bool:
        return self.direction in {"rtl", "mixed"}

    @property
    def is_cjk(self) -> bool:
        return self.script in {"han", "cjk"} or self.code in {"zh", "ja", "ko"}

    @property
    def known(self) -> bool:
        return self.code != "und"


_RTL_RANGES = (
    (0x0590, 0x05FF), (0x0600, 0x06FF), (0x0750, 0x077F),
    (0x08A0, 0x08FF), (0xFB1D, 0xFDFF), (0xFE70, 0xFEFF), (0x10800, 0x10FFF),
)


def _direction(text: str) -> str:
    rtl = ltr = 0
    for ch in text:
        cp = ord(ch)
        if any(lo <= cp <= hi for lo, hi in _RTL_RANGES):
            rtl += 1
        elif unicodedata.category(ch).startswith("L"):
            ltr += 1
    if rtl and ltr:
        return "mixed"
    if rtl:
        return "rtl"
    return "ltr"


def detect_language(text: str) -> LanguageDetection:
    """Detect the dominant language of ``text``.

    Returns a :class:`LanguageDetection`; ``code == "und"`` with low
    confidence when no signal is present (empty/emoji-only input).
    """
    text = (text or "").strip()
    direction = _direction(text)
    if not text or not any(unicodedata.category(c).startswith("L")
                           for c in text):
        return LanguageDetection(code="und", confidence=0.0,
                                 direction=direction, method="fallback")

    census = _script_census(text)
    script, script_hint = _resolve_script(census)

    # Non-Latin/cyrillic scripts that map directly to a language.
    if script_hint and script not in {"latin", "cyrillic"}:
        return LanguageDetection(
            code=script_hint, confidence=0.9, script=script,
            direction=direction, method="script")

    # Han-only -> zh.
    if script == "han" and script_hint == "zh":
        return LanguageDetection(code="zh", confidence=0.85, script="han",
                                 direction=direction, method="script")

    # Stopword scoring for space-delimited scripts.
    if script in {"latin", "cyrillic", "greek", "hebrew", "arabic",
                  "devanagari", "thai"} or script is None:
        scores = _score_stopwords(text)
        if scores:
            ranked = sorted(scores.items(), key=lambda kv: kv[1],
                            reverse=True)
            top_code, top = ranked[0]
            second = ranked[1][1] if len(ranked) > 1 else 0.0
            # Restrict candidates to the detected script when known.
            if script and _LANG_SCRIPTS.get(top_code) != script:
                compatible = [(c, s) for c, s in ranked
                              if _LANG_SCRIPTS.get(c) == script]
                if compatible:
                    top_code, top = compatible[0]
                    second = compatible[1][1] if len(compatible) > 1 else 0.0
            hits = int(round(top * max(1, len(_tokens(text)))))
            alts = {c: round(s, 4) for c, s in ranked[1:4]}
            conf = _confidence(top, second, hits, "stopwords")
            method = "script+stopwords" if script else "stopwords"
            return LanguageDetection(
                code=top_code, confidence=conf, script=script or "latin",
                direction=direction, method=method, alternatives=alts)

    # Script known but no stopword signal (e.g. short latin/cyrillic text).
    if script == "cyrillic":
        return LanguageDetection(code="ru", confidence=0.55, script=script,
                                 direction=direction, method="script")
    if script == "greek":
        return LanguageDetection(code="el", confidence=0.55, script=script,
                                 direction=direction, method="script")
    if script == "arabic":
        return LanguageDetection(code="ar", confidence=0.55, script=script,
                                 direction=direction, method="script")
    if script == "latin":
        return LanguageDetection(code="en", confidence=0.25, script=script,
                                 direction=direction, method="fallback",
                                 alternatives={})
    if script == "devanagari":
        return LanguageDetection(code="hi", confidence=0.6, script=script,
                                 direction=direction, method="script")
    if script == "thai":
        return LanguageDetection(code="th", confidence=0.6, script=script,
                                 direction=direction, method="script")

    return LanguageDetection(code="und", confidence=0.1, script=script or "",
                             direction=direction, method="fallback")
