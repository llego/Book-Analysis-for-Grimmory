import math
from typing import Dict, Any, Optional
from collections import Counter
from analyzer.diversity import calculate_mattr
from analyzer.nltk_helper import (
    lemmatize,
    lemmatizer_metadata,
    normalize_language_code,
    stopwords_for_language,
    tag_pos_tokens,
    tokenize_words,
)
from analyzer.rarity import calculate_word_rarity, lemma_zipf_scores

def calculate_word_frequencies(
    book_data: Dict[str, Any],
    filter_stopwords: bool = True,
    min_length: int = 1,
    pos_filter: Optional[str] = None,
    search_query: Optional[str] = None,
    limit: int = 500
) -> Dict[str, Any]:
    """Compute word frequency, TF-IDF, POS tags, and rank statistics."""
    clean_text = book_data["clean_text"]
    chapters = book_data.get("chapters", [])
    language = book_data.get("language")
    language_code = normalize_language_code(language)
    stopwords = stopwords_for_language(language)
    lemmatizer = lemmatizer_metadata(language)
    
    # Global tokens
    words = tokenize_words(clean_text)
    total_tokens = len(words)
    if total_tokens == 0:
        return {
            "total_corpus_words": 0,
            "unique_filtered_words": 0,
            "total_chapters": max(1, len(chapters)),
            "pos_distribution": [],
            "frequencies": [],
            "lemma_frequencies": [],
            "lexical_index": [],
            "vocabulary_diversity": calculate_mattr([]),
            "word_rarity": calculate_word_rarity({}, language_code),
            "lemmatizer": lemmatizer,
        }

    # POS tagging sample or full
    tagged_tokens = tag_pos_tokens(words)
    pos_map = {}
    for w, pos in tagged_tokens:
        lower_w = w.lower()
        if lower_w not in pos_map:
            pos_map[lower_w] = Counter()
        pos_map[lower_w][pos] += 1

    # Document frequency calculation (chapters as documents)
    num_docs = max(1, len(chapters))
    doc_freqs = Counter()
    chapter_words = []
    for chap in chapters:
        chap_unique = set(tokenize_words(chap["text"]))
        chapter_words.append(chap_unique)
        for w in chap_unique:
            doc_freqs[w] += 1

    # Global word counts
    raw_counts = Counter(words)
    word_lexemes = {}
    lexical_groups = {}
    for word, count in raw_counts.items():
        primary_pos = pos_map[word].most_common(1)[0][0] if word in pos_map else "UNKNOWN"
        lexical_pos = primary_pos if language_code == "en" else "UNKNOWN"
        lemma = lemmatize(word, lexical_pos, language)
        word_lexemes[word] = (lemma, lexical_pos)
        group = lexical_groups.setdefault(
            (lemma, lexical_pos), {"count": 0, "forms": Counter()}
        )
        group["count"] += count
        group["forms"][word] += count

    content_lemma_counts = Counter()
    for word, count in raw_counts.items():
        if word in stopwords:
            continue
        content_lemma_counts[word_lexemes[word][0]] += count
    word_rarity = calculate_word_rarity(content_lemma_counts, language_code)

    # MATTR is length-adjusted by using a fixed-size moving window. It uses the
    # same lemma assignment as the saved index and intentionally collapses parts
    # of speech so scores are comparable across the supported languages.
    lemma_tokens = [word_lexemes[word][0] for word in words]
    vocabulary_diversity = calculate_mattr(lemma_tokens)

    lexical_document_frequencies = Counter()
    for chapter_word_set in chapter_words:
        chapter_terms = {
            word_lexemes[word]
            for word in chapter_word_set
            if word in word_lexemes
        }
        lexical_document_frequencies.update(chapter_terms)

    lexical_index = []
    for (lemma, pos), group in lexical_groups.items():
        count = group["count"]
        lexical_index.append({
            "lemma": lemma,
            "pos": pos,
            "count": count,
            "relative_frequency": round(count / total_tokens, 8),
            "document_frequency": lexical_document_frequencies[(lemma, pos)],
            "forms": [
                {"form": form, "count": form_count}
                for form, form_count in group["forms"].most_common()
            ],
        })
    lexical_index.sort(key=lambda item: (item["lemma"], item["pos"]))

    filtered_items = []

    for word, count in raw_counts.items():
        if len(word) < min_length:
            continue
        if filter_stopwords and word in stopwords:
            continue
        primary_pos = pos_map[word].most_common(1)[0][0] if word in pos_map else "NOUN"
        if pos_filter and pos_filter != "ALL" and primary_pos != pos_filter:
            continue
        if search_query and search_query.lower() not in word:
            continue

        lemma = word_lexemes[word][0]
        df = doc_freqs.get(word, 1)
        idf = round(math.log((num_docs + 1) / (df + 1)) + 1, 4)
        tf = count / total_tokens
        tfidf = round(tf * idf * 1000, 4)
        relative_freq = round((count / total_tokens) * 10000, 2) # per 10k words

        filtered_items.append({
            "word": word,
            "lemma": lemma,
            "count": count,
            "tf": round(tf, 6),
            "tf_percentage": round(tf * 100, 4),
            "relative_frequency": relative_freq,
            "document_frequency": df,
            "inverse_document_frequency": idf,
            "tfidf": tfidf,
            "pos": primary_pos
        })

    lemma_items = []
    lemma_groups = {}
    lemma_by_word = {item["word"]: item["lemma"] for item in filtered_items}
    lemma_doc_freqs = Counter()
    for unique_words in chapter_words:
        chapter_lemmas = {
            lemma_by_word[word]
            for word in unique_words
            if word in lemma_by_word
        }
        lemma_doc_freqs.update(chapter_lemmas)

    for item in filtered_items:
        lemma = item["lemma"]
        group = lemma_groups.setdefault(
            lemma,
            {"count": 0, "forms": Counter(), "pos": Counter()},
        )
        group["count"] += item["count"]
        group["forms"][item["word"]] += item["count"]
        group["pos"][item["pos"]] += item["count"]

    for lemma, group in lemma_groups.items():
        count = group["count"]
        df = lemma_doc_freqs.get(lemma, 1)
        idf = round(math.log((num_docs + 1) / (df + 1)) + 1, 4)
        tf = count / total_tokens
        lemma_items.append({
            "word": lemma,
            "lemma": lemma,
            "count": count,
            "forms": [
                {"word": word, "count": form_count}
                for word, form_count in group["forms"].most_common()
            ],
            "tf": round(tf, 6),
            "tf_percentage": round(tf * 100, 4),
            "relative_frequency": round(tf * 10000, 2),
            "document_frequency": df,
            "inverse_document_frequency": idf,
            "tfidf": round(tf * idf * 1000, 4),
            "pos": group["pos"].most_common(1)[0][0],
        })

    # Sort descending by count
    filtered_items.sort(key=lambda x: x["count"], reverse=True)
    lemma_items.sort(key=lambda x: x["count"], reverse=True)

    # Assign ranks and cumulative percentages
    running_total = 0
    ranked_results = []
    for rank, item in enumerate(filtered_items[:limit], 1):
        running_total += item["count"]
        item["rank"] = rank
        item["cumulative_pct"] = round((running_total / total_tokens) * 100, 2)
        ranked_results.append(item)

    ranked_lemmas = []
    running_lemma_total = 0
    for rank, item in enumerate(lemma_items[:limit], 1):
        running_lemma_total += item["count"]
        item["rank"] = rank
        item["cumulative_pct"] = round((running_lemma_total / total_tokens) * 100, 2)
        ranked_lemmas.append(item)

    zipf_scores = lemma_zipf_scores(
        [item["lemma"] for item in ranked_lemmas],
        language_code,
    )
    for item in ranked_lemmas:
        item["zipf"] = zipf_scores.get(item["lemma"])

    # Calculate Top 20 POS distribution
    pos_distribution = Counter([item["pos"] for item in filtered_items])

    return {
        "total_corpus_words": total_tokens,
        "unique_filtered_words": len(filtered_items),
        "total_chapters": num_docs,
        "pos_distribution": [{"pos": k, "count": v} for k, v in pos_distribution.most_common()],
        "frequencies": ranked_results,
        "lemma_frequencies": ranked_lemmas,
        "lexical_index": lexical_index,
        "vocabulary_diversity": vocabulary_diversity,
        "word_rarity": word_rarity,
        "lemmatizer": lemmatizer,
    }
