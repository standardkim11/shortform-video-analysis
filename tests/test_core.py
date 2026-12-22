import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
import requests

from shortform.db import Repository
from shortform.demo import demo_analysis, demo_plan, sample_videos
from shortform.errors import AppError
from shortform.export import export_csv
from shortform.gemini import GeminiClient
from shortform.models import PROMPT_VERSION, Analysis, Brief, validate_plan
from shortform.retrieval import KeywordRetriever
from shortform.services import analyze, create_plan, seed_demo
from shortform.youtube import YouTubeClient, duration_seconds, video_id


@pytest.fixture
def repo(tmp_path):
    return Repository(tmp_path / 'test.db')


@pytest.fixture
def brief():
    return Brief(objective='교육 서비스 소개', target='교사', duration=30, message='참여하는 교육을 소개합니다.')


@pytest.mark.parametrize('value', [
    'abcdefghijk', 'https://www.youtube.com/watch?v=abcdefghijk&t=4',
    'https://youtu.be/abcdefghijk?si=x', 'https://youtube.com/shorts/abcdefghijk',
    'https://m.youtube.com/watch?v=abcdefghijk', 'https://www.youtube.com/embed/abcdefghijk',
])
def test_url_normalization(value):
    assert video_id(value) == 'abcdefghijk'


@pytest.mark.parametrize('value', ['', 'https://youtube.com.evil.test/watch?v=abcdefghijk',
    'https://youtube.com@evil.test/watch?v=abcdefghijk', 'file:///abcdefghijk',
    'https://youtu.be/short', 'https://youtube.com/playlist?list=abcdefghijk',
    'https://youtu.be:bad/abcdefghijk'])
def test_url_rejects_invalid(value):
    with pytest.raises(AppError):
        video_id(value)


@pytest.mark.parametrize('value,expected', [('PT30S',30), ('PT1M2S',62), ('PT2H',7200), ('P1DT1H',90000)])
def test_duration(value, expected):
    assert duration_seconds(value) == expected


def test_demo_persistence_dedup_cache_and_isolation(repo, brief):
    assert seed_demo(repo) == 4
    assert seed_demo(repo) == 0
    row = repo.videos('demo')[0]
    result, cached = analyze(repo, row, 'demo')
    assert not cached
    assert analyze(repo, row, 'demo')[1]
    assert not analyze(repo, row, 'demo', force=True)[1]
    assert repo.videos('youtube') == []
    refs, docs = KeywordRetriever(repo).retrieve('교육', 'demo')
    assert refs and docs
    plan = create_plan(repo, brief, 'demo', refs, docs)
    assert plan.storyboard[-1].end == 30
    assert len(repo.plans('demo')) == 1
    assert repo.plans('youtube') == []
    reopened = Repository(repo.path)
    assert reopened.cached_analysis(row['id'], 'demo-template-v1', PROMPT_VERSION) == result
    repo.delete_video(row['id'])
    assert len(repo.videos('demo')) == 3
    assert repo.plans('demo') == []


def test_real_upsert_and_keyword_merge(repo):
    video = sample_videos()[0].model_copy(update={'source':'youtube', 'video_id':'abcdefghijk'})
    first = repo.save_video(video)
    second = repo.save_video(video.model_copy(update={'views':999, 'keywords':['추가']}))
    assert first == second
    row = repo.videos('youtube')[0]
    assert row['views'] == 999 and '추가' in row['keywords'] and '교육' in row['keywords']


def test_ttl_removes_expired_actual_only(repo):
    seed_demo(repo)
    old = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube', 'collected_at':old}))
    assert repo.purge_expired() == 1
    assert repo.videos('youtube') == []
    assert len(repo.videos('demo')) == 4


def test_documents_and_unrelated_query(repo):
    seed_demo(repo)
    for row in repo.videos('demo'):
        analyze(repo, row, 'demo')
    assert KeywordRetriever(repo).retrieve('아무관련없는단어', 'demo')[0] == []
    repo.save_document('youtube', '가이드', '사실1')
    repo.save_document('youtube', '가이드', '사실2')
    assert len(repo.documents('youtube')) == 1
    assert repo.documents('youtube')[0]['body'] == '사실2'


def test_csv_korean_nulls_and_formula_escape(repo):
    video = sample_videos()[0].model_copy(update={'title':'=HYPERLINK("bad")', 'likes':None})
    repo.save_video(video)
    csv = export_csv(repo.videos('demo'))
    assert csv.startswith(b'\xef\xbb\xbf')
    text = csv.decode('utf-8-sig')
    assert "'=HYPERLINK" in text and '가상 데모' in text


def test_plan_rejects_wrong_citation_and_timing(brief):
    plan = demo_plan(brief, [], [])
    from shortform.models import Citation
    plan.references = [Citation(reference_id=999, reason='bad')]
    with pytest.raises(ValueError):
        validate_plan(plan, 30, set())
    plan.references = []
    plan.storyboard[-1].end = 31
    with pytest.raises(ValueError):
        validate_plan(plan, 30, set())


def test_mixed_sources_rejected(repo, brief):
    seed_demo(repo)
    row = repo.videos('demo')[0]
    with pytest.raises(AppError):
        analyze(repo, row, 'live', Mock())
    with pytest.raises(AppError):
        create_plan(repo, brief, 'live', [row], [])


def response(payload, status=200):
    value = Mock(status_code=status)
    value.json.return_value = payload
    return value


def test_youtube_search_contract_and_missing_stats():
    session = Mock()
    session.get.side_effect = [response({'items':[{'id':{'videoId':'abcdefghijk'}}]}), response({'items':[
        {'id':'abcdefghijk','snippet':{'title':'교육','channelTitle':'채널','publishedAt':'2026-01-01T00:00:00Z',
                                     'thumbnails':{'high':{'url':'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'}}},
         'contentDetails':{'duration':'PT30S'},'statistics':{'viewCount':'12'}}]})]
    client = YouTubeClient('secret', session)
    videos = client.search('교육')
    assert videos[0].likes is None and videos[0].comments is None
    assert videos[0].views == 12 and videos[0].source == 'youtube'
    assert videos[0].thumbnail_url == 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'
    assert session.get.call_args_list[0].kwargs['params']['type'] == 'video'
    assert session.get.call_args_list[1].kwargs['params']['part'] == 'snippet,statistics,contentDetails'


@pytest.mark.parametrize('status', [400,401,403,429,500])
def test_api_errors_do_not_leak_key(status):
    session = Mock()
    session.get.return_value = response({}, status)
    with pytest.raises(AppError) as error:
        YouTubeClient('top-secret', session).search('교육')
    assert 'top-secret' not in str(error.value)
    session.post.return_value = response({}, status)
    with pytest.raises(AppError):
        GeminiClient('top-secret', 'model', session).generate('prompt', Analysis)


def test_timeout_and_unavailable_video():
    session = Mock()
    session.get.side_effect = requests.Timeout('contains secret URL')
    with pytest.raises(AppError, match='연결'):
        YouTubeClient('key', session).search('교육')
    session.get.side_effect = None
    session.get.return_value = response({'items':[]})
    with pytest.raises(AppError, match='공개 영상'):
        YouTubeClient('key', session).from_url('abcdefghijk')
    session.post.side_effect = requests.Timeout('secret')
    with pytest.raises(AppError, match='시간'):
        GeminiClient('key', 'model', session).generate('x', Analysis)


def test_missing_keys():
    with pytest.raises(AppError, match='YOUTUBE_API_KEY'):
        YouTubeClient('').search('교육')
    with pytest.raises(AppError, match='GEMINI_API_KEY'):
        GeminiClient('', 'model').generate('x', Analysis)


def test_gemini_video_json_contract():
    session = Mock()
    video = sample_videos()[0].model_dump()
    expected = demo_analysis(video)
    session.post.return_value = response({'status':'completed', 'steps':[
        {'type':'thought', 'content':[{'type':'text','text':'ignore this internal content'}]},
        {'type':'model_output', 'content':[{'type':'text','text':expected.model_dump_json()}]},
    ]})
    client = GeminiClient('secret', 'test-model', session)
    actual = client.generate('prompt', Analysis, 'https://www.youtube.com/watch?v=abcdefghijk')
    assert actual == expected
    body = session.post.call_args.kwargs['json']
    assert body['store'] is False
    assert body['input'][1]['type'] == 'video'
    assert body['response_format']['mime_type'] == 'application/json'


@pytest.mark.parametrize('payload', [
    {'status':'completed', 'steps':[]}, {'status':'incomplete'},
    {'status':'completed', 'steps':[{'type':'model_output','content':[{'type':'text','text':'not json'}]}]},
    {'status':'completed', 'steps':[{'type':'model_output','content':[{'type':'text','text':'{}'}]}]},
])
def test_invalid_gemini_output(payload):
    session = Mock()
    session.post.return_value = response(payload)
    with pytest.raises(AppError):
        GeminiClient('key', 'model', session).generate('x', Analysis)


def test_actual_analysis_cache_and_failed_response_not_saved(repo):
    video = sample_videos()[0]
    result = demo_analysis(video.model_dump())
    repo.save_video(video.model_copy(update={'source':'youtube'}))
    row = repo.videos('youtube')[0]
    client = Mock(model='mock-model')
    client.analyze.return_value = result
    assert analyze(repo, row, 'live', client)[1] is False
    assert analyze(repo, row, 'live', client)[1] is True
    assert client.analyze.call_count == 1
    client.model = 'different-model'
    client.analyze.side_effect = AppError('실패')
    with pytest.raises(AppError):
        analyze(repo, row, 'live', client)
    assert repo.cached_analysis(row['id'], 'different-model', PROMPT_VERSION) is None
