"""Rebuild shared distinctive-word baselines from retained analyses.

The repository acquires the same MariaDB advisory write lock as analysis saves,
so this command can run safely while the web service is active.
"""

import logging

from storage.database import get_analysis_repository


logger = logging.getLogger("storage.rebuild_distinctive")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s — %(message)s",
    )

    def progress(processed: int, total: int) -> None:
        if processed == 0 or processed == total or processed % 25 == 0:
            logger.info("Distinctive baseline rebuild: %s/%s books", processed, total)

    result = get_analysis_repository().rebuild_distinctive_stats(progress)
    logger.info(
        "Distinctive baselines rebuilt: %s books, %s lemmas, %s groups",
        result["books"],
        result["lemmas"],
        result["baselines"],
    )


if __name__ == "__main__":
    main()
