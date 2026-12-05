"""Keep only the latest complete analysis for each Grimmory book.

Revision ID: 0003_latest_analysis
Revises: 0002_library_analysis

This upgrade deletes older companion results. Back up the analysis database
before upgrading. The data cleanup is idempotent if startup is interrupted.
"""

from alembic import op
import sqlalchemy as sa


revision = "0003_latest_analysis"
down_revision = "0002_library_analysis"
branch_labels = None
depends_on = None


def _prune_old_analyses(connection) -> None:
    # Freeze the columns used by this data migration rather than importing the
    # evolving application models. Prefer a run with a saved analysis payload;
    # for equal timestamps, use the same run-ID tie-break as the existing UI.
    run = sa.table(
        "analysis_run", sa.column("id"), sa.column("grimmory_book_id"), sa.column("created_at")
    )
    result = sa.table("analysis_result", sa.column("analysis_run_id"), sa.column("name"))
    complete = sa.exists(
        sa.select(1).select_from(result).where(
            result.c.analysis_run_id == run.c.id, result.c.name == "analysis"
        )
    )
    rows = connection.execute(
        sa.select(run.c.id, run.c.grimmory_book_id).order_by(
            run.c.grimmory_book_id, complete.desc(), run.c.created_at.desc(), run.c.id.desc()
        )
    ).all()
    seen = set()
    obsolete = []
    for run_id, book_id in rows:
        if book_id in seen:
            obsolete.append(run_id)
        else:
            seen.add(book_id)
    for start in range(0, len(obsolete), 300):
        connection.execute(sa.delete(run).where(run.c.id.in_(obsolete[start:start + 300])))

    # Remove obsolete shared dictionary entries only after the run links have
    # been cascaded. Anything referenced by a retained result stays intact.
    word = sa.table("word", sa.column("id"))
    form = sa.table("word_form", sa.column("id"), sa.column("word_id"))
    book_word = sa.table("book_word", sa.column("word_id"))
    book_form = sa.table("book_word_form", sa.column("word_form_id"))
    author = sa.table("author", sa.column("id"))
    run_author = sa.table("analysis_run_author", sa.column("author_id"))
    connection.execute(sa.delete(form).where(~sa.exists(
        sa.select(1).select_from(book_form).where(book_form.c.word_form_id == form.c.id)
    )))
    connection.execute(sa.delete(word).where(
        ~sa.exists(sa.select(1).select_from(book_word).where(book_word.c.word_id == word.c.id)),
        ~sa.exists(sa.select(1).select_from(form).where(form.c.word_id == word.c.id)),
    ))
    connection.execute(sa.delete(author).where(~sa.exists(
        sa.select(1).select_from(run_author).where(run_author.c.author_id == author.c.id)
    )))


def upgrade() -> None:
    connection = op.get_bind()
    _prune_old_analyses(connection)
    # MariaDB DDL commits implicitly. If the DDL succeeded but Alembic did not
    # record the revision, a retry must not fail on the existing constraint.
    constraints = sa.inspect(connection).get_unique_constraints("analysis_run")
    if not any(item["name"] == "uq_analysis_run_book" for item in constraints):
        op.create_unique_constraint("uq_analysis_run_book", "analysis_run", ["grimmory_book_id"])


def downgrade() -> None:
    # Removed results cannot be restored by a schema downgrade.
    op.drop_constraint("uq_analysis_run_book", "analysis_run", type_="unique")
