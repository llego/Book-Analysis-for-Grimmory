"""Tests for analyzer/nltk_helper.py"""
from zipfile import ZipFile

import nltk
import pytest
from analyzer.nltk_helper import (
    _ensure_nltk_data,
    tokenize_words,
    tokenize_sentences,
    lemmatize,
    simple_lemmatize,
    tag_pos_tokens,
    STOPWORDS,
    stopwords_for_language,
)


def test_nltk_bootstrap_uses_installed_oewn_zip_without_downloading(tmp_path, monkeypatch):
    for category, name in [
        ("taggers", "averaged_perceptron_tagger_eng"),
        ("tokenizers", "punkt_tab"),
    ]:
        (tmp_path / category / name).mkdir(parents=True)
    directory = tmp_path / "corpora"
    directory.mkdir()
    with ZipFile(directory / "english_wordnet.zip", "w") as archive:
        archive.writestr("english_wordnet/", "")

    monkeypatch.setattr(nltk.data, "path", [str(tmp_path)])
    downloads = []
    monkeypatch.setattr(nltk, "download", lambda name, **_kwargs: downloads.append(name))

    assert _ensure_nltk_data() is True
    assert downloads == []


def test_nltk_bootstrap_still_downloads_missing_resources(tmp_path, monkeypatch):
    for category, name in [
        ("taggers", "averaged_perceptron_tagger_eng"),
        ("tokenizers", "punkt_tab"),
    ]:
        (tmp_path / category / name).mkdir(parents=True)
    monkeypatch.setattr(nltk.data, "path", [str(tmp_path)])
    downloads = []
    monkeypatch.setattr(nltk, "download", lambda name, **_kwargs: downloads.append(name))

    assert _ensure_nltk_data() is True
    assert downloads == ["english_wordnet"]


def test_nltk_bootstrap_requests_extraction_for_zipped_tagger_and_tokenizer(tmp_path, monkeypatch):
    (tmp_path / "corpora" / "english_wordnet").mkdir(parents=True)
    for category, name in [
        ("taggers", "averaged_perceptron_tagger_eng"),
        ("tokenizers", "punkt_tab"),
    ]:
        directory = tmp_path / category
        directory.mkdir()
        with ZipFile(directory / f"{name}.zip", "w") as archive:
            archive.writestr(f"{name}/", "")

    monkeypatch.setattr(nltk.data, "path", [str(tmp_path)])
    downloads = []
    monkeypatch.setattr(nltk, "download", lambda name, **_kwargs: downloads.append(name))

    assert _ensure_nltk_data() is True
    assert downloads == ["averaged_perceptron_tagger_eng", "punkt_tab"]


def test_lemmatizer_metadata_matches_the_fallback_that_runs(monkeypatch):
    from analyzer import nltk_helper

    monkeypatch.setattr(nltk_helper, "OEWN_AVAILABLE", False)

    assert nltk_helper.lemmatizer_metadata("en") == {
        "language": "en",
        "name": "english-rules",
        "version": "1",
    }
    assert nltk_helper.lemmatize("running", "VERB", "en") == "run"


def test_english_lemmatizer_uses_open_english_wordnet():
    from analyzer import nltk_helper

    if not nltk_helper.OEWN_AVAILABLE:
        pytest.skip("Open English WordNet data is not installed")

    assert nltk_helper.lemmatizer_metadata("en") == {
        "language": "en",
        "name": "nltk-oewn",
        "version": "2025+",
    }
    # Princeton WordNet 3.0 has no entry for this word.
    assert nltk_helper.lemmatize("cryptocurrencies", "NOUN", "en") == "cryptocurrency"


def test_english_out_of_vocabulary_word_is_left_unchanged():
    from analyzer import nltk_helper

    if not nltk_helper.OEWN_AVAILABLE:
        pytest.skip("Open English WordNet data is not installed")

    word = "qzxvblorples"
    assert simple_lemmatize(word) == "qzxvblorple"
    assert nltk_helper.lemmatize(word, "NOUN", "en") == word


def test_open_english_wordnet_loads_without_legacy_wordnet(tmp_path, monkeypatch):
    from analyzer import nltk_helper

    try:
        source = nltk.data.find("corpora/english_wordnet")
        corpora = tmp_path / "corpora"
        corpora.mkdir()
        (corpora / "english_wordnet").symlink_to(source.path, target_is_directory=True)
    except LookupError:
        try:
            source = nltk.data.find(
                "corpora/english_wordnet.zip/english_wordnet/"
            )
            corpora = tmp_path / "corpora"
            corpora.mkdir()
            (corpora / "english_wordnet.zip").symlink_to(source.zipfile.filename)
        except LookupError:
            pytest.skip("Open English WordNet data is not installed")

    monkeypatch.setattr(nltk.data, "path", [str(tmp_path)])
    nltk_helper._english_wordnet.cache_clear()
    try:
        reader = nltk_helper._english_wordnet()
        assert reader.synsets("cryptocurrency")
    finally:
        nltk_helper._english_wordnet.cache_clear()


def test_missing_punkt_falls_back_to_regex_sentences(monkeypatch):
    from analyzer import nltk_helper

    monkeypatch.setattr(nltk_helper, "PUNKT_AVAILABLE", False)

    assert nltk_helper.tokenize_sentences("First one. Second one! Third one?") == [
        "First one.",
        "Second one!",
        "Third one?",
    ]


class TestTokenizeWords:
    def test_basic(self):
        tokens = tokenize_words("Hello world")
        assert tokens == ["hello", "world"]

    def test_lowercase(self):
        tokens = tokenize_words("Nietzsche Will Power")
        assert all(t == t.lower() for t in tokens)

    def test_preserve_case(self):
        tokens = tokenize_words("Thus Spoke Zarathustra", lower=False)
        assert tokens[0] == "Thus"

    def test_strips_punctuation(self):
        tokens = tokenize_words("power! force, will.")
        assert "power" in tokens
        assert "force" in tokens

    def test_empty_string(self):
        assert tokenize_words("") == []

    def test_only_punctuation(self):
        assert tokenize_words("...---!!!") == []

    def test_scandinavian_letters_and_decomposed_accents(self):
        text = "Ångström, blåbär, Äiti syksyllä. Cafe\u0301."
        assert tokenize_words(text) == ["ångström", "blåbär", "äiti", "syksyllä", "café"]

    def test_english_apostrophes_keep_existing_token_shape(self):
        assert tokenize_words("Don't stop") == ["don't", "stop"]


class TestSimpleLemmatize:
    def test_plural_s(self):
        # words → word
        assert simple_lemmatize("words") == "word"

    def test_plural_ies(self):
        # flies → fly
        assert simple_lemmatize("flies") == "fly"

    def test_plural_ves(self):
        # knives → knife
        assert simple_lemmatize("knives") == "knife"

    def test_past_tense_ed(self):
        # jumped → jump
        result = simple_lemmatize("jumped")
        assert result in ("jumped", "jump")  # either acceptable

    def test_gerund_ing(self):
        # running → run (double consonant)
        result = simple_lemmatize("running")
        assert result in ("running", "run", "runn")

    def test_short_word_unchanged(self):
        assert simple_lemmatize("man") == "man"
        assert simple_lemmatize("is") == "is"

    def test_dies_bug_fixed(self):
        # Previously would return "dy" — should return "die" or "di"
        result = simple_lemmatize("dies")
        assert result != "dy", f"Lemmatizer bug: 'dies' → '{result}' should not be 'dy'"


class TestLemmatize:
    def test_noun_lemma(self):
        result = lemmatize("running", "VERB")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_verb_lemma(self):
        result = lemmatize("powers", "NOUN")
        assert isinstance(result, str)

    def test_adj_lemma(self):
        result = lemmatize("greatest", "ADJ")
        assert isinstance(result, str)

    @pytest.mark.parametrize(
        ("language", "word", "expected"),
        [
            ("sv", "böcker", "bok"),
            ("sv", "boken", "bok"),
            ("fi", "talossa", "talo"),
            ("fi", "talosta", "talo"),
            ("fi", "taloon", "talo"),
        ],
    )
    def test_swedish_and_finnish_inflections(self, language, word, expected):
        assert lemmatize(word, language=language) == expected

    def test_unknown_swedish_or_finnish_word_keeps_surface_form(self):
        word = "qzxvunknownword"
        assert lemmatize(word, language="fi") == word
        assert lemmatize(word, language="sv") == word

    def test_english_lemma_behavior_is_unchanged(self):
        assert lemmatize("powers", "NOUN", "en") == lemmatize("powers", "NOUN")


class TestPOSTagger:
    def test_returns_tuples(self):
        tokens = ["the", "great", "philosopher", "thinks"]
        tagged = tag_pos_tokens(tokens)
        assert len(tagged) == len(tokens)
        assert all(isinstance(tag, str) and len(tag) > 0 for _, tag in tagged)

    def test_valid_universal_tags(self):
        valid_tags = {"NOUN", "VERB", "ADJ", "ADV", "PRON", "DET", "ADP", "CONJ", "NUM", "PRT", "X", "."}
        tokens = ["he", "walks", "quickly", "over", "the", "old", "bridge"]
        tagged = tag_pos_tokens(tokens)
        for _, tag in tagged:
            assert tag in valid_tags, f"Unknown POS tag: {tag}"

    def test_pronoun_tagged(self):
        tagged = tag_pos_tokens(["he"])
        assert tagged[0][1] == "PRON"

    def test_determiner_tagged(self):
        tagged = tag_pos_tokens(["the"])
        assert tagged[0][1] == "DET"


class TestStopwords:
    def test_common_words_present(self):
        common = ["the", "is", "a", "and", "of", "in", "to"]
        for w in common:
            assert w in STOPWORDS, f"'{w}' should be in STOPWORDS"

    def test_archaic_words_present(self):
        archaic = ["thou", "thee", "thy", "doth", "hath"]
        for w in archaic:
            assert w in STOPWORDS, f"Archaic word '{w}' should be in STOPWORDS"

    def test_content_words_not_stopwords(self):
        content = ["nietzsche", "zarathustra", "power", "eternal", "overman"]
        for w in content:
            assert w not in STOPWORDS, f"Content word '{w}' should NOT be in STOPWORDS"

    def test_swedish_stopwords_accept_canonical_language_code(self):
        stopwords = stopwords_for_language("sv")
        assert {"och", "är", "på"} <= stopwords
        assert "bok" not in stopwords

    def test_finnish_stopwords_accept_canonical_language_code(self):
        stopwords = stopwords_for_language("fi")
        assert {"ja", "tämä", "on"} <= stopwords
        assert "kirja" not in stopwords

    def test_english_canonical_language_code_keeps_english_stopwords(self):
        assert stopwords_for_language("en") is STOPWORDS

    def test_unknown_language_falls_back_to_english(self):
        assert stopwords_for_language("unknown") is STOPWORDS


class TestTokenizeSentences:
    def test_splits_sentences(self):
        text = "Man is a bridge. God is dead. Power is eternal."
        sents = tokenize_sentences(text)
        assert len(sents) >= 2

    def test_returns_non_empty(self):
        text = "Without music life would be a mistake. That which does not kill us makes us stronger."
        sents = tokenize_sentences(text)
        assert all(len(s.strip()) > 0 for s in sents)
