"""Lightweight language normalization and stopwords shared with storage."""

from typing import Optional, Set


# Standard English stopwords, including archaic forms used in older books.
STOPWORDS: Set[str] = {
    "i", "me", "my", "myself", "we", "our", "ours", "ourselves", "you", "your", "yours",
    "yourself", "yourselves", "he", "him", "his", "himself", "she", "her", "hers",
    "herself", "it", "its", "itself", "they", "them", "their", "theirs", "themselves",
    "what", "which", "who", "whom", "this", "that", "these", "those", "am", "is", "are",
    "was", "were", "be", "been", "being", "have", "has", "had", "having", "do", "does",
    "did", "doing", "a", "an", "the", "and", "but", "if", "or", "because", "as", "until",
    "while", "of", "at", "by", "for", "with", "about", "against", "between", "into",
    "through", "during", "before", "after", "above", "below", "to", "from", "up", "down",
    "in", "out", "on", "off", "over", "under", "again", "further", "then", "once", "here",
    "there", "when", "where", "why", "how", "all", "any", "both", "each", "few", "more",
    "most", "other", "some", "such", "no", "nor", "not", "only", "own", "same", "so",
    "than", "too", "very", "s", "t", "can", "will", "just", "don", "should", "now", "d",
    "ll", "m", "o", "re", "ve", "y", "ain", "aren", "couldn", "didn", "doesn", "hadn",
    "hasn", "haven", "isn", "ma", "mightn", "mustn", "needn", "shan", "shouldn", "wasn",
    "weren", "won", "wouldn",
    "thou", "thee", "thy", "thine", "ye", "unto", "doth", "hath", "art", "shalt",
    "wilt", "hast", "dost", "nay", "yea",
}

_SWEDISH_STOPWORDS: Set[str] = {
    "alla", "allt", "alltid", "andra", "att", "av", "bakom", "bara", "blev", "bli",
    "blir", "blivit", "de", "dem", "den", "denna", "deras", "dess", "det", "detta",
    "dig", "din", "dina", "dit", "där", "då", "efter", "ej", "eller", "en", "er",
    "era", "ert", "ett", "fast", "fram", "från", "för", "får", "före", "genom", "ha",
    "hade", "han", "hans", "har", "här", "henne", "hennes", "hon", "honom", "hos", "hur",
    "i", "icke", "ingen", "inget", "inte", "ja", "jag", "ju", "kan", "kunde", "kunna",
    "kunnat", "man", "med", "mellan", "men", "mig", "min", "mina", "mitt", "mot", "många",
    "måste", "mycket", "någon", "något", "några", "när", "ner", "ni", "nu", "och", "också",
    "om", "oss", "på", "samma", "sedan", "sig", "sin", "sina", "sitt", "själv", "skulle",
    "som", "så", "till", "under", "upp", "utan", "ut", "vad", "var", "vara", "varför",
    "varit", "varje", "vart", "vem", "vi", "vid", "vilka", "vilken", "vilket", "vill", "vår",
    "våra", "vårt", "än", "även", "är", "åt", "över",
}

_FINNISH_STOPWORDS: Set[str] = {
    "aiemmin", "aina", "aivan", "alla", "alusta", "asti", "avulla", "ehkä", "ei", "eivät",
    "eikä", "emme", "en", "ennen", "ensi", "eräiden", "eräs", "eri", "et", "että", "ette",
    "he", "heidän", "heille", "heillä", "heiltä", "heitä", "hän",
    "hänen", "häntä", "hänelle", "hänellä", "häneltä", "hänestä", "hänet", "ilman", "jo",
    "johon", "joiden", "joihin", "joissa", "joista", "joita", "joka", "jokainen", "jokin",
    "joku", "jolla", "jolle", "jolloin", "jolta", "jonka", "jonkin", "jotain", "jota", "jotka",
    "jotkin", "jotta", "ja", "kaikki", "kanssa", "kautta", "ken", "kenen", "ketä", "koko", "kuin",
    "kuinka", "kun", "kuten", "kyllä", "me", "meidän", "meitä", "mihin", "mikä", "miksi", "millä",
    "mille", "miltä", "minä", "minua", "minun", "missä", "mistä", "mitä", "miten", "mukaan",
    "mutta", "myös", "ne", "niiden", "niin", "noin", "nuo", "nyt", "olla", "olen", "olet", "oli",
    "olimme", "olitte", "olivat", "olisin", "olisi", "olisimme", "olisitte", "olisivat", "ollut",
    "olleet", "olemme", "olette", "on", "ovat", "se", "sen", "siellä", "sieltä", "siinä", "siitä",
    "sillä", "sille", "silloin", "sitä", "tai", "taas", "te", "teidän", "teitä", "tämä", "tämän",
    "tätä", "tähän", "täällä", "tästä", "tässä", "tuo", "vaan", "vai", "vaikka", "vain", "vielä",
    "yksi",
}


def normalize_language_code(language: Optional[str] = None) -> str:
    """Normalize Grimmory language metadata to its primary language code."""
    if not isinstance(language, str) or not language.strip():
        return "en"
    primary = language.strip().casefold().replace("_", "-").split("-", 1)[0]
    return {
        "english": "en", "eng": "en",
        "swedish": "sv", "svenska": "sv", "swe": "sv",
        "finnish": "fi", "suomi": "fi", "fin": "fi",
    }.get(primary, primary)


def stopwords_for_language(language: Optional[str] = None) -> Set[str]:
    """Return stopwords for Grimmory's en/fi/sv codes, defaulting to English."""
    primary = normalize_language_code(language)
    if primary == "sv":
        return _SWEDISH_STOPWORDS
    if primary == "fi":
        return _FINNISH_STOPWORDS
    return STOPWORDS
