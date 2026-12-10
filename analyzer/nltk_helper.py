import re
import warnings
import logging
import unicodedata
from functools import lru_cache
from typing import List, Tuple, Optional

from analyzer.language import STOPWORDS, normalize_language_code, stopwords_for_language

logger = logging.getLogger(__name__)

# ── NLTK bootstrap ────────────────────────────────────────────────────────────
# The English dictionary and lemmatizer use the pinned Open English WordNet
# corpus. The NLTK package is named english_wordnet; both the extracted
# directory and the ZIP form are accepted.
_OPEN_ENGLISH_WORDNET_RESOURCES = (
    "corpora/english_wordnet",
    "corpora/english_wordnet.zip/english_wordnet/",
)
_TAGGER_RESOURCES = ("taggers/averaged_perceptron_tagger_eng",)
_PUNKT_RESOURCES = ("tokenizers/punkt_tab",)

OPEN_ENGLISH_WORDNET_EDITION = "2025+"
OPEN_ENGLISH_WORDNET_LEMMATIZER = "nltk-oewn"


def _find_nltk_resource(*resources: str):
    """Return the first loadable NLTK resource pointer, or None."""
    try:
        import nltk
    except Exception:
        return None
    for resource in resources:
        try:
            return nltk.data.find(resource)
        except LookupError:
            continue
    return None


def _nltk_resource(*resources: str) -> bool:
    """Return True when any of the given NLTK resources can be loaded."""
    return _find_nltk_resource(*resources) is not None


def _ensure_nltk_data() -> bool:
    """Try to install missing NLTK resources. Returns True when NLTK imports.

    A failed download is logged rather than fatal; the per-resource flags below
    decide which analysis steps can use NLTK, so recorded metadata always matches
    the code path that ran.
    """
    try:
        import nltk
        needed = (
            (_TAGGER_RESOURCES, "averaged_perceptron_tagger_eng"),
            (_OPEN_ENGLISH_WORDNET_RESOURCES, "english_wordnet"),
            (_PUNKT_RESOURCES, "punkt_tab"),
        )
        for resources, name in needed:
            if _nltk_resource(*resources):
                continue
            if not nltk.download(name, quiet=True):
                logger.warning(
                    "NLTK resource %s is unavailable; analysis will use fallbacks.", name
                )
        return True
    except Exception as e:
        logger.warning(f"NLTK data bootstrap failed: {e}. Falling back to heuristic tagger.")
        return False

NLTK_AVAILABLE: bool = _ensure_nltk_data()
# Open English WordNet is readable directly from its ZIP; the tagger and Punkt
# are not.
OEWN_AVAILABLE: bool = NLTK_AVAILABLE and _nltk_resource(*_OPEN_ENGLISH_WORDNET_RESOURCES)
TAGGER_AVAILABLE: bool = NLTK_AVAILABLE and _nltk_resource(*_TAGGER_RESOURCES)
PUNKT_AVAILABLE: bool = NLTK_AVAILABLE and _nltk_resource(*_PUNKT_RESOURCES)

# ── POS tag mapping Penn Treebank → Universal ─────────────────────────────────
_PTB_TO_UNIVERSAL: dict[str, str] = {
    "NN": "NOUN", "NNS": "NOUN", "NNP": "NOUN", "NNPS": "NOUN",
    "VB": "VERB", "VBD": "VERB", "VBG": "VERB", "VBN": "VERB",
    "VBP": "VERB", "VBZ": "VERB", "MD": "VERB",
    "JJ": "ADJ", "JJR": "ADJ", "JJS": "ADJ",
    "RB": "ADV", "RBR": "ADV", "RBS": "ADV", "WRB": "ADV",
    "PRP": "PRON", "PRP$": "PRON", "WP": "PRON", "WP$": "PRON",
    "DT": "DET", "WDT": "DET", "PDT": "DET",
    "IN": "ADP", "TO": "ADP",
    "CC": "CONJ",
    "CD": "NUM",
    "RP": "PRT", "EX": "PRT",
    ".": ".", ",": ".", ":": ".", "``": ".", "''": ".", "(": ".", ")": ".", "-LRB-": ".", "-RRB-": ".",
    "UH": "X", "FW": "X", "SYM": "X", "LS": "X", "POS": "X",
}

def _ptb_to_universal(tag: str) -> str:
    return _PTB_TO_UNIVERSAL.get(tag, "NOUN")

# ── WordNet POS mapping ───────────────────────────────────────────────────────
def _universal_to_wordnet(pos: str) -> str:
    """Map universal POS to WordNet's single-letter tags."""
    return {
        "NOUN": "n",
        "VERB": "v",
        "ADJ": "a",
        "ADV": "r",
    }.get(pos, "n")


@lru_cache(maxsize=1)
def _english_wordnet():
    """Load the pinned Open English WordNet corpus on first use."""
    root = _find_nltk_resource(*_OPEN_ENGLISH_WORDNET_RESOURCES)
    if root is None:
        raise LookupError("Open English WordNet data is not installed.")
    from nltk.corpus.reader import WordNetCorpusReader

    class OpenEnglishWordNetReader(WordNetCorpusReader):
        def map_wn(self, version="wordnet"):
            # NLTK normally loads the legacy WordNet 3.0 corpus here to map
            # sense keys. This application uses only definitions and Morphy,
            # neither of which needs that mapping, so do not require WordNet
            # 3.0 alongside Open English WordNet.
            return None

    # The corpus has no multilingual reader; NLTK warns about that even though
    # this application only needs English morphology and definitions.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return OpenEnglishWordNetReader(root, None)

# ── Tokenizers ────────────────────────────────────────────────────────────────
WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*", re.UNICODE)
SENTENCE_RE = re.compile(r'(?<=[.!?])\s+(?=[A-Z""\'\d])')

def tokenize_words(text: str, lower: bool = True) -> List[str]:
    """Tokenize Unicode words, normalizing equivalent spellings to NFC."""
    text = unicodedata.normalize("NFC", text)
    words = WORD_RE.findall(text)
    if lower:
        return [unicodedata.normalize("NFC", word.lower()) for word in words]
    return words

def tokenize_sentences(text: str) -> List[str]:
    """Tokenize sentences / aphorisms."""
    if PUNKT_AVAILABLE:
        try:
            import nltk
            raw_sents = nltk.sent_tokenize(text.strip())
        except Exception:
            raw_sents = SENTENCE_RE.split(text.strip())
    else:
        raw_sents = SENTENCE_RE.split(text.strip())
    return [s.strip() for s in raw_sents if len(s.strip()) > 3]

# ── Lemmatizer ────────────────────────────────────────────────────────────────
def lemmatize(word: str, pos: str = "NOUN", language: Optional[str] = None) -> str:
    """Lemmatize English with Open English WordNet and Finnish/Swedish with Simplemma.

    Unknown Finnish and Swedish words are returned in normalized surface form.
    """
    language_code = normalize_language_code(language)
    if language_code in {"fi", "sv"}:
        return _simplemma_lemma(unicodedata.normalize("NFC", word.lower()), language_code)

    if OEWN_AVAILABLE:
        try:
            reader = _english_wordnet()
        except Exception:
            logger.debug("Open English WordNet could not be loaded", exc_info=True)
        else:
            try:
                # This mirrors NLTK's WordNetLemmatizer: Morphy returns every
                # lemma candidate and the shortest result is the canonical
                # choice. Out-of-vocabulary words remain unchanged.
                forms = reader._morphy(
                    word.lower(), _universal_to_wordnet(pos), check_exceptions=True
                )
            except Exception:
                logger.debug(
                    "Open English WordNet lemmatization failed", exc_info=True
                )
                return word.lower()
            return min(forms, key=len) if forms else word.lower()
    return simple_lemmatize(word)


@lru_cache(maxsize=65536)
def _simplemma_lemma(word: str, language: str) -> str:
    """Use bundled Simplemma dictionaries without runtime model downloads."""
    try:
        import simplemma

        if not simplemma.is_known(word, lang=language, low_memory=True):
            return word
        lemma = simplemma.lemmatize(
            word, lang=language, greedy=False, low_memory=True
        )
        return unicodedata.normalize("NFC", lemma.lower()) if lemma else word
    except Exception as exc:
        logger.warning(
            "Simplemma lemmatization failed for language %s; retaining surface form: %s",
            language,
            exc,
        )
        return word


def lemmatizer_metadata(language: Optional[str] = None) -> dict[str, Optional[str]]:
    """Describe the lemmatizer selected for an analysis result."""
    language_code = normalize_language_code(language)
    if language_code in {"fi", "sv"}:
        try:
            import simplemma
        except ImportError:
            return {
                "language": language_code,
                "name": "surface-form-fallback",
                "version": None,
            }
        return {
            "language": language_code,
            "name": "simplemma",
            "version": simplemma.__version__,
        }

    if OEWN_AVAILABLE:
        try:
            _english_wordnet()
        except Exception:
            pass
        else:
            return {
                "language": "en",
                "name": OPEN_ENGLISH_WORDNET_LEMMATIZER,
                "version": OPEN_ENGLISH_WORDNET_EDITION,
            }
    return {"language": "en", "name": "english-rules", "version": "1"}

def simple_lemmatize(word: str) -> str:
    """Fast rule-based lemmatizer (English). Used as fallback when NLTK is unavailable."""
    w = word.lower()
    if len(w) <= 3:
        return w
    # Past tense
    if w.endswith("ied") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("eed") and len(w) > 4:
        return w[:-1]  # agreed → agree
    if w.endswith("ed") and len(w) > 4:
        if len(w) > 5 and w[-3] == w[-4] and w[-3] not in "aeiouy":
            return w[:-3]  # stopped → stop
        return w[:-2]
    # Gerund
    if w.endswith("ing") and len(w) > 5:
        if len(w) > 6 and w[-4] == w[-5] and w[-4] not in "aeiouy":
            return w[:-4]  # running → run
        stem = w[:-3]
        if stem and stem[-1] not in "aeiouy":
            return stem
        return w[:-3]
    # Plural
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("ves") and len(w) > 4:
        if w in ("knives", "wives", "lives"):
            return w[:-3] + "fe"
        return w[:-3] + "f"
    if w.endswith("ses") or w.endswith("xes") or w.endswith("zes") or w.endswith("ches") or w.endswith("shes"):
        return w[:-2]
    if w.endswith("s") and not w.endswith("ss") and not w.endswith("us") and not w.endswith("is") and len(w) > 4:
        return w[:-1]
    return w

# ── POS Tagger ────────────────────────────────────────────────────────────────
def tag_pos_tokens(tokens: List[str]) -> List[Tuple[str, str]]:
    """
    Tag tokens with Universal POS tags: NOUN, VERB, ADJ, ADV, PRON, DET, ADP, CONJ, NUM, PRT, X
    Uses NLTK averaged_perceptron_tagger when available, heuristic fallback otherwise.
    """
    if TAGGER_AVAILABLE:
        try:
            import nltk
            penn_tagged = nltk.pos_tag(tokens)
            return [(w, _ptb_to_universal(tag)) for w, tag in penn_tagged]
        except Exception as e:
            logger.debug(f"NLTK pos_tag failed ({e}), using heuristic tagger")
    return _heuristic_pos_tag(tokens)

def _heuristic_pos_tag(tokens: List[str]) -> List[Tuple[str, str]]:
    """Heuristic POS tagger (fallback only). Suffix-based contextual rules."""
    modal_verbs = {"can", "could", "will", "would", "shall", "should", "may", "might", "must"}
    aux_verbs = {"is", "am", "are", "was", "were", "be", "been", "being", "have", "has", "had",
                 "do", "does", "did", "doth", "hath"}
    pronouns = {"i", "me", "my", "myself", "we", "us", "our", "ours", "you", "your", "yours",
                "he", "him", "his", "she", "her", "hers", "it", "its", "they", "them", "their",
                "theirs", "thou", "thee", "thy", "thine", "ye", "who", "whom", "whose", "which",
                "what", "that", "this", "these", "those", "one", "someone", "everyone",
                "nothing", "everything"}
    determiners = {"a", "an", "the", "every", "each", "some", "any", "no", "all", "both",
                   "neither", "either"}
    prepositions = {"in", "on", "at", "to", "for", "with", "from", "by", "of", "about", "into",
                    "through", "during", "before", "after", "above", "below", "under", "between",
                    "among", "against", "upon", "without", "towards", "unto"}
    conjunctions = {"and", "but", "or", "nor", "for", "yet", "so", "because", "although",
                    "since", "unless", "while", "where", "whereas", "as"}
    adverbs = {"not", "never", "always", "often", "very", "too", "more", "most", "almost",
               "quite", "rather", "well", "even", "then", "now", "here", "there", "thus", "how",
               "why", "when", "again", "still", "already", "away", "back", "far"}

    tagged = []
    for i, token in enumerate(tokens):
        w = token.lower()
        if w in determiners:
            tagged.append((token, "DET"))
        elif w in pronouns:
            tagged.append((token, "PRON"))
        elif w in prepositions:
            tagged.append((token, "ADP"))
        elif w in conjunctions:
            tagged.append((token, "CONJ"))
        elif w in modal_verbs or w in aux_verbs:
            tagged.append((token, "VERB"))
        elif w in adverbs or w.endswith("ly"):
            tagged.append((token, "ADV"))
        elif (w.endswith("able") or w.endswith("ible") or w.endswith("al") or
              w.endswith("ful") or w.endswith("ic") or w.endswith("ive") or
              w.endswith("less") or w.endswith("ous") or w.endswith("ish")):
            tagged.append((token, "ADJ"))
        elif (w.endswith("tion") or w.endswith("sion") or w.endswith("ment") or
              w.endswith("ness") or w.endswith("ity") or w.endswith("ism") or
              w.endswith("ist") or w.endswith("dom") or w.endswith("ship")):
            tagged.append((token, "NOUN"))
        elif w.endswith("ed") or w.endswith("ing") or w.endswith("ize") or w.endswith("ise") or w.endswith("ate"):
            tagged.append((token, "VERB"))
        elif i > 0 and tagged[i - 1][1] in ("DET", "ADJ") and not w.endswith("ly"):
            tagged.append((token, "NOUN"))
        elif i > 0 and tagged[i - 1][1] == "PRON":
            tagged.append((token, "VERB"))
        else:
            tagged.append((token, "NOUN"))
    return tagged
