import sqlite3

import streamlit as st

from shortform.config import settings
from shortform.db import Repository
from shortform.errors import AppError
from shortform.gemini import GeminiClient
from shortform.import_ui import import_page
from shortform.batch_ui import batch_page
from shortform.batch import active as active_batch, pause as pause_batch
from shortform.services import seed_demo
from shortform.ui import analysis_page, company_page, library_page, planning_page, search_page
from shortform.youtube import YouTubeClient

st.set_page_config(page_title='필메프 · 숏폼 스튜디오', page_icon='🎬', layout='wide')
st.markdown('''<style>
    .block-container {padding-top:2rem; max-width:1440px;}
    [data-testid="stSidebar"] {background:#f3f5fa;}
    h1,h2,h3 {letter-spacing:-0.035em;}
    [data-testid="stMetric"] {border:1px solid #e4e8ef; border-radius:12px; padding:12px;}
    .analysis-prose {max-width:850px; font-size:1.04rem; line-height:1.95; word-break:keep-all; overflow-wrap:anywhere;}
    .analysis-prose p {margin:0 0 1.35em; white-space:pre-wrap;}
    article.analysis-report {max-width:760px; font-size:1.0625rem; line-height:1.9;}
    article.analysis-report p {margin:0 0 1.6rem; line-height:inherit; white-space:normal;}
    article.analysis-report p:last-child {margin-bottom:0;}
</style>''', unsafe_allow_html=True)
config = settings()
gemini_timeout = config.gemini_timeout_seconds
fallback_models = config.fallback_models

with st.sidebar:
    st.subheader('작업 공간')
    selected_mode = st.radio('데이터 모드', ['데모 모드', '실제 API 모드'], index=0 if config.mode == 'demo' else 1)
    mode = 'demo' if selected_mode == '데모 모드' else 'live'
    scope = 'demo' if mode == 'demo' else 'youtube'
    if st.session_state.get('_mode') != mode:
        for key in ('search_results', 'plan', 'brief', 'plan_refs', 'chat'):
            st.session_state.pop(key, None)
        st.session_state['_mode'] = mode
    page = st.radio('화면', ['영상 검색', 'CSV 가져오기', '영상 분석', '여러 영상 분석', '레퍼런스 관리', 'AI 콘텐츠 기획', '기업 정보'])
    st.divider()
    if mode == 'live':
        st.caption('YouTube 키: ' + ('등록됨' if config.youtube_key else '미등록'))
        st.caption('Gemini 키: ' + ('등록됨' if config.gemini_key else '미등록'))
        st.caption('모델: ' + config.model)
        with st.expander('503 오류 시 대체 모델'):
            enabled = st.checkbox('영상 분석 모델 자동 전환', value=bool(config.fallback_models))
            fallback_text = st.text_input('대체 모델 ID (쉼표로 구분, 최대 2개)', ','.join(config.fallback_models), disabled=not enabled)
            fallback_models = tuple(m.strip() for m in fallback_text.split(',') if m.strip()) if enabled else ()
            st.caption('503일 때만 순서대로 한 번씩 전환합니다. 기본 모델을 포함해 최대 3회이며 전체 대기 제한을 공유합니다. 모델별 요금·권한이 적용됩니다. 기획에는 적용하지 않습니다.')
        gemini_timeout = st.number_input('Gemini 최대 대기 시간(초)', min_value=30, max_value=300,
                                        value=config.gemini_timeout_seconds, step=10,
                                        help='새 분석·기획 요청에 적용합니다. 제한에 도달하면 로컬 요청 작업을 종료합니다. 실행 중 변경은 적용되지 않습니다.')
    st.caption('로컬 SQLite 저장 · 외부 API는 버튼 실행 시 호출')

if page == '영상 분석':
    st.title('영상 분석')
    st.caption('선택한 영상의 기본 정보와 반응 수치를 살펴보고, 콘텐츠의 특징을 분석하세요.')
else:
    st.title('필메프 · 숏폼 스튜디오')
    st.caption('GLOBEPOINT × 콘텐츠 제작 프로젝트  |  조사에서 기획까지, 한 공간에서')

try:
    repo = Repository(config.db_path)
    running_batch = active_batch(repo)
    if running_batch:
        st.sidebar.info(f'여러 영상 분석 작업 #{running_batch[0]} 실행 중')
        if st.sidebar.button('대기열 일시정지 요청'):
            pause_batch(repo)
            st.sidebar.caption('현재 영상 처리 후 멈춥니다.')
    removed = repo.purge_expired()
    if removed:
        for key in ('search_results', 'plan', 'plan_refs', 'brief', 'chat'):
            st.session_state.pop(key, None)
        st.info(f'보관 기한이 지난 실제 영상 {removed}개와 연결된 분석·기획을 정리했습니다.')
    if mode == 'demo':
        st.info('DEMO · 가상 영상·통계·분석을 사용합니다. 실제 API를 호출하지 않습니다.')
        if st.sidebar.button('데모 샘플 4개 불러오기'):
            added = seed_demo(repo)
            st.sidebar.success(f'{added}개 추가 완료')
    else:
        st.caption('LIVE · 공개 YouTube 정보와 Gemini 결과를 사용합니다. API 사용 요금과 할당량이 적용될 수 있습니다.')
    rows = repo.videos(scope)
    if page == '영상 분석':
        st.sidebar.caption(f"현재 라이브러리 · 영상 {len(rows)}개 / 분석 {sum(bool(r['analysis']) for r in rows)}개")
    else:
        c1, c2, c3 = st.columns(3)
        c1.metric('저장된 레퍼런스', len(rows))
        c2.metric('분석 완료', sum(bool(r['analysis']) for r in rows))
        c3.metric('기업 자료', len(repo.documents(scope)))
        st.divider()
    youtube = YouTubeClient(config.youtube_key)
    gemini = GeminiClient(config.gemini_key, config.model, timeout_seconds=gemini_timeout, fallback_models=fallback_models)
    if page == '영상 검색':
        search_page(repo, mode, youtube)
    elif page == 'CSV 가져오기':
        import_page(repo, scope)
    elif page == '영상 분석':
        analysis_page(repo, scope, mode, gemini, youtube)
    elif page == '여러 영상 분석':
        batch_page(repo, scope, gemini)
    elif page == '레퍼런스 관리':
        library_page(repo, scope, youtube)
    elif page == 'AI 콘텐츠 기획':
        planning_page(repo, scope, mode, gemini)
    else:
        company_page(repo, scope)
except AppError as exc:
    st.error(str(exc))
except (sqlite3.Error, OSError):
    st.error('로컬 저장소에 접근할 수 없습니다. DATABASE_PATH, 파일 권한, 디스크 공간을 확인해 주세요.')

st.divider()
st.caption('정량 통계와 AI 해석은 별도 정보입니다. 기획과 분석은 사람의 검토를 거쳐 사용하세요.')
