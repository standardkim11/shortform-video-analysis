import json
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from shortform import batch
from shortform.db import Repository, now
from shortform.demo import DEMO_MODEL, demo_analysis, sample_videos
from shortform.errors import AppError
from shortform.models import PROMPT_VERSION
from shortform.services import seed_demo


def repo_with_samples(tmp_path):
    repo = Repository(tmp_path / 'db.sqlite')
    seed_demo(repo)
    return repo


def test_bulk_delete_is_scoped_and_cleans_only_related_records(tmp_path):
    repo = repo_with_samples(tmp_path)
    rows = repo.videos('demo')
    real = repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube'}))
    for row in rows:
        repo.save_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION, demo_analysis(row))
    job = batch.create_job(repo, 'demo', [r['id'] for r in rows], 'demo')
    deleted = {rows[0]['id'], rows[1]['id']}
    with repo.connect() as conn:
        for row in rows:
            conn.execute('INSERT INTO video_imports VALUES(?,?,?)', (row['id'],'test.csv',now()))
            conn.execute('''INSERT INTO plans(scope,brief_json,result_json,reference_ids,document_ids,model,created_at)
                            VALUES(?,?,?,?,?,?,?)''', ('demo','{}','{}',json.dumps([row['id']]),'[]','test',now()))
    assert repo.delete_videos([*deleted, real, *deleted, -1], 'demo') == 2
    assert {r['id'] for r in repo.videos('demo')} == {r['id'] for r in rows} - deleted
    assert repo.videos('youtube')[0]['id'] == real
    assert len(repo.plans('demo')) == 2
    assert len(repo.documents('demo')) == 1
    assert sum(i['video_fk'] is None for i in batch.items(repo, job)) == 2
    with repo.connect() as conn:
        assert conn.execute('SELECT count(*) FROM analyses').fetchone()[0] == 2
        assert conn.execute('SELECT count(*) FROM video_imports').fetchone()[0] == 2
    assert repo.delete_videos([], 'demo') == 0


def test_bulk_delete_rolls_back_all_rows_on_error(tmp_path):
    repo = repo_with_samples(tmp_path)
    ids = sorted(r['id'] for r in repo.videos('demo'))
    row = next(r for r in repo.videos('demo') if r['id'] == ids[0])
    repo.save_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION, demo_analysis(row))
    with repo.connect() as conn:
        conn.execute(f'''CREATE TRIGGER block_delete BEFORE DELETE ON videos
                        WHEN OLD.id={ids[1]} BEGIN SELECT RAISE(ABORT, 'test failure'); END''')
    with pytest.raises(sqlite3.IntegrityError):
        repo.delete_videos(ids, 'demo')
    assert sorted(r['id'] for r in repo.videos('demo')) == ids
    assert repo.cached_analysis(row['id'], DEMO_MODEL, PROMPT_VERSION)


def test_running_queue_blocks_deletion(tmp_path, monkeypatch):
    repo = repo_with_samples(tmp_path)
    ids = [r['id'] for r in repo.videos('demo')]
    monkeypatch.setattr(batch, 'active', lambda repo: (1, None, None))
    with pytest.raises(AppError, match='일시정지'):
        batch.delete_references(repo, 'demo', ids)
    assert len(repo.videos('demo')) == 4


def test_reimport_after_deletion_deduplicates(tmp_path):
    repo = repo_with_samples(tmp_path)
    videos = [v.model_copy(update={'source':'youtube'}) for v in sample_videos()[:2]]
    repo.import_dataset(videos, [], 'original.csv', '')
    ids = [r['id'] for r in repo.videos('youtube')]
    assert batch.delete_references(repo, 'youtube', ids) == 2
    repo.import_dataset(videos, [], 'clean.csv', '')
    repo.import_dataset(videos, [], 'clean.csv', '')
    assert len(repo.videos('youtube')) == 2
    assert len(repo.videos('demo')) == 4


def control(elements, label):
    return next(e for e in elements if e.label == label)


CONFIRM = '선택한 영상과 연결된 분석·기획 기록의 영구 삭제를 확인했습니다.'


def open_app(repo, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(repo.path))
    monkeypatch.setenv('APP_MODE', 'demo')
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    control(app.radio, '화면').set_value('레퍼런스 관리').run()
    return app


def select_rows(app, positions):
    key = app.dataframe[0].proto.id.split('-', 2)[2]
    app.session_state[key] = {'edited_rows':{i:{'선택':True} for i in positions}, 'added_rows':[], 'deleted_rows':[]}
    app.run()


def test_ui_checkbox_delete_and_confirmation_reset_for_changed_selection(tmp_path, monkeypatch):
    repo = repo_with_samples(tmp_path)
    rows = repo.videos('demo')
    app = open_app(repo, monkeypatch)
    assert control(app.button, '선택 영상 삭제').disabled
    select_rows(app, [0, 1])
    assert control(app.button, '선택 영상 삭제').disabled
    control(app.checkbox, CONFIRM).check().run()
    assert not control(app.button, '선택 영상 삭제').disabled
    select_rows(app, [2, 3])
    assert control(app.button, '선택 영상 삭제').disabled
    assert not control(app.checkbox, CONFIRM).value
    control(app.checkbox, CONFIRM).check().run()
    control(app.button, '선택 영상 삭제').click().run()
    assert not app.exception
    assert {r['id'] for r in repo.videos('demo')} == {r['id'] for r in rows[:2]}
    assert any('2개 영상' in s.value for s in app.success)


def test_ui_select_all_deletes_only_filtered_scope_then_all_remaining(tmp_path, monkeypatch):
    repo = repo_with_samples(tmp_path)
    # More than four rows proves deletion is independent of comparison limits.
    for i in range(2):
        repo.save_video(sample_videos()[0].model_copy(update={'video_id':f'extra_{i}', 'title':f'선택 삭제 예시 {i}'}))
    real = repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube'}))
    app = open_app(repo, monkeypatch)
    control(app.text_input, '제목·키워드·분석 검색').set_value('선택 삭제 예시').run()
    control(app.checkbox, '현재 목록 전체 선택').check().run()
    control(app.checkbox, CONFIRM).check().run()
    control(app.button, '선택 영상 삭제').click().run()
    assert not app.exception and len(repo.videos('demo')) == 4
    control(app.text_input, '제목·키워드·분석 검색').set_value('').run()
    # Add two again so the final select-all operation deletes six together.
    for i in range(2):
        repo.save_video(sample_videos()[0].model_copy(update={'video_id':f'extra_{i}'}))
    app.run()
    control(app.checkbox, '현재 목록 전체 선택').check().run()
    control(app.checkbox, CONFIRM).check().run()
    control(app.button, '선택 영상 삭제').click().run()
    assert not app.exception and repo.videos('demo') == []
    assert repo.videos('youtube')[0]['id'] == real
    assert any('6개 영상' in s.value for s in app.success)
