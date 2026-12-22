import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from shortform import batch
from shortform.db import Repository
from shortform.demo import sample_videos, demo_analysis, DEMO_MODEL
from shortform.errors import AppError
from shortform.models import PROMPT_VERSION
from shortform.services import seed_demo
from shortform.export import research_records


def setup(tmp_path, scope='demo'):
    repo = Repository(tmp_path / 'db.sqlite')
    seed_demo(repo)
    if scope == 'youtube':
        for i, v in enumerate(sample_videos()[:3]):
            repo.save_video(v.model_copy(update={'source':'youtube', 'video_id':f'abcdefghij{i}'}))
    ids = [r['id'] for r in repo.videos(scope)]
    job = batch.create_job(repo, scope, ids, 'test-model', 30, 1)
    return repo, ids, job


def test_completed_persisted_and_exported_and_cache_skipped(tmp_path):
    repo, ids, job = setup(tmp_path)
    row = repo.videos('demo')[0]
    repo.save_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION, demo_analysis(row))
    batch.start(repo, job, '')
    worker = batch.active(repo)
    if worker:
        worker[1].join(5)
    assert not batch.active(repo)
    assert batch.jobs(repo, 'demo')[0]['status'] == 'completed'
    states = [i['status'] for i in batch.items(repo, job)]
    assert states.count('cached') == 1 and states.count('succeeded') == 3
    assert all(r['report'] for r in research_records(Repository(repo.path).videos('demo')))


def test_error_pauses_before_next_and_explicit_retry(tmp_path, monkeypatch):
    repo, ids, job = setup(tmp_path, 'youtube')
    fail = Mock(side_effect=AppError('서비스 혼잡 (503)'))
    monkeypatch.setattr(batch, 'analyze', fail)
    batch.start(repo, job, 'fake')
    worker = batch.active(repo)
    if worker:
        worker[1].join(5)
    assert fail.call_count == 1
    assert [i['status'] for i in batch.items(repo, job)] == ['failed', 'pending', 'pending']
    assert batch.jobs(repo, 'youtube')[0]['status'] == 'paused'
    succeed = Mock(return_value=(None, True))
    monkeypatch.setattr(batch, 'analyze', succeed)
    batch.start(repo, job, 'fake', retry_failed=True)
    worker = batch.active(repo)
    if worker:
        worker[1].join(5)
    assert succeed.call_count == 3
    assert all(i['status'] == 'cached' for i in batch.items(repo, job))


def test_pause_at_boundary_and_single_worker(tmp_path, monkeypatch):
    repo, ids, job = setup(tmp_path)
    entered, release = threading.Event(), threading.Event()
    def slow(*args):
        entered.set()
        release.wait(4)
        return None, True
    monkeypatch.setattr(batch, 'analyze', slow)
    batch.start(repo, job, '')
    assert entered.wait(3)
    worker = batch.active(repo)
    with pytest.raises(AppError, match='실행 중'):
        batch.start(repo, job, '')
    batch.pause(repo)
    release.set()
    worker[1].join(5)
    assert [i['status'] for i in batch.items(repo, job)] == ['cached', 'pending', 'pending', 'pending']
    assert batch.jobs(repo, 'demo')[0]['status'] == 'paused'


def test_restart_recovery_and_deleted_video_skip(tmp_path):
    repo, ids, job = setup(tmp_path)
    with repo.connect() as conn:
        conn.execute("UPDATE analysis_jobs SET status='running' WHERE id=?", (job,))
        conn.execute("UPDATE analysis_job_items SET status='running' WHERE video_fk=?", (ids[0],))
    repo.delete_video(ids[-1])
    reopened = Repository(repo.path)
    batch.recover(reopened)
    assert batch.jobs(reopened, 'demo')[0]['status'] == 'paused'
    assert all(i['status'] == 'pending' for i in batch.items(reopened, job))
    batch.start(reopened, job, '')
    worker = batch.active(reopened)
    if worker:
        worker[1].join(5)
    assert [i['status'] for i in batch.items(reopened, job)].count('skipped') == 1
    assert batch.jobs(reopened, 'youtube') == []


def test_scope_version_and_missing_key(tmp_path):
    repo, ids, job = setup(tmp_path, 'youtube')
    with pytest.raises(AppError, match='현재 모드'):
        batch.create_job(repo, 'demo', ids, 'test-model')
    with pytest.raises(AppError, match='GEMINI_API_KEY'):
        batch.start(repo, job, '')
    with repo.connect() as conn:
        conn.execute("UPDATE analysis_jobs SET prompt_version='old' WHERE id=?", (job,))
    with pytest.raises(AppError, match='버전'):
        batch.start(repo, job, 'fake')


def test_batch_ui_create_run_and_individual_prose(tmp_path, monkeypatch):
    path = tmp_path / 'ui.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'demo')
    seed_demo(Repository(path))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    next(r for r in app.radio if r.label == '화면').set_value('여러 영상 분석').run()
    next(c for c in app.checkbox if c.label == '필터 결과 전체 선택').check().run()
    next(b for b in app.button if b.label == '선택 영상으로 작업 저장').click().run()
    assert not app.exception and len(batch.jobs(Repository(path), 'demo')) == 1
    next(b for b in app.button if b.label == '분석 시작 / 남은 영상 이어하기').click().run()
    worker = batch.active(Repository(path))
    if worker:
        worker[1].join(5)
    app.run()
    assert not app.exception
    assert batch.jobs(Repository(path), 'demo')[0]['status'] == 'completed'
    next(r for r in app.radio if r.label == '화면').set_value('영상 분석').run()
    assert not app.exception and len(app.dataframe) == 0
    assert any(h.value == '영상 분석 리포트' for h in app.subheader)
