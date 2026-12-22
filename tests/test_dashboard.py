from html.parser import HTMLParser
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from shortform.dashboard import format_count, format_date, format_duration, overview_html
from shortform.db import Repository
from shortform.demo import demo_analysis, sample_videos
from shortform.models import PROMPT_VERSION
from shortform.thumbnails import safe_thumbnail_url, select_thumbnail

ROOT = Path(__file__).resolve().parents[1]


def test_thumbnail_selection_and_missing_values():
    assert select_thumbnail(None) == ''
    assert select_thumbnail({}) == ''
    assert select_thumbnail({
        'maxres': {'url':'https://invalid.example/a.jpg'},
        'high': {'url':'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'},
        'default': {'url':'https://i.ytimg.com/vi/abcdefghijk/default.jpg'},
    }) == 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg'
    assert safe_thumbnail_url('http://i.ytimg.com/vi/abcdefghijk/default.jpg').startswith('https://')


@pytest.mark.parametrize('url', [
    'javascript:alert(1)', 'data:image/svg+xml,unsafe',
    'https://i.ytimg.com.evil.test/a.jpg', 'https://user:pass@i.ytimg.com/a.jpg',
    'https://i.ytimg.com:bad/a.jpg', 'https://localhost/a.jpg',
])
def test_thumbnail_rejects_other_hosts_and_unsafe_urls(url):
    assert safe_thumbnail_url(url) == ''


def test_v1_database_migration_preserves_video_and_analysis(tmp_path):
    path = tmp_path / 'legacy.db'
    repo = Repository(path)
    video = sample_videos()[0]
    video_fk = repo.save_video(video)
    analysis = demo_analysis(video.model_dump())
    repo.save_analysis(video_fk, 'demo-template-v1', PROMPT_VERSION, analysis)
    with repo.connect() as conn:
        conn.execute('ALTER TABLE videos DROP COLUMN thumbnail_url')
        conn.execute('PRAGMA user_version=1')
    migrated = Repository(path)
    row = migrated.videos('demo')[0]
    assert row['id'] == video_fk and row['title'] == video.title
    assert row['thumbnail_url'] == '' and row['analysis']['report'] == analysis.report
    assert migrated.cached_analysis(video_fk, 'demo-template-v1', PROMPT_VERSION)
    # Reopening is idempotent; URL writes persist.
    migrated.save_video(video.model_copy(update={'thumbnail_url':'https://i.ytimg.com/vi/abcdefghijk/default.jpg'}))
    reopened = Repository(path)
    assert reopened.videos('demo')[0]['thumbnail_url'].endswith('/default.jpg')
    with reopened.connect() as conn:
        assert conn.execute('PRAGMA user_version').fetchone()[0] == 8


def test_snapshot_formatting_distinguishes_missing_and_zero():
    assert format_count(None) == '미제공'
    assert format_count(0) == '0'
    assert format_count(1234567) == '1,234,567'
    assert format_date('2026-12-13T16:00:00+00:00', True) == '2026.12.14 01:00 KST'
    assert format_date('bad') == '미확인'
    assert format_duration(25) == '0:25'
    assert format_duration(3661) == '1:01:01'
    assert format_duration(0) == '길이 미확인'


def test_overview_escapes_titles_and_shows_missing_thumbnail():
    row = sample_videos()[0].model_dump()
    row.update(source='youtube', title='<script>bad()</script> 0~3초 / 3~10초', thumbnail_url='javascript:bad()')
    html = overview_html(row)
    assert '&lt;script&gt;' in html and '<script>' not in html
    assert '0~3초 / 3~10초' in html and '<del>' not in html
    assert '썸네일 미수집' in html and '분석 전' in html
    assert '가상 썸네일' not in html


def test_overview_renders_api_thumbnail_and_offline_demo():
    row = sample_videos()[0].model_dump()
    assert '실제 영상 이미지가 아닌 화면 예시' in overview_html(row)
    assert '<img ' not in overview_html(row)
    row.update(source='youtube', thumbnail_url='https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg')
    urls = []
    class Images(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == 'img':
                urls.append(dict(attrs)['src'])
    Images().feed(overview_html(row))
    assert urls == [row['thumbnail_url']]


def control(elements, label):
    return next(e for e in elements if e.label == label)


def test_selected_video_metrics_change_and_missing_values_remain(tmp_path, monkeypatch):
    path = tmp_path / 'dashboard.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'demo')
    repo = Repository(path)
    first = repo.save_video(sample_videos()[0])
    third = repo.save_video(sample_videos()[2].model_copy(update={'views':0}))
    app = AppTest.from_file(str(ROOT / 'app.py')).run()
    control(app.radio, '화면').set_value('영상 분석').run()
    assert not app.exception and len(app.dataframe) == 0
    control(app.selectbox, '분석할 영상').set_value(third).run()
    assert [m.value for m in app.metric] == ['0', '미제공', '18']
    control(app.selectbox, '분석할 영상').set_value(first).run()
    assert [m.value for m in app.metric] == ['12,500', '420', '32']


def test_refresh_failure_keeps_saved_dashboard_and_report(tmp_path, monkeypatch):
    path = tmp_path / 'live.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'live')
    monkeypatch.setenv('YOUTUBE_API_KEY', '')
    monkeypatch.setenv('GEMINI_API_KEY', '')
    repo = Repository(path)
    sample = sample_videos()[0]
    video = sample.model_copy(update={'source':'youtube', 'video_id':'abcdefghijk',
                                     'url':'https://www.youtube.com/watch?v=abcdefghijk'})
    video_fk = repo.save_video(video)
    repo.save_analysis(video_fk, 'test', PROMPT_VERSION, demo_analysis(sample.model_dump()))
    app = AppTest.from_file(str(ROOT / 'app.py')).run()
    control(app.radio, '화면').set_value('영상 분석').run()
    control(app.button, '영상 정보 갱신').click().run()
    assert not app.exception
    assert any('YOUTUBE_API_KEY' in e.value for e in app.error)
    assert [m.value for m in app.metric] == ['12,500', '420', '32']
    assert any(h.value == '영상 분석 리포트' for h in app.subheader)
