from pathlib import Path

from streamlit.testing.v1 import AppTest

from shortform.db import Repository
from shortform.demo import sample_videos, demo_analysis
from shortform.models import PROMPT_VERSION
from shortform.youtube import YouTubeClient


TITLE = '안녕하세요 찾아가는 4차산업 과학체험전문 플레이테크입니다.'


def control(elements, label):
    return next(e for e in elements if e.label == label)


def setup(tmp_path, monkeypatch):
    path = tmp_path / 'titles.db'
    monkeypatch.setenv('DATABASE_PATH', str(path))
    monkeypatch.setenv('APP_MODE', 'live')
    monkeypatch.setenv('YOUTUBE_API_KEY', '')
    monkeypatch.setenv('GEMINI_API_KEY', '')
    # Even title, channel and date are identical: only video IDs differ.
    video = sample_videos()[0]
    videos = [video.model_copy(update={'source':'youtube','title':TITLE,'channel':'플레이테크',
                'video_id':f'abcdefghij{i}','url':f'https://www.youtube.com/watch?v=abcdefghij{i}',
                'channel_id':'UC'+'a'*22}) for i in range(3)]
    monkeypatch.setattr(YouTubeClient, 'search', lambda *args, **kwargs: videos)
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / 'app.py'), default_timeout=20).run()
    control(app.button,'영상 검색').click().run()
    return app, Repository(path), videos


def test_same_title_search_can_save_last_result_and_all_results(tmp_path, monkeypatch):
    app, repo, videos = setup(tmp_path, monkeypatch)
    picker = control(app.multiselect,'저장할 영상')
    assert len(set(picker.options)) == 3
    picker.set_value([videos[2].video_id]).run()
    assert control(app.multiselect,'저장할 영상').value == [videos[2].video_id]
    control(app.button,'선택 영상 저장').click().run()
    assert [r['video_id'] for r in repo.videos('youtube')] == [videos[2].video_id]
    row = repo.videos('youtube')[0]
    report = demo_analysis(sample_videos()[0].model_dump())
    repo.save_analysis(row['id'],'test',PROMPT_VERSION,report)
    control(app.multiselect,'저장할 영상').set_value([v.video_id for v in videos]).run()
    control(app.button,'선택 영상 저장').click().run()
    assert not app.exception
    assert {r['video_id'] for r in repo.videos('youtube')} == {v.video_id for v in videos}
    assert any('신규 2개 저장 · 기존 1개 정보 갱신' in s.value for s in app.success)
    assert repo.cached_analysis(row['id'],'test',PROMPT_VERSION) == report


def test_same_title_analysis_and_comparison_keep_selected_id(tmp_path, monkeypatch):
    app, repo, videos = setup(tmp_path, monkeypatch)
    ids = [repo.save_video(v) for v in videos]
    for fk, v in zip(ids, videos):
        report = demo_analysis(sample_videos()[0].model_dump()).model_copy(update={'report':f'고유 리포트 {v.video_id}'})
        repo.save_analysis(fk,'test',PROMPT_VERSION,report)
    control(app.radio,'화면').set_value('영상 분석').run()
    control(app.selectbox,'분석할 영상').set_value(ids[0]).run()
    assert control(app.selectbox,'분석할 영상').value == ids[0]
    assert len(set(control(app.selectbox,'분석할 영상').options)) == 3
    control(app.radio,'화면').set_value('레퍼런스 관리').run()
    control(app.multiselect,'비교할 영상 (최대 4개)').set_value([ids[0],ids[1]]).run()
    assert control(app.multiselect,'비교할 영상 (최대 4개)').value == [ids[0],ids[1]]
    assert not app.exception
