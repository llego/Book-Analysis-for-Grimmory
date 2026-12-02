"""Tests for the active analysis progress registry."""

from uuid import uuid4

from web.analysis_progress import AnalysisProgressStore


def test_progress_tracks_analysis_save_and_completion():
    progress = AnalysisProgressStore()
    request_id = str(uuid4())

    progress.start(request_id)
    assert progress.get(request_id) == {"stage": "analysis", "percentage": None}

    progress.report_saving(request_id, 3, 10)
    assert progress.get(request_id) == {"stage": "saving", "percentage": 30}

    progress.report_saving(request_id, 10, 10)
    assert progress.get(request_id) == {"stage": "saving", "percentage": 99}

    progress.finish(request_id, succeeded=True)
    assert progress.get(request_id) == {"stage": "complete", "percentage": 100}


def test_progress_never_moves_backwards():
    progress = AnalysisProgressStore()
    request_id = str(uuid4())
    progress.start(request_id)

    progress.report_saving(request_id, 8, 10)
    progress.report_saving(request_id, 4, 10)

    assert progress.get(request_id) == {"stage": "saving", "percentage": 80}
