import io
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from shortform.csv_import import read_csv, parse_mappings, parse_videos, company_link
from shortform.db import Repository
from shortform.demo import demo_analysis, sample_videos
from shortform.errors import AppError
from shortform.export import research_bundle
from shortform.models import PROMPT_VERSION

CID = 'UC' + 'a' * 22
VID = 'abcdefghijk'


def record(**changes):
    row = dict(video_id=VID, channel_id=CID, title='체험 영상',
               published_at='2026-01-01T00:00:00Z',
               collected_at=datetime.now(timezone.utc).isoformat(),
               duration_seconds='30', view_count='1250', like_count='', comment_count='0')
    row.update(changes)
    return row


def mapping(names=('기업A',)):
    return parse_mappings(pd.DataFrame([dict(channel_id=CID, company_name=name, scope='direct',
                                             mapping_status='전기수 검수') for name in names]))


def test_csv_encoding_aliases_and_empty_statistics():
    row = record()
    row['video_views'] = row.pop('view_count')
    row['video_published_at'] = row.pop('published_at')
    row['video_collected_at'] = row.pop('collected_at')
    for encoding in ('utf-8-sig', 'cp949'):
        parsed = parse_videos(read_csv(pd.DataFrame([row]).to_csv(index=False).encode(encoding)))
        assert not parsed.errors
        v = parsed.videos[0]
        assert v.title == '체험 영상' and v.views == 1250 and v.likes is None and v.comments == 0
        assert v.channel_id == CID


def test_import_rejections_and_duplicates():
    row = record()
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    rows = [row, row.copy(), record(video_id='bad'), record(video_id='bcdefghijkl', collected_at=old),
            record(video_id='cdefghijklm', source='demo'), record(video_id='defghijklmn', view_count='-1'),
            record(video_id='efghijklmno', video_url='https://youtu.be/zzzzzzzzzzz'),
            record(video_id='fghijklmnop', collected_at='2026-12-17')]
    parsed = parse_videos(pd.DataFrame(rows).fillna(''))
    assert len(parsed.videos) == 1 and parsed.duplicates == 1 and len(parsed.errors) == 6
    conflict = parse_videos(pd.DataFrame([row, dict(row, title='다른 내용')]))
    assert not conflict.videos and len(conflict.errors) == 1


def test_bad_csv_and_mapping():
    for data in (b'', b'a,a\n1,2', b'\xff\xff\xff'):
        with pytest.raises(AppError):
            read_csv(data)
    with pytest.raises(AppError):
        parse_mappings(pd.DataFrame([dict(company_name='A', channel_id='invalid')]))
    assert parse_mappings(pd.DataFrame([dict(company_name='A', channel_id='')])) == []


def test_exact_mapping_no_ai_and_no_row_multiplication(tmp_path):
    repo = Repository(tmp_path / 'db.sqlite')
    videos = parse_videos(pd.DataFrame([record()])).videos
    assert company_link(CID, [])['company_link_status'] == '미연결'
    repo.import_dataset(videos, mapping(('A', 'B')), 'videos.csv', 'mapping.csv')
    rows = repo.videos('youtube')
    assert len(rows) == 1 and rows[0]['company_name'] == ''
    assert rows[0]['company_candidates'] == ['A', 'B']
    assert rows[0]['company_link_status'] == '복수 기업 · 확인 필요'
    repo.import_dataset(videos, mapping(('B',)), 'videos.csv', 'corrected.csv')
    row = Repository(repo.path).videos('youtube')[0]
    assert row['company_name'] == 'B' and row['competitor_scope'] == 'direct'
    assert row['mapping_file'] == 'corrected.csv'
    repo.save_video(sample_videos()[0])
    assert repo.videos('demo')[0]['company_name'] == ''


def test_reimport_preserves_analysis_newer_metadata_and_api_refresh_link(tmp_path):
    repo = Repository(tmp_path / 'db.sqlite')
    video = parse_videos(pd.DataFrame([record()])).videos[0]
    repo.import_dataset([video], mapping(), 'v.csv', 'm.csv')
    fk = repo.videos('youtube')[0]['id']
    report = demo_analysis(sample_videos()[0].model_dump())
    repo.save_analysis(fk, 'test', PROMPT_VERSION, report)
    older = video.model_copy(update={'views':1, 'collected_at':(datetime.now(timezone.utc) - timedelta(days=1)).isoformat()})
    counts = repo.import_dataset([older], [], 'old.csv', '')
    assert counts['kept'] == 1
    row = repo.videos('youtube')[0]
    assert row['views'] == 1250 and row['analysis']['report'] == report.report
    repo.save_video(video.model_copy(update={'views':555, 'channel_id':''}))
    assert repo.videos('youtube')[0]['company_name'] == '기업A'


def test_import_rolls_back_mapping_and_earlier_rows_on_identity_conflict(tmp_path):
    repo = Repository(tmp_path / 'db.sqlite')
    video = parse_videos(pd.DataFrame([record()])).videos[0]
    repo.import_dataset([video], mapping(), 'v.csv', 'm.csv')
    with pytest.raises(ValueError):
        repo.import_dataset([video.model_copy(update={'video_id':'bcdefghijkl'}),
                             video.model_copy(update={'channel_id':'UC' + 'b' * 22})], mapping(('wrong',)), 'v.csv', 'm.csv')
    rows = repo.videos('youtube')
    assert len(rows) == 1 and rows[0]['company_name'] == '기업A'


def test_export_jupyter_roundtrip_preserves_ids_nulls_and_prose(tmp_path):
    repo = Repository(tmp_path / 'db.sqlite')
    video = parse_videos(pd.DataFrame([record(video_id='-abcdefghij', title='=bad()')])).videos[0]
    repo.import_dataset([video], mapping(), 'v.csv', 'm.csv')
    row = repo.videos('youtube')[0]
    report = demo_analysis(sample_videos()[0].model_dump())
    repo.save_analysis(row['id'], 'test-model', PROMPT_VERSION, report)
    repo.import_dataset(parse_videos(pd.DataFrame([record(video_id='bcdefghijkl')])).videos, [], 'v.csv', '')
    payload = research_bundle(repo.videos('youtube'), repo.channel_mappings())
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        df = pd.read_json(io.BytesIO(z.read('analysis.jsonl')), lines=True, dtype=False, convert_dates=False)
        item = df.set_index('video_id').loc['-abcdefghij']
        assert item['title'] == '=bad()' and item['company_name'] == '기업A'
        assert item['report'] == report.report and item['hook_status'] == report.hook.status
        assert item['prompt_version'] == PROMPT_VERSION and item['analysis_status'] == 'ai_unreviewed'
        assert pd.isna(item['likes']) and item['comments'] == 0
        assert len(json.loads(item['timeline_json'])) == len(report.timeline)
        assert df.set_index('video_id').loc['bcdefghijkl']['analysis_status'] == 'not_analyzed'
        assert "'=bad()" in z.read('analysis.csv').decode('utf-8-sig')
        merged = pd.DataFrame({'video_id':['-abcdefghij']}).merge(df, on='video_id', validate='one_to_one')
        assert len(merged) == 1


def test_schema_v2_upgrade_keeps_existing_analysis(tmp_path):
    repo = Repository(tmp_path / 'old.db')
    video = sample_videos()[0]
    fk = repo.save_video(video)
    report = demo_analysis(video.model_dump())
    repo.save_analysis(fk, 'demo-template-v1', PROMPT_VERSION, report)
    with repo.connect() as conn:
        conn.execute('ALTER TABLE videos DROP COLUMN channel_id')
        conn.execute('PRAGMA user_version=2')
    reopened = Repository(repo.path)
    row = reopened.videos('demo')[0]
    assert row['analysis']['report'] == report.report and row['channel_id'] == ''


def test_import_screen_modes_and_library_company_filter(tmp_path, monkeypatch):
    path = tmp_path / 'ui.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'demo')
    monkeypatch.setenv('GEMINI_API_KEY', '')
    monkeypatch.setenv('YOUTUBE_API_KEY', '')
    repo = Repository(path)
    repo.import_dataset(parse_videos(pd.DataFrame([record()])).videos, mapping(), 'v.csv', 'm.csv')
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    next(r for r in app.radio if r.label == '화면').set_value('CSV 가져오기').run()
    assert any('실제 API 모드' in w.value for w in app.warning)
    next(r for r in app.radio if r.label == '데이터 모드').set_value('실제 API 모드').run()
    assert not app.exception
    next(r for r in app.radio if r.label == '화면').set_value('레퍼런스 관리').run()
    next(r for r in app.selectbox if r.label == '기업 필터').set_value('기업A').run()
    assert not app.exception and len(app.dataframe[0].value) == 1
    assert any(d.label == 'Jupyter 분석 데이터 ZIP 내보내기' for d in app.get('download_button'))


def test_csv_upload_preview_save_and_read_report(tmp_path, monkeypatch):
    import streamlit as st
    class Upload(io.BytesIO):
        def __init__(self, data, name):
            super().__init__(data)
            self.name = name
    path = tmp_path / 'upload.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'live')
    monkeypatch.setenv('YOUTUBE_API_KEY', '')
    monkeypatch.setenv('GEMINI_API_KEY', '')
    videos = Upload(pd.DataFrame([record(), record(video_id='bad')]).to_csv(index=False).encode(), 'videos.csv')
    companies = Upload(pd.DataFrame(mapping()).to_csv(index=False).encode(), 'companies.csv')
    monkeypatch.setattr(st, 'file_uploader', lambda label, **kwargs: videos if label.startswith('영상 CSV') else companies)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    next(r for r in app.radio if r.label == '화면').set_value('CSV 가져오기').run()
    assert not app.exception and len(app.dataframe) == 2
    assert Repository(path).videos('youtube') == []  # Preview does not write.
    next(b for b in app.button if b.label == '정상 영상 1개 가져오기').click().run()
    assert not app.exception and any('저장 완료' in s.value for s in app.success)
    repo = Repository(path)
    row = repo.videos('youtube')[0]
    assert row['company_name'] == '기업A'
    report = demo_analysis(sample_videos()[0].model_dump())
    repo.save_analysis(row['id'], 'test-model', PROMPT_VERSION, report)
    next(r for r in app.radio if r.label == '화면').set_value('영상 분석').run()
    assert not app.exception and len(app.dataframe) == 0
    assert any(h.value == '영상 분석 리포트' for h in app.subheader)
