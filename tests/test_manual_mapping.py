import json
import sqlite3
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from shortform.db import Repository, now
from shortform.demo import demo_analysis, sample_videos
from shortform.errors import AppError
from shortform.export import research_records
from shortform.models import PROMPT_VERSION

CID_A = 'UC' + 'a' * 22
CID_B = 'UC' + 'b' * 22


def setup(tmp_path):
    repo = Repository(tmp_path / 'mapping.db')
    ids = []
    for i, sample in enumerate(sample_videos()[:3]):
        video = sample.model_copy(update={'source':'youtube', 'video_id':f'abcdefghij{i}',
            'url':f'https://www.youtube.com/watch?v=abcdefghij{i}',
            'channel_id':CID_A if i < 2 else CID_B, 'channel':'채널 A' if i < 2 else '채널 B'})
        ids.append(repo.save_video(video))
        repo.save_analysis(ids[-1], 'test-model', PROMPT_VERSION, demo_analysis(sample.model_dump()))
    repo.set_analysis_excluded([ids[1]], 'youtube', True)
    return repo, ids


def raw_records(repo):
    with repo.connect() as conn:
        return {name:[tuple(r) for r in conn.execute(f'SELECT * FROM {name} ORDER BY id')]
                for name in ('videos','analyses')}


def add_mapping(repo, cid, name, scope='direct'):
    with repo.connect() as conn:
        conn.execute('INSERT INTO channel_companies VALUES(?,?,?,?,?,?)',
                     (cid,name,scope,'기존 확인','mapping.csv',now()))


def test_one_video_links_whole_channel_future_videos_and_export(tmp_path):
    repo, ids = setup(tmp_path)
    before = raw_records(repo)
    assert repo.assign_channel_company([ids[0]], ' 신규 기업 ') == {'channels':1,'changed':1,'videos':2}
    assert raw_records(repo) == before
    rows = repo.videos('youtube')
    assert all(r['company_name'] == '신규 기업' for r in rows if r['channel_id'] == CID_A)
    assert next(r for r in rows if r['id'] == ids[2])['company_name'] == ''
    future = sample_videos()[0].model_copy(update={'source':'youtube','video_id':'newvideo123','channel_id':CID_A})
    repo.save_video(future)
    reopened = Repository(repo.path)
    assert reopened.videos('youtube')[0]['company_name'] == '신규 기업'
    exported = research_records(reopened.videos('youtube'))
    old = next(r for r in exported if r['video_id'] == 'abcdefghij0')
    assert old['company_name'] == '신규 기업' and old['report']
    assert old['mapping_status'] == '사용자 지정'
    assert old['mapping_file'] == '레퍼런스 관리에서 직접 연결'
    assert reopened.assign_channel_company([ids[0]], '신규 기업')['changed'] == 0


def test_replace_multiple_mappings_preserves_chosen_classification(tmp_path):
    repo, ids = setup(tmp_path)
    before = raw_records(repo)
    add_mapping(repo, CID_A, '기업 A', 'direct')
    add_mapping(repo, CID_A, '기업 B', 'indirect')
    add_mapping(repo, CID_B, '다른 기업')
    repo.assign_channel_company([ids[0]], '기업 B')
    assert raw_records(repo) == before
    row = next(r for r in repo.videos('youtube') if r['id'] == ids[0])
    assert row['company_candidates'] == ['기업 B'] and row['competitor_scope'] == 'indirect'
    assert next(r for r in repo.videos('youtube') if r['id'] == ids[2])['company_name'] == '다른 기업'
    repo.assign_channel_company([ids[0]], '새 기업')
    assert next(r for r in repo.videos('youtube') if r['id'] == ids[0])['competitor_scope'] == ''


def test_rejects_missing_demo_invalid_channel_and_blank_company(tmp_path):
    repo, ids = setup(tmp_path)
    demo_id = repo.save_video(sample_videos()[0])
    invalid_id = repo.save_video(sample_videos()[0].model_copy(update={'source':'youtube','video_id':'badchannel1','channel_id':''}))
    for selected, name in [([], '기업'), ([999], '기업'), ([ids[0],demo_id], '기업'),
                           ([ids[0],invalid_id], '기업'), ([ids[0]], '  '), ([ids[0]], '가'*201)]:
        with pytest.raises(AppError):
            repo.assign_channel_company(selected, name)
    assert repo.channel_mappings() == []


def test_stale_preview_rejected_without_overwriting(tmp_path):
    repo, ids = setup(tmp_path)
    add_mapping(repo, CID_A, '다른 화면에서 연결한 기업')
    with pytest.raises(AppError, match='기업 연결이'):
        repo.assign_channel_company([ids[0]], '새 기업',
            expected_channels={ids[0]:CID_A}, expected_links={CID_A:[]})
    with pytest.raises(AppError, match='채널 정보'):
        repo.assign_channel_company([ids[0]], '새 기업', expected_channels={ids[0]:CID_B})
    assert repo.channel_mappings()[0]['company_name'] == '다른 화면에서 연결한 기업'


def test_multiple_channels_update_atomically(tmp_path):
    repo, ids = setup(tmp_path)
    add_mapping(repo, CID_A, '원래 기업 A')
    add_mapping(repo, CID_B, '원래 기업 B')
    original = repo.channel_mappings()
    with repo.connect() as conn:
        conn.execute(f"""CREATE TRIGGER fail_mapping BEFORE INSERT ON channel_companies
                         WHEN NEW.channel_id='{CID_B}' BEGIN SELECT RAISE(ABORT,'test failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        repo.assign_channel_company(ids, '새 기업')
    assert repo.channel_mappings() == original


def control(elements, label):
    return next(e for e in elements if e.label == label)


def select_video(app, video_fk):
    editor = app.dataframe[0]
    position = editor.value['ID'].tolist().index(video_fk)
    key = editor.proto.id.split('-', 2)[2]
    app.session_state[key] = {'edited_rows':{position:{'선택':True}}, 'added_rows':[], 'deleted_rows':[]}
    app.run()


def test_live_ui_mapping_preview_filters_and_company_batch_selection(tmp_path, monkeypatch):
    repo, ids = setup(tmp_path)
    before = raw_records(repo)
    monkeypatch.setenv('DATABASE_PATH', str(repo.path))
    monkeypatch.setenv('APP_MODE','live')
    monkeypatch.setenv('GEMINI_API_KEY','')
    monkeypatch.setenv('YOUTUBE_API_KEY','')
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    control(app.radio,'화면').set_value('레퍼런스 관리').run()
    control(app.selectbox,'기업 연결 상태').set_value('미연결').run()
    select_video(app, ids[0])
    control(app.text_input,'새 기업명').set_value('경쟁사 A').run()
    preview = app.dataframe[1].value
    assert preview['저장된 영상 수'].tolist() == [2]
    control(app.button,'선택 채널에 기업 연결 저장').click().run()
    assert not app.exception and raw_records(repo) == before
    # Still filtering to unmapped: only the other channel remains.
    assert app.dataframe[0].value['ID'].tolist() == [ids[2]]
    control(app.selectbox,'기업 연결 상태').set_value('전체').run()
    control(app.selectbox,'기업 필터').set_value('경쟁사 A').run()
    assert len(app.dataframe[0].value) == 2
    control(app.radio,'화면').set_value('여러 영상 분석').run()
    control(app.selectbox,'대상 기업').set_value('경쟁사 A').run()
    # The excluded sibling remains linked but isn't offered for batch analysis.
    assert len(control(app.multiselect,'분석할 영상들').options) == 1


def test_ui_existing_company_change_requires_confirmation(tmp_path, monkeypatch):
    repo, ids = setup(tmp_path)
    add_mapping(repo, CID_A, '기업 A')
    add_mapping(repo, CID_A, '기업 B')
    monkeypatch.setenv('DATABASE_PATH',str(repo.path))
    monkeypatch.setenv('APP_MODE','live')
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py')).run()
    control(app.radio,'화면').set_value('레퍼런스 관리').run()
    control(app.selectbox,'기업 연결 상태').set_value('복수 기업 확인 필요').run()
    select_video(app,ids[0])
    control(app.selectbox,'연결할 기업').set_value('기업 A').run()
    assert control(app.button,'선택 채널에 기업 연결 저장').disabled
    confirm = '표시된 채널의 기존 기업 연결을 선택한 기업으로 변경합니다.'
    control(app.checkbox,confirm).check().run()
    control(app.selectbox,'연결할 기업').set_value('기업 B').run()
    assert control(app.button,'선택 채널에 기업 연결 저장').disabled
    control(app.checkbox,confirm).check().run()
    control(app.button,'선택 채널에 기업 연결 저장').click().run()
    assert not app.exception
    assert next(r for r in repo.videos('youtube') if r['id']==ids[0])['company_name']=='기업 B'
