import io
import json
import sys
import time
from unittest.mock import Mock

import pytest
import requests

from shortform.errors import AppError
from shortform.gemini import GeminiClient
from shortform.gemini_transport import run_bounded, request_with_deadline
from shortform.gemini_worker import main, request_result
from shortform.config import settings
from shortform.db import Repository
from shortform.demo import demo_analysis, sample_videos
from shortform.models import Analysis, PROMPT_VERSION
from shortform.services import analyze


def test_deadline_kills_worker_and_prevents_late_work(tmp_path):
    marker = tmp_path / 'late.txt'
    script = "import sys,time,pathlib; time.sleep(2); pathlib.Path(sys.argv[1]).write_text('late')"
    start = time.monotonic()
    with pytest.raises(AppError, match='대기 제한') as exc:
        run_bounded([sys.executable, '-c', script, str(marker)], b'secret-key', .4)
    assert time.monotonic() - start < 2
    assert 'secret-key' not in str(exc.value)
    time.sleep(2.1)
    assert not marker.exists()
    assert run_bounded([sys.executable, '-c', "print('next request works')"], b'', 5).strip() == b'next request works'


def test_worker_status_timeout_and_json_protocol(monkeypatch):
    session = Mock()
    session.post.side_effect = requests.Timeout('secret-key')
    assert request_result(session, 'secret-key', {}, 45) == {'kind':'timeout'}
    session.post.side_effect = None
    session.post.return_value.status_code = 503
    result = request_result(session, 'secret-key', {}, 45)
    assert result == {'kind':'response', 'status':503, 'payload':None}
    session.post.return_value.json.assert_not_called()
    assert session.post.call_args.kwargs['timeout'] == (10, 45)
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {'status':'completed'}
    monkeypatch.setattr('shortform.gemini_worker.requests.Session', lambda: Mock(
        __enter__=Mock(return_value=session), __exit__=Mock(return_value=False)))
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps({'api_key':'secret-key','body':{},'seconds':45})))
    output = io.StringIO()
    monkeypatch.setattr(sys, 'stdout', output)
    main()
    assert json.loads(output.getvalue())['payload']['status'] == 'completed'
    assert 'secret-key' not in output.getvalue()


def test_secret_sent_via_stdin_and_timeout_passed(monkeypatch):
    runner = Mock(return_value=b'{"kind":"response","status":200,"payload":{}}')
    monkeypatch.setattr('shortform.gemini_transport.run_bounded', runner)
    assert request_with_deadline('secret-key', {'model':'test'}, 60)['status'] == 200
    cmd, stdin, seconds = runner.call_args.args
    assert 'secret-key' not in ' '.join(cmd)
    assert json.loads(stdin)['api_key'] == 'secret-key' and seconds == 60


def test_deadline_keeps_cached_analysis_and_does_not_retry(tmp_path, monkeypatch):
    repo = Repository(tmp_path / 'db.sqlite')
    sample = sample_videos()[0]
    fk = repo.save_video(sample.model_copy(update={'source':'youtube', 'video_id':'abcdefghijk'}))
    old = demo_analysis(sample.model_dump())
    repo.save_analysis(fk, 'test', PROMPT_VERSION, old)
    request = Mock(side_effect=AppError('대기 제한 30초'))
    monkeypatch.setattr('shortform.gemini.request_with_deadline', request)
    client = GeminiClient('secret-key', 'test', timeout_seconds=30)
    assert analyze(repo, repo.videos('youtube')[0], 'live', client)[1]
    request.assert_not_called()
    with pytest.raises(AppError, match='대기 제한'):
        analyze(repo, repo.videos('youtube')[0], 'live', client, force=True)
    request.assert_called_once()
    assert repo.cached_analysis(fk, 'test', PROMPT_VERSION) == old


@pytest.mark.parametrize('code,word', [(503,'혼잡'), (402,'결제')])
def test_http_error_exits_without_retry(code, word):
    session = Mock()
    session.post.return_value.status_code = code
    with pytest.raises(AppError, match=word):
        GeminiClient('secret-key', 'test', session).generate('prompt', Analysis)
    session.post.assert_called_once()


@pytest.mark.parametrize('value,expected', [('bad',120), ('0',30), ('900',300), ('60',60)])
def test_timeout_configuration(monkeypatch, value, expected):
    monkeypatch.setenv('GEMINI_TIMEOUT_SECONDS', value)
    assert settings().gemini_timeout_seconds == expected


def test_ui_timeout_setting_and_error_keeps_report(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    path = tmp_path / 'ui.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'live')
    monkeypatch.setenv('GEMINI_API_KEY', 'fake-offline-key')
    monkeypatch.setenv('GEMINI_TIMEOUT_SECONDS', '120')
    repo = Repository(path)
    sample = sample_videos()[0]
    fk = repo.save_video(sample.model_copy(update={'source':'youtube', 'video_id':'abcdefghijk'}))
    repo.save_analysis(fk, 'previous-model', PROMPT_VERSION, demo_analysis(sample.model_dump()))
    request = Mock(side_effect=AppError('대기 제한 60초. 기존 결과를 유지합니다.'))
    monkeypatch.setattr('shortform.gemini.request_with_deadline', request)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    next(r for r in app.radio if r.label == '화면').set_value('영상 분석').run()
    next(n for n in app.number_input if n.label == 'Gemini 최대 대기 시간(초)').set_value(60).run()
    next(b for b in app.button if b.label == '분석 실행 / 기존 결과 불러오기').click().run()
    assert not app.exception and any('대기 제한' in e.value for e in app.error)
    assert 59 < request.call_args.args[2] <= 60
    assert any(h.value == '영상 분석 리포트' for h in app.subheader)
    assert repo.videos('youtube')[0]['model'] == 'previous-model'
