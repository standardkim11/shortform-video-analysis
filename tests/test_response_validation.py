import json
from unittest.mock import Mock

import pytest

from shortform.db import Repository
from shortform.demo import demo_analysis, sample_videos
from shortform.errors import AppError
from shortform.gemini import GeminiClient
from shortform.models import AnalysisResponse, PROMPT_VERSION
from shortform.services import analyze


def client_with_text(text):
    session = Mock()
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {'status':'completed','steps':[
        {'type':'model_output','content':[{'type':'text','text':text}]}]}
    return GeminiClient('secret-api-key','test-model',session, fallback_models=('fallback',)), session


@pytest.mark.parametrize('field,value,path,reason', [
    ('report','짧음','report','최소 길이'),
    ('report',None,'report','문자열'),
    ('hook',{'text':'비공개 원문','status':'확신','evidence':'비공개 근거'},'hook.status','분류값'),
    ('timeline',[{'start':0,'end':0,'description':'장면','evidence':'근거'}],'timeline[0].end','최솟값'),
    ('timeline',[{'start':4,'end':3,'description':'장면','evidence':'근거'}],'timeline[0]','종료 시간'),
])
def test_validation_reports_field_and_reason_without_content(field,value,path,reason):
    payload=demo_analysis(sample_videos()[0].model_dump()).model_dump()
    payload[field]=value
    client, session=client_with_text(json.dumps(payload,ensure_ascii=False))
    with pytest.raises(AppError) as exc:
        client.generate('prompt',AnalysisResponse,'https://youtu.be/abcdefghijk')
    message=str(exc.value)
    assert path in message and reason in message
    assert all(secret not in message for secret in ('secret-api-key','비공개 원문','비공개 근거'))
    assert session.post.call_count == 1 and client.last_model is None


def test_missing_field_and_empty_list_are_distinct():
    payload=demo_analysis(sample_videos()[0].model_dump()).model_dump()
    del payload['hook']['evidence']
    payload['marketing']['attention_points']=[]
    client, _=client_with_text(json.dumps(payload,ensure_ascii=False))
    with pytest.raises(AppError) as exc:
        client.generate('prompt',AnalysisResponse)
    message=str(exc.value)
    assert 'hook.evidence: 필수 항목 누락' in message
    assert 'marketing.attention_points: 목록의 항목 수' in message


def test_invalid_json_diagnostic_does_not_echo_raw_response():
    client, session=client_with_text('{"report": "sensitive raw content')
    with pytest.raises(AppError,match='JSON 문법') as exc:
        client.generate('prompt',AnalysisResponse)
    assert 'sensitive raw content' not in str(exc.value)
    session.post.assert_called_once()


@pytest.mark.parametrize('payload', [
    None,
    {'status':'completed','steps':None},
    {'status':'completed','steps':['sensitive content']},
    {'status':'completed','steps':[{'type':'model_output','content':None}]},
    {'status':'completed','steps':[{'type':'model_output','content':[None]}]},
    {'status':'completed','steps':[{'type':'model_output','content':[{'type':'text','text':42}]}]},
])
def test_envelope_errors_distinguished_from_result_schema(payload):
    client, session=client_with_text('')
    session.post.return_value.json.return_value=payload
    with pytest.raises(AppError,match='응답 구조 오류') as exc:
        client.generate('prompt',AnalysisResponse)
    assert 'sensitive content' not in str(exc.value)
    session.post.assert_called_once()


def test_schema_mismatch_saves_new_report_and_preserves_legacy_record_without_retry(tmp_path):
    repo=Repository(tmp_path/'db.sqlite')
    sample=sample_videos()[0]
    fk=repo.save_video(sample.model_copy(update={'source':'youtube'}))
    old=demo_analysis(sample.model_dump())
    repo.save_analysis(fk,'test-model',PROMPT_VERSION,old)
    payload=old.model_dump()
    del payload['marketing']
    payload['report']='  새로 받은 리포트입니다.\n\n앞뒤 공백도 보존합니다.  '
    raw=json.dumps(payload,ensure_ascii=False)
    client,session=client_with_text(raw)
    value,cached=analyze(repo,repo.videos('youtube')[0],'live',client,force=True)
    assert not cached and value.report==payload['report']
    row=repo.videos('youtube')[0]
    assert row['raw_response']==raw and row['analysis']['report']==payload['report']
    assert 'marketing: 필수 항목 누락' in row['field_notes']
    assert analyze(repo,row,'live',client)[1] is True
    with repo.connect() as conn:
        saved=conn.execute('SELECT result_json FROM analyses WHERE video_fk=?',(fk,)).fetchone()[0]
    assert json.loads(saved)==old.model_dump()
    session.post.assert_called_once()
