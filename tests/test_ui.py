from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


def control(elements, label):
    return next(e for e in elements if e.label == label)


def test_demo_ui_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'ui.db'))
    monkeypatch.setenv('APP_MODE', 'demo')
    monkeypatch.setenv('YOUTUBE_API_KEY', '')
    monkeypatch.setenv('GEMINI_API_KEY', '')
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=20).run()
    assert not app.exception
    control(app.button, '영상 검색').click().run()
    assert len(app.dataframe) == 1
    app.multiselect[0].set_value(['demo_001']).run()
    control(app.button, '선택 영상 저장').click().run()
    assert not app.exception
    control(app.button, '데모 샘플 4개 불러오기').click().run()
    control(app.radio, '화면').set_value('영상 분석').run()
    control(app.button, '분석 실행 / 기존 결과 불러오기').click().run()
    assert not app.exception
    assert any(x.value == '영상 분석 리포트' for x in app.subheader)
    assert len(app.dataframe) == 0  # Selected video uses a dashboard instead of a table.
    assert [x.label for x in app.metric] == ['조회수', '좋아요', '댓글']
    assert not any(x.value == '시간대별 영상 구성' for x in app.markdown)
    control(app.button, '분석 실행 / 기존 결과 불러오기').click().run()
    assert any('재사용' in x.value for x in app.success)
    control(app.radio, '화면').set_value('레퍼런스 관리').run()
    app.multiselect[0].set_value([1, 2]).run()
    assert not app.exception
    control(app.radio, '화면').set_value('AI 콘텐츠 기획').run()
    control(app.button, '기획안 생성').click().run()
    assert not app.exception
    assert 'plan' in app.session_state
    app.chat_input[0].set_value('질문형으로 수정해 주세요').run()
    assert not app.exception
    assert len(app.session_state['chat']) == 1
    control(app.radio, '화면').set_value('기업 정보').run()
    control(app.text_input, '자료 제목 (같은 제목으로 저장하면 갱신)').set_value('테스트 가이드')
    control(app.text_area, '자료 본문 · 사실, 출처 URL, 확인일, 브랜드 지침').set_value('친근한 존댓말을 사용합니다.')
    control(app.button, '기업 자료 저장').click().run()
    assert not app.exception
    control(app.radio, '데이터 모드').set_value('실제 API 모드').run()
    assert 'plan' not in app.session_state
    assert app.metric[0].value == '0'
    control(app.radio, '화면').set_value('영상 검색').run()
    control(app.button, '영상 검색').click().run()
    assert any('YOUTUBE_API_KEY' in e.value for e in app.error)
    assert not app.exception
