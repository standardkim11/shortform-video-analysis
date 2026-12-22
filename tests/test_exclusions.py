import threading
from pathlib import Path
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from shortform import batch
from shortform.db import Repository, now
from shortform.demo import DEMO_MODEL, demo_analysis, sample_videos
from shortform.errors import AppError
from shortform.export import research_records
from shortform.models import PROMPT_VERSION
from shortform.services import seed_demo


def make_repo(tmp_path):
    repo = Repository(tmp_path / 'test.db')
    seed_demo(repo)
    return repo


def join_worker(repo):
    worker = batch.active(repo)
    if worker:
        worker[1].join(5)
    assert not batch.active(repo)


def test_exclude_restore_preserves_reports_scope_and_export(tmp_path):
    repo = make_repo(tmp_path)
    row = repo.videos('demo')[0]
    old = demo_analysis(row)
    repo.save_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION, old)
    real_id = repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube'}))
    assert repo.set_analysis_excluded([row['id'], row['id'], real_id], 'demo', True) == 1
    assert repo.set_analysis_excluded([row['id']], 'demo', True) == 0
    reopened = Repository(repo.path)
    assert reopened.cached_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION) == old
    assert reopened.videos('youtube')[0]['analysis_excluded'] == 0
    exported = research_records(reopened.videos('demo'))
    record = next(r for r in exported if r['video_id'] == row['video_id'])
    assert record['analysis_excluded'] is True and record['report'] == old.report
    assert reopened.set_analysis_excluded([row['id']], 'demo', False) == 1
    assert reopened.videos('demo')[0]['analysis_excluded'] == 0


def test_metadata_refresh_and_csv_reimport_preserve_exclusion(tmp_path):
    repo = make_repo(tmp_path)
    video = sample_videos()[0].model_copy(update={'source':'youtube', 'channel_id':'UCexample'})
    fk = repo.save_video(video)
    repo.set_analysis_excluded([fk], 'youtube', True)
    repo.save_video(video.model_copy(update={'title':'updated title', 'collected_at':now()}))
    newer = video.model_copy(update={'collected_at':now()})
    repo.import_dataset([newer], [], 'videos.csv', '')
    repo.import_dataset([video], [], 'old_videos.csv', '')
    assert repo.videos('youtube')[0]['analysis_excluded'] == 1
    assert len(repo.videos('youtube')) == 1


def test_new_job_rejects_excluded_ids_and_saved_job_skips_them(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    ids = [r['id'] for r in repo.videos('demo')]
    old_job = batch.create_job(repo, 'demo', ids, 'demo')
    repo.set_analysis_excluded([ids[1]], 'demo', True)
    with pytest.raises(AppError, match='제외'):
        batch.create_job(repo, 'demo', ids, 'demo')
    analyze = Mock(return_value=(None, True))
    monkeypatch.setattr(batch, 'analyze', analyze)
    batch.start(repo, old_job, '')
    join_worker(repo)
    assert [r['status'] for r in batch.items(repo, old_job)] == ['cached','skipped','cached','cached']
    assert '분석 대상 제외' in batch.items(repo, old_job)[1]['error']
    assert analyze.call_count == 3
    repo.set_analysis_excluded([ids[1]], 'demo', False)
    restored_job = batch.create_job(repo, 'demo', [ids[1]], 'demo')
    batch.start(repo, restored_job, '')
    join_worker(repo)
    assert analyze.call_count == 4
    assert batch.items(repo, old_job)[1]['status'] == 'skipped'


def test_exclusion_during_running_job_skips_waiting_video(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    ids = [r['id'] for r in repo.videos('demo')][:2]
    job = batch.create_job(repo, 'demo', ids, 'demo')
    entered, release = threading.Event(), threading.Event()
    calls = []
    def analyze(repo, row, *args):
        calls.append(row['id'])
        entered.set()
        release.wait(4)
        return None, True
    monkeypatch.setattr(batch, 'analyze', analyze)
    batch.start(repo, job, '')
    try:
        assert entered.wait(3)
        # The already running video finishes, but the next one is not called.
        repo.set_analysis_excluded(ids, 'demo', True)
    finally:
        release.set()
        join_worker(repo)
    assert calls == [ids[0]]
    assert [r['status'] for r in batch.items(repo, job)] == ['cached','skipped']


def test_v5_migration_preserves_existing_analysis_and_jobs(tmp_path):
    repo = make_repo(tmp_path)
    row = repo.videos('demo')[0]
    repo.save_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION, demo_analysis(row))
    job = batch.create_job(repo, 'demo', [row['id']], 'demo')
    with repo.connect() as conn:
        conn.execute('ALTER TABLE videos DROP COLUMN analysis_excluded')
        conn.execute('PRAGMA user_version=5')
    reopened = Repository(repo.path)
    assert all(r['analysis_excluded'] == 0 for r in reopened.videos('demo'))
    assert reopened.videos('demo')[0]['analysis']['report']
    assert batch.items(reopened, job)[0]['status'] == 'pending'
    with reopened.connect() as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 8


def control(elements, label):
    return next(e for e in elements if e.label == label)


def test_checkbox_ui_exclude_filter_restore_and_batch_candidates(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.setenv('DATABASE_PATH', str(repo.path))
    monkeypatch.setenv('APP_MODE', 'demo')
    rows = repo.videos('demo')
    repo.save_analysis(rows[0]['id'], DEMO_MODEL, PROMPT_VERSION, demo_analysis(rows[0]))
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    control(app.radio, '화면').set_value('레퍼런스 관리').run()
    # Exercise the editor's actual checkbox state, rather than mocking its return value.
    key = app.dataframe[0].proto.id.split('-', 2)[2]
    app.session_state[key] = {'edited_rows':{0:{'선택':True},1:{'선택':True}}, 'added_rows':[], 'deleted_rows':[]}
    app.run()
    assert not control(app.button, '선택 영상 분석 대상에서 제외').disabled
    control(app.button, '선택 영상 분석 대상에서 제외').click().run()
    assert not app.exception
    assert sum(r['analysis_excluded'] for r in repo.videos('demo')) == 2
    assert repo.videos('demo')[0]['analysis']['report']
    control(app.radio, '화면').set_value('여러 영상 분석').run()
    assert len(control(app.multiselect, '분석할 영상들').options) == 2
    control(app.radio, '화면').set_value('영상 분석').run()
    assert control(app.button, '분석 실행 / 기존 결과 불러오기').disabled
    assert any(h.value == '영상 분석 리포트' for h in app.subheader)
    control(app.radio, '화면').set_value('레퍼런스 관리').run()
    control(app.selectbox, '분석 대상 상태').set_value('제외한 영상만').run()
    assert len(app.dataframe[0].value) == 2
    control(app.checkbox, '현재 목록 전체 선택').check().run()
    control(app.button, '선택 영상 분석 대상으로 복원').click().run()
    assert not app.exception
    assert not any(r['analysis_excluded'] for r in repo.videos('demo'))
    control(app.radio, '화면').set_value('여러 영상 분석').run()
    assert len(control(app.multiselect, '분석할 영상들').options) == 4


def test_selection_clears_when_filtered_rows_change(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    monkeypatch.setenv('DATABASE_PATH', str(repo.path))
    monkeypatch.setenv('APP_MODE', 'demo')
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    control(app.radio, '화면').set_value('레퍼런스 관리').run()
    control(app.checkbox, '현재 목록 전체 선택').check().run()
    control(app.text_input, '제목·키워드·분석 검색').set_value(repo.videos('demo')[0]['title']).run()
    assert len(app.dataframe[0].value) == 1
    assert control(app.button, '선택 영상 분석 대상에서 제외').disabled
    assert not app.exception
