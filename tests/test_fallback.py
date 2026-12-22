import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from shortform import batch, gemini
from shortform.config import settings
from shortform.db import Repository
from shortform.demo import demo_analysis, sample_videos
from shortform.errors import AppError
from shortform.export import research_records
from shortform.gemini import GeminiClient
from shortform.models import Analysis, PROMPT_VERSION
from shortform.services import analyze

URL = 'https://www.youtube.com/watch?v=abcdefghijk'


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=0., sleeps=[])
    def sleep(seconds):
        clock.sleeps.append(seconds)
        clock.now += seconds
    monkeypatch.setattr(gemini, 'time', SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep))
    monkeypatch.setattr(gemini.random, 'uniform', lambda *args: 0)
    return clock


def success():
    result = demo_analysis(sample_videos()[0].model_dump())
    return {'kind':'response', 'status':200, 'payload':{'status':'completed', 'steps':[
        {'type':'model_output', 'content':[{'type':'text', 'text':result.model_dump_json()}]}]}}


def test_fallback_order_deadline_and_attribution(clock, monkeypatch):
    calls = []
    def request(key, body, seconds):
        calls.append((body, seconds))
        clock.now += 5
        return {'kind':'response', 'status':503} if len(calls) == 1 else success()
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    client = GeminiClient('fake', 'primary', timeout_seconds=30, fallback_models=('primary','secondary','secondary'))
    client.generate('prompt', Analysis, URL)
    assert [c[0]['model'] for c in calls] == ['primary', 'secondary']
    assert [c[1] for c in calls] == [30, 24]
    assert calls[0][0]['input'] == calls[1][0]['input']
    assert clock.sleeps == [1] and client.last_model == 'secondary'
    assert client.model == 'primary'


def test_all_503_bounded_and_no_secret(clock, monkeypatch):
    request = Mock(return_value={'kind':'response','status':503})
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    client = GeminiClient('secret-key', 'a', fallback_models=('a','b','b','c','d'))
    with pytest.raises(AppError, match='a → b → c') as exc:
        client.generate('prompt', Analysis, URL)
    assert request.call_count == 3 and clock.sleeps == [1, 2]
    assert client.last_model is None and 'secret-key' not in str(exc.value)


@pytest.mark.parametrize('response', [
    {'kind':'response','status':code} for code in (400,401,402,403,404,429,500,504)
] + [{'kind':'timeout'}, {'kind':'connection'}, {'kind':'invalid'},
     {'kind':'response','status':200,'payload':{'status':'incomplete'}}])
def test_non503_does_not_switch(clock, monkeypatch, response):
    request = Mock(return_value=response)
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    client = GeminiClient('fake', 'a', fallback_models=('b',))
    with pytest.raises(AppError):
        client.generate('prompt', Analysis, URL)
    assert request.call_count == 1 and not clock.sleeps and client.last_model is None


def test_timeout_budget_exhausted_before_fallback(clock, monkeypatch):
    def request(*args):
        clock.now = 29.5
        return {'kind':'response','status':503}
    request = Mock(side_effect=request)
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    with pytest.raises(AppError, match='대기 제한'):
        GeminiClient('fake','a',timeout_seconds=30,fallback_models=('b',)).generate('x', Analysis, URL)
    assert request.call_count == 1 and not clock.sleeps


def test_text_planning_does_not_switch(clock, monkeypatch):
    request = Mock(return_value={'kind':'response','status':503})
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    with pytest.raises(AppError):
        GeminiClient('fake','a',fallback_models=('b',)).generate('x', Analysis)
    request.assert_called_once()


def test_fallback_saved_exported_reused_and_force_preserves_on_error(tmp_path, clock, monkeypatch):
    repo = Repository(tmp_path / 'db.sqlite')
    sample = sample_videos()[0]
    fk = repo.save_video(sample.model_copy(update={'source':'youtube','url':URL}))
    row = repo.videos('youtube')[0]
    request = Mock(side_effect=[{'kind':'response','status':503}, success()])
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    client = GeminiClient('fake','a',fallback_models=('b',))
    result, cached = analyze(repo, row, 'live', client)
    assert not cached and repo.cached_analysis(fk, 'b', PROMPT_VERSION).model_dump() == result.model_dump()
    assert repo.cached_analysis(fk, 'a', PROMPT_VERSION) is None
    assert research_records(repo.videos('youtube'))[0]['model'] == 'b'
    assert analyze(repo, row, 'live', client)[1] and request.call_count == 2
    assert client.last_model == 'b' and client.attempts == []
    request.side_effect = None
    request.return_value = {'kind':'response','status':503}
    with pytest.raises(AppError):
        analyze(repo, row, 'live', client, force=True)
    assert repo.cached_analysis(fk, 'b', PROMPT_VERSION).model_dump() == result.model_dump()


def test_batch_snapshot_and_success_model(tmp_path, clock, monkeypatch):
    repo = Repository(tmp_path / 'db.sqlite')
    fk = repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube','url':URL}))
    job_id = batch.create_job(repo, 'youtube', [fk], 'a', 30, 1, ('b',))
    job = batch.jobs(repo, 'youtube')[0]
    assert json.loads(job['fallback_models']) == ['b']
    monkeypatch.setattr(gemini, 'request_with_deadline', Mock(side_effect=[{'kind':'response','status':503}, success()]))
    batch.start(repo, job_id, 'fake')
    worker = batch.active(repo)
    if worker:
        worker[1].join(5)
    item = batch.items(repo, job_id)[0]
    assert item['status'] == 'succeeded' and item['model_used'] == 'b'
    assert batch.jobs(repo, 'youtube')[0]['status'] == 'completed'


def test_v4_migration_preserves_job_without_enabling_fallback(tmp_path):
    path = tmp_path / 'old.sqlite'
    repo = Repository(path)
    fk = repo.save_video(sample_videos()[0])
    job = batch.create_job(repo, 'demo', [fk], 'a')
    with repo.connect() as conn:
        conn.execute('ALTER TABLE analysis_jobs DROP COLUMN fallback_models')
        conn.execute('ALTER TABLE analysis_job_items DROP COLUMN model_used')
        conn.execute('PRAGMA user_version=4')
    repo = Repository(path)
    assert batch.jobs(repo, 'demo')[0]['fallback_models'] == '[]'
    assert batch.items(repo, job)[0]['video_fk'] == fk
    assert batch.items(repo, job)[0]['model_used'] == ''


def test_config_can_disable_fallback(monkeypatch):
    monkeypatch.setenv('GEMINI_FALLBACK_MODELS', '')
    assert settings().fallback_models == ()
    monkeypatch.setenv('GEMINI_FALLBACK_MODELS', ' a, b, ')
    assert settings().fallback_models == ('a','b')


def test_late_success_cannot_exceed_shared_deadline(clock, monkeypatch):
    calls = []
    def request(key, body, seconds):
        calls.append(seconds)
        clock.now += 20
        return {'kind':'response','status':503} if len(calls) == 1 else success()
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    client = GeminiClient('fake','a',timeout_seconds=30,fallback_models=('b','c'))
    with pytest.raises(AppError, match='대기 제한'):
        client.generate('x', Analysis, URL)
    assert calls == [30, 9] and client.last_model is None


def test_batch_all_models_fail_pauses_before_next_video(tmp_path, clock, monkeypatch):
    repo = Repository(tmp_path / 'db.sqlite')
    ids = [repo.save_video(v.model_copy(update={'source':'youtube','url':URL})) for v in sample_videos()[:2]]
    job = batch.create_job(repo, 'youtube', ids, 'a', 30, 1, ('b',))
    request = Mock(return_value={'kind':'response','status':503})
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    batch.start(repo, job, 'fake')
    worker = batch.active(repo)
    if worker:
        worker[1].join(5)
    assert request.call_count == 2
    assert [r['status'] for r in batch.items(repo, job)] == ['failed','pending']
    assert batch.jobs(repo, 'youtube')[0]['status'] == 'paused'


def test_ui_fallback_notice_and_disabled_job_snapshot(tmp_path, clock, monkeypatch):
    path = tmp_path / 'ui.db'
    for name, value in {'DATABASE_PATH':str(path), 'APP_MODE':'live', 'GEMINI_API_KEY':'fake',
                        'GEMINI_MODEL':'a', 'GEMINI_FALLBACK_MODELS':'b'}.items():
        monkeypatch.setenv(name, value)
    repo = Repository(path)
    repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube','url':URL}))
    request = Mock(side_effect=[{'kind':'response','status':503}, success()])
    monkeypatch.setattr(gemini, 'request_with_deadline', request)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    next(r for r in app.radio if r.label == '화면').set_value('영상 분석').run()
    next(b for b in app.button if b.label == '분석 실행 / 기존 결과 불러오기').click().run()
    assert not app.exception and request.call_count == 2
    assert any('사용 모델: b' in s.value for s in app.success)
    assert any(c.value == '분석 모델: b' for c in app.caption)
    next(r for r in app.radio if r.label == '화면').set_value('여러 영상 분석').run()
    next(c for c in app.checkbox if c.label == '영상 분석 모델 자동 전환').uncheck().run()
    next(c for c in app.checkbox if c.label == '필터 결과 전체 선택').check().run()
    next(b for b in app.button if b.label == '선택 영상으로 작업 저장').click().run()
    assert not app.exception
    assert batch.jobs(repo, 'youtube')[0]['fallback_models'] == '[]'
