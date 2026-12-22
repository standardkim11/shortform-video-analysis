import io
import json
import threading
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from shortform import batch
from shortform.db import Repository, now
from shortform.demo import sample_videos, demo_analysis
from shortform.errors import AppError
from shortform.export import research_bundle, research_records
from shortform.gemini import GeminiClient
from shortform.models import PROMPT_VERSION
from shortform.services import analyze


def setup(tmp_path, text):
    repo = Repository(tmp_path / 'responses.db')
    fk = repo.save_video(sample_videos()[0].model_copy(update={
        'source':'youtube', 'video_id':'abcdefghijk', 'collected_at':now()}))
    session = Mock()
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {'status':'completed', 'steps':[
        {'type':'thought', 'content':[{'type':'text','text':'NEVER_STORE_THOUGHT'}]},
        {'type':'model_output', 'content':[{'type':'text','text':text}]}]}
    client = GeminiClient('test-secret-key', 'test-model', session, fallback_models=('fallback',))
    return repo, fk, client, session


@pytest.mark.parametrize('payload', [
    {'report':'짧은 리포트'},
    {'report':'리포트', 'hook':{'text':'질문형 도입', 'status':'잘못된 분류', 'evidence':123}},
    {'report':'리포트', 'marketing':'잘못된 자료형', 'takeaways':42},
    {'report':'리포트', 'marketing':{'memes':{'text':'밈 관찰'}, 'attention_points':[42]}},
    {'report':'리포트', 'timeline':[{'start':0,'end':999,'description':'장면','evidence':'시점'}]},
    {'report':'리포트', 'timeline':[{'start':0,'end':10,'description':'장면','evidence':'시점'},
                               {'start':5,'end':15,'description':'중복','evidence':'시점'}]},
    {'report':'리포트', 'timeline':[{'start':'00:00','end':'00:05','description':'장면','evidence':'시점'}]},
])
def test_column_errors_never_discard_report_or_trigger_retry(tmp_path, payload):
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    repo,fk,client,session = setup(tmp_path, raw)
    value,cached = analyze(repo, repo.videos('youtube')[0], 'live', client)
    assert not cached and value.report == payload['report']
    row = Repository(repo.path).videos('youtube')[0]
    assert row['raw_response'] == raw
    record = research_records([row])[0]
    assert record['report'] == payload['report'] and record['raw_response'] == raw
    assert record['hook_status'] is None and record['hook_evidence'] is None
    assert record['timeline_json'] is None
    if isinstance(payload.get('hook'), dict):
        assert record['hook_text'] == '질문형 도입'
    assert analyze(repo,row,'live',client)[1]
    assert client.last_model == 'test-model'
    session.post.assert_called_once()


@pytest.mark.parametrize('raw', [
    '  첫 문단.\r\n\r\n두 번째 문단. ~~취소선 없이~~ <script>내용</script>  ',
    '{"report":"중간에 끊긴 JSON',
    '```json\n{"report":"임의로 고치지 않는 응답"}\n```',
    '["예상과 다른 목록 응답"]',
    '{"report": null, "hook": "문자열 형태"}',
])
def test_unstructured_output_preserved_and_exported_verbatim(tmp_path, raw):
    repo,fk,client,session = setup(tmp_path,raw)
    analyze(repo,repo.videos('youtube')[0],'live',client)
    row = repo.videos('youtube')[0]
    assert row['analysis']['report'] == raw
    with zipfile.ZipFile(io.BytesIO(research_bundle([row],[]))) as archive:
        record = json.loads(archive.read('analysis.jsonl'))
        assert record['report'] == raw and record['raw_response'] == raw
        assert 'NEVER_STORE_THOUGHT' not in archive.read('analysis.jsonl').decode()
        assert record['analysis_status'] == 'ai_unreviewed'
        assert not any(k.startswith('review_') for k in record)


def test_valid_response_keeps_exact_text_and_exports_fields(tmp_path):
    payload = demo_analysis(sample_videos()[0].model_dump()).model_dump()
    payload['report'] = '  ' + payload['report'] + '\r\n '
    raw = json.dumps(payload,ensure_ascii=False,indent=4)
    repo,fk,client,session = setup(tmp_path,raw)
    analyze(repo,repo.videos('youtube')[0],'live',client)
    row = repo.videos('youtube')[0]
    record = research_records([row])[0]
    assert record['report'] == payload['report'] and record['raw_response'] == raw
    assert record['hook_text'] == payload['hook']['text']
    assert record['marketing_memes_text'] == payload['marketing']['memes']['text']
    assert json.loads(record['timeline_json']) == payload['timeline']


def test_duration_validation_only_empties_timeline(tmp_path):
    payload = demo_analysis(sample_videos()[0].model_dump()).model_dump()
    payload['timeline'][-1]['end'] = 601
    raw = json.dumps(payload,ensure_ascii=False)
    repo,fk,client,_ = setup(tmp_path,raw)
    analyze(repo,repo.videos('youtube')[0],'live',client)
    record = research_records(repo.videos('youtube'))[0]
    assert record['timeline_json'] is None and record['hook_text'] == payload['hook']['text']
    assert record['report'] == payload['report'] and record['raw_response'] == raw


def test_transport_failure_leaves_saved_response_unchanged(tmp_path):
    raw = '{"report":"기존 리포트"}'
    repo,fk,client,session = setup(tmp_path,raw)
    analyze(repo,repo.videos('youtube')[0],'live',client)
    session.post.return_value.status_code = 429
    with pytest.raises(AppError):
        analyze(repo,repo.videos('youtube')[0],'live',client,force=True)
    assert repo.videos('youtube')[0]['raw_response'] == raw


def test_raw_response_removed_with_video_and_keys_redacted(tmp_path):
    repo,fk,client,_ = setup(tmp_path,'리포트 test-secret-key')
    analyze(repo,repo.videos('youtube')[0],'live',client)
    assert repo.videos('youtube')[0]['raw_response'] == '리포트 [API_KEY_REDACTED]'
    repo.delete_video(fk)
    with repo.connect() as conn:
        assert conn.execute('SELECT count(*) FROM analysis_responses').fetchone()[0] == 0


def test_batch_continues_with_saved_reports_and_reuses_them(tmp_path):
    repo,fk,client,session = setup(tmp_path,'{"report":"항목이 없어도 저장하는 리포트"}')
    second = repo.save_video(sample_videos()[1].model_copy(update={'source':'youtube','collected_at':now()}))
    job_id = batch.create_job(repo,'youtube',[fk,second],'test-model',30,1)
    job = batch.jobs(repo,'youtube')[0]
    job['interval_seconds'] = 0  # No artificial waiting in a synchronous unit test.
    batch.run_job(repo,job,client,threading.Event())
    assert batch.jobs(repo,'youtube')[0]['status'] == 'completed'
    assert all(r['status'] == 'succeeded' for r in batch.items(repo,job_id))
    assert session.post.call_count == 2
    next_id = batch.create_job(repo,'youtube',[fk,second],'test-model',30,1)
    batch.run_job(repo,batch.jobs(repo,'youtube')[0],client,threading.Event())
    assert all(r['status'] == 'cached' for r in batch.items(repo,next_id))
    assert session.post.call_count == 2


def test_partial_report_ui_and_library_export_remain_usable(tmp_path, monkeypatch):
    raw = '{"report":"첫 문단입니다.\\n\\n두 번째 문단입니다.","hook":{"text":"질문형 도입"}}'
    repo,fk,client,_ = setup(tmp_path,raw)
    analyze(repo,repo.videos('youtube')[0],'live',client)
    monkeypatch.setenv('DATABASE_PATH',str(repo.path))
    monkeypatch.setenv('APP_MODE','live')
    monkeypatch.setenv('YOUTUBE_API_KEY','')
    monkeypatch.setenv('GEMINI_API_KEY','')
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    next(r for r in app.radio if r.label=='화면').set_value('영상 분석').run()
    assert not app.exception
    assert any(h.value=='영상 분석 리포트' for h in app.subheader)
    assert not any('검토 필요' in str(h.value) for h in app.subheader)
    next(r for r in app.radio if r.label=='화면').set_value('레퍼런스 관리').run()
    next(c for c in app.checkbox if c.label=='분석 완료 영상만 보기').check().run()
    assert not app.exception
    assert any('Jupyter' in d.label for d in app.get('download_button'))


def test_intermediate_drafts_migrate_without_deleting_legacy_analysis(tmp_path):
    repo,fk,_,_ = setup(tmp_path,'')
    with repo.connect() as conn:
        conn.execute('''CREATE TABLE analysis_drafts (
            video_fk INTEGER,model TEXT,prompt_version TEXT,raw_text TEXT,error TEXT,created_at TEXT)''')
        conn.execute('INSERT INTO analysis_drafts VALUES(?,?,?,?,?,?)',
                     (fk,'test-model',PROMPT_VERSION,'받았던 리포트','기존 진단',now()))
        conn.execute('PRAGMA user_version=7')
    reopened = Repository(repo.path)
    assert reopened.videos('youtube')[0]['raw_response'] == '받았던 리포트'
    assert reopened.cached_analysis(fk,'test-model',PROMPT_VERSION).report == '받았던 리포트'
    with Repository(repo.path).connect() as conn:
        assert conn.execute('SELECT count(*) FROM analysis_responses').fetchone()[0] == 1
