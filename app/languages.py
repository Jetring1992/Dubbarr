"""Languages Dubbarr can require.

Each entry: canonical ISO 639-2 code -> name, aliases (what Sonarr/Radarr/ffprobe/Whisper may report),
the Whisper code, and the words release names use for that language. Release words can be
overridden per language in Settings → Detection → Advanced.
"""
import re

from . import settings

LANGS = {
    "eng": ("English", ["en", "english", "en-us", "en-gb"], "en",
            r"eng(lish)?([ ._-]?dub(bed)?)?|dubbed|en\+ja|ja\+en"),
    "jpn": ("Japanese", ["ja", "japanese", "jp"], "ja", r"jpn|japanese|jap|raw"),
    "spa": ("Spanish", ["es", "spanish", "español", "espanol", "spanish (latino)", "es-419", "es-mx", "es-es", "esp"], "es",
            r"spa(nish)?|esp(a[nñ]ol)?|latino|lat|castellano|cast"),
    "por": ("Portuguese", ["pt", "portuguese", "pt-br", "pt-pt", "portuguese (brazil)", "português", "portugues"], "pt",
            r"por(tuguese)?|pt[ ._-]?br|dublado|portugu[eê]s"),
    "fre": ("French", ["fr", "fra", "french", "français", "francais", "fr-ca", "fr-fr"], "fr",
            r"fre(nch)?|fra|vff?|vfq|vf2|truefrench|fran[cç]ais"),
    "ger": ("German", ["de", "deu", "german", "deutsch"], "de", r"ger(man)?|deu(tsch)?"),
    "ita": ("Italian", ["it", "italian", "italiano"], "it", r"ita(lian(o)?)?"),
    "kor": ("Korean", ["ko", "korean"], "ko", r"kor(ean)?"),
    "chi": ("Chinese", ["zh", "zho", "chinese", "mandarin", "cantonese", "zh-cn", "zh-tw", "cmn", "yue"], "zh",
            r"chi(nese)?|chs|cht|mandarin|cantonese"),
    "rus": ("Russian", ["ru", "russian"], "ru", r"rus(sian)?"),
    "hin": ("Hindi", ["hi", "hindi"], "hi", r"hin(di)?"),
    "ara": ("Arabic", ["ar", "arabic"], "ar", r"ara(bic)?"),
    "pol": ("Polish", ["pl", "polish", "polski"], "pl", r"pol(ish|ski)?|pl"),
    "dut": ("Dutch", ["nl", "nld", "dutch", "nederlands", "flemish"], "nl", r"dut(ch)?|nl|nld"),
    "tur": ("Turkish", ["tr", "turkish", "türkçe"], "tr", r"tur(kish)?"),
    "swe": ("Swedish", ["sv", "swedish", "svenska"], "sv", r"swe(dish)?|sv"),
    "nor": ("Norwegian", ["no", "nb", "nn", "nob", "nno", "norwegian", "norsk"], "no", r"nor(wegian)?|norsk"),
    "dan": ("Danish", ["da", "danish", "dansk"], "da", r"dan(ish)?|dansk"),
    "fin": ("Finnish", ["fi", "finnish", "suomi"], "fi", r"fin(nish)?"),
    "tha": ("Thai", ["th", "thai"], "th", r"tha(i)?"),
    "vie": ("Vietnamese", ["vi", "vietnamese"], "vi", r"vie(tnamese)?"),
    "ind": ("Indonesian", ["id", "indonesian"], "id", r"ind(onesian)?"),
    "heb": ("Hebrew", ["he", "iw", "hebrew"], "he", r"heb(rew)?"),
    "ukr": ("Ukrainian", ["uk", "ukrainian"], "uk", r"ukr(ainian)?"),
    "cze": ("Czech", ["cs", "ces", "czech"], "cs", r"cze(ch)?|cz"),
    "hun": ("Hungarian", ["hu", "hungarian", "magyar"], "hu", r"hun(garian)?"),
    "gre": ("Greek", ["el", "ell", "greek"], "el", r"gre(ek)?"),
    "rum": ("Romanian", ["ro", "ron", "romanian"], "ro", r"rum|ron|romanian"),
    "tam": ("Tamil", ["ta", "tamil"], "ta", r"tam(il)?"),
    "tel": ("Telugu", ["te", "telugu"], "te", r"tel(ugu)?"),
    "fil": ("Filipino", ["tl", "tgl", "tagalog", "filipino"], "tl", r"fil(ipino)?|tagalog"),
}

# Generic multi-language words: a candidate for ANY wanted language, ranked below an explicit match.
# The file is verified after download, so a lying "Dual Audio" just gets blocklisted.
MULTI_RX = r"dual(?:[ ._-]?audio)?|multi(?![ ._-]?subs?(?![a-z0-9]))(?:[ ._-]?(?:audio|lang))?"

# Ranking for replacement candidates (explicit language words beat these):
DUAL_RX = re.compile(r"(?i)(?<![a-z0-9])dual(?:[ ._-]?audio)?(?![a-z0-9])")  # "Dual Audio", "Dual-Audio", plain "DUAL"
MULTI_ONLY_RX = re.compile(r"(?i)(?<![a-z0-9])multi(?![ ._-]?subs?(?![a-z0-9]))(?:[ ._-]?(?:audio|lang))?(?![a-z0-9])")
# French scene "MULTi" usually means French + the original language, not English
FRENCH_MARK_RX = re.compile(r"(?i)(?<![a-z0-9])(vff|vf2|vfq|vfi|vf|truefrench|french)(?![a-z0-9])")
FRENCH_GROUPS = {"fw", "fr3nch", "slay3r", "kaf", "frenchdub", "ustv", "eaulive", "tfa", "neostark", "nsp", "picard", "brn"}

_ALIAS = {}
for _code, (_name, _aliases, _w, _rx) in LANGS.items():
    for a in [_code, _name.lower(), _w] + _aliases:
        _ALIAS.setdefault(a.lower(), _code)
UNKNOWN = {"", "und", "unknown", "undetermined", "undefined", "undef", "unknown language", "zxx", "mis", "?", "mul",
           "none", "n/a", "na", "null", "default", "original", "qaa", "audio", "track", "stereo", "mono"}


def canonical(code):
    """Any reported code/name -> canonical 3-letter code, or '' when it doesn't name a language.
    "undefined", "English (US)", "en-US", "eng_us" are all handled; an unlisted real ISO code (e.g. "tha") is kept."""
    c = (code or "").strip().lower()
    if c in UNKNOWN:
        return ""
    if c in _ALIAS:
        return _ALIAS[c]
    head = re.split(r"[-_ (/.,]", c, maxsplit=1)[0]  # region/variant suffixes: en-us, eng (us), english_uk
    if head in UNKNOWN:
        return ""
    if head in _ALIAS:
        return _ALIAS[head]
    if re.fullmatch(r"[a-z]{3}", c):
        return c  # a real language code we don't list: still a known language
    return ""  # not a language we can recognise: treat as untagged so Whisper listens


def name(code):
    return LANGS.get(code, (code.upper(),))[0] if code else "Unknown"


def short(code):
    return code.upper()[:3] if code else "UND"


def names(codes):
    n = [name(c) for c in codes]
    if len(n) <= 1:
        return n[0] if n else "English"
    return ", ".join(n[:-1]) + " or " + n[-1]


def choices():
    return sorted(((c, v[0]) for c, v in LANGS.items()), key=lambda x: (x[0] != "eng", x[1]))


def primary():
    v = settings.get("primary_language") or "eng"
    return v if v in LANGS else "eng"


def secondaries():
    return [c for c in (settings.get("secondary_languages") or []) if c in LANGS and c != primary()]


def default_codes():
    return [primary()]


def clean_codes(v):
    return [c for c in (v or []) if c in LANGS][:5]


def _overrides():
    out = {}
    for line in (settings.get("language_keywords") or "").splitlines():
        if "=" in line:
            k, rx = line.split("=", 1)
            k = canonical(k.strip())
            if k in LANGS and rx.strip():
                out[k] = rx.strip()
    return out


def keywords_rx(code):
    return _overrides().get(code) or LANGS.get(code, ("", [], "", re.escape(code)))[3]


def release_rx(codes, include_multi=True):
    parts = [keywords_rx(c) for c in codes]
    if include_multi:
        parts.append(MULTI_RX)
    return re.compile(r"(?i)(?<![a-z0-9])(" + "|".join(f"(?:{p})" for p in parts) + r")(?![a-z0-9])")


def whisper_to_code(w):
    return canonical(w)
