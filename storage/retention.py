"""Remove unreferenced shared records after replacing a saved analysis."""

from collections.abc import Iterable

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from storage.models import AnalysisRunAuthor, Author, BookWord, BookWordForm, Word, WordForm


def _chunks(values: list[int], size: int = 300) -> Iterable[list[int]]:
    for start in range(0, len(values), size):
        yield values[start:start + size]


def collect_run_references(session: Session, run_ids: list[str]) -> tuple[list[int], list[int], list[int]]:
    """Remember candidates before deleting their run-to-word-index links."""
    if not run_ids:
        return [], [], []
    words = session.scalars(select(BookWord.word_id).where(BookWord.analysis_run_id.in_(run_ids))).all()
    forms = session.scalars(select(BookWordForm.word_form_id).where(BookWordForm.analysis_run_id.in_(run_ids))).all()
    authors = session.scalars(select(AnalysisRunAuthor.author_id).where(AnalysisRunAuthor.analysis_run_id.in_(run_ids))).all()
    return list(set(words)), list(set(forms)), list(set(authors))


def delete_unreferenced_candidates(
    session: Session, references: tuple[list[int], list[int], list[int]]
) -> None:
    """Delete only candidates no longer used by any retained analysis."""
    words, forms, authors = references
    for batch in _chunks(forms):
        session.execute(
            delete(WordForm).where(
                WordForm.id.in_(batch),
                ~exists(select(1).where(BookWordForm.word_form_id == WordForm.id)),
            ).execution_options(synchronize_session=False)
        )
    for batch in _chunks(words):
        session.execute(
            delete(Word).where(
                Word.id.in_(batch),
                ~exists(select(1).where(BookWord.word_id == Word.id)),
                ~exists(select(1).where(WordForm.word_id == Word.id)),
            ).execution_options(synchronize_session=False)
        )
    for batch in _chunks(authors):
        session.execute(
            delete(Author).where(
                Author.id.in_(batch),
                ~exists(select(1).where(AnalysisRunAuthor.author_id == Author.id)),
            ).execution_options(synchronize_session=False)
        )
