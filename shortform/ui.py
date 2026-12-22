import json
import hashlib

import pandas as pd
import streamlit as st

from .demo import sample_videos
from .dashboard import original_url, show_video_dashboard
from .errors import AppError
from .export import export_csv, research_bundle
from .models import Brief, Plan
from .reporting import prose_html
from .retrieval import KeywordRetriever
from .services import analyze, create_plan
from .youtube import video_id
from .batch import active as batch_active, delete_references
from .mapping_ui import mapping_editor
from .responses import report_text

SOURCE_LABEL = {'demo': '가상 데모', 'youtube': 'YouTube API'}


def video_option_label(video):
    """Widget labels must uniquely identify videos even when titles repeat."""
    return f"{video['title']} · {video['channel']} · {video['published_at'][:10]} · ID: {video['video_id']}"


def video_table(rows):
    return pd.DataFrame([{
        'ID': r.get('id', r['video_id']), '제목': r['title'], '채널': r['channel'],
        '게시일': r['published_at'][:10], '조회수': r['views'], '좋아요': r['likes'],
        '댓글': r['comments'], '길이(초)': r['duration_seconds'],
        '출처': SOURCE_LABEL[r['source']], '수집 시각(UTC)': r['collected_at'],
        '기업': r.get('company_name', ''), '기업 연결': r.get('company_link_status', '미연결'),
        '분석 상태': '분석 저장됨' if r.get('analysis') else '분석 전',
    } for r in rows])


def show_prose(text: str):
    st.html(prose_html(text))


def show_analysis(value):
    st.subheader('영상 분석 리포트')
    st.caption('영상에서 관찰한 표현과 마케팅 관점의 해석입니다. 예상 타깃과 반응은 가설이며 성과의 원인을 단정하지 않습니다.')
    data = value if isinstance(value, dict) else value.model_dump()
    if not data.get('report') and not data.get('marketing'):
        st.caption('기존 분석을 문단으로 표시했습니다. 밈·마케팅 관점의 새 분석은 API를 다시 연결한 뒤 분석을 실행하면 추가됩니다.')
    st.html(prose_html(report_text(data), auto_paragraphs=True))


def show_plan(plan, references):
    st.subheader(plan.concept)
    st.markdown('**제목 후보**')
    for title in plan.titles:
        show_prose(title)
    st.dataframe(pd.DataFrame([s.model_dump() for s in plan.storyboard]).rename(columns={
        'start':'시작(초)', 'end':'종료(초)', 'scene':'장면', 'narration':'대본·나레이션',
        'production':'촬영·제작 방향', 'subtitle':'자막'}), hide_index=True, use_container_width=True)
    st.markdown('**SNS 게시 문구**')
    show_prose(plan.caption)
    show_prose(' '.join(plan.hashtags))
    st.markdown('**참고한 레퍼런스와 적용 근거**')
    lookup = {r['id']: r for r in references}
    if not plan.references:
        st.caption('인용된 레퍼런스가 없습니다. 입력한 목적과 기업 자료에 기반한 제안입니다.')
    for citation in plan.references:
        row = lookup.get(citation.reference_id)
        if row:
            show_prose(f"{row['title']} — {citation.reason}")
            if row['source'] == 'youtube':
                st.link_button('참고 영상 열기', row['url'])
        else:
            show_prose(f'레퍼런스 #{citation.reference_id} (삭제 또는 만료됨) — {citation.reason}')
    st.markdown('**제작 전 확인 사항**')
    for text in plan.checks:
        show_prose(text)


def search_page(repo, mode, youtube):
    st.header('영상 검색')
    st.write('키워드로 찾거나 URL을 입력하고, 분석할 영상을 라이브러리에 저장하세요.')
    with st.form('search_form'):
        query = st.text_input('검색 키워드', '교육')
        c1, c2, c3 = st.columns(3)
        order = c1.selectbox('검색 정렬', ['관련도', '최신순', '조회수순'])
        short = c2.checkbox('짧은 영상 우선', value=True)
        limit = c3.selectbox('검색 개수', [10, 20, 50], index=1)
        submitted = st.form_submit_button('영상 검색', type='primary')
    if submitted:
        if not query.strip():
            raise AppError('검색 키워드를 입력해 주세요.')
        with st.spinner('영상을 찾고 있습니다…'):
            if mode == 'demo':
                videos = [v for v in sample_videos() if query.casefold() in ' '.join([v.title, v.channel, *v.keywords]).casefold()]
                if order != '관련도':
                    videos.sort(key=lambda v: v.published_at if order == '최신순' else (v.views or 0), reverse=True)
            else:
                videos = youtube.search(query, {'관련도':'relevance', '최신순':'date', '조회수순':'viewCount'}[order], short, limit)
        st.session_state.search_results = videos
    st.caption('짧은 영상 검색은 Shorts 여부를 판별하지 않습니다. 길이 필터를 추가로 적용할 수 있습니다. 검색은 최대 50개이며 페이지 추가 조회는 초기 버전에서 제공하지 않습니다.')
    with st.form('url_form'):
        url = st.text_input('YouTube 영상 URL 또는 ID', placeholder='https://www.youtube.com/shorts/…')
        if st.form_submit_button('URL 영상 불러오기'):
            if mode == 'demo':
                if url.strip() in ('demo_001','demo_002','demo_003','demo_004'):
                    st.session_state.search_results = [v for v in sample_videos() if v.video_id == url.strip()]
                else:
                    video_id(url)
                    raise AppError('데모에서는 실제 URL을 수집하지 않습니다. demo_001~demo_004를 입력하거나 실제 API 모드로 전환하세요.')
            else:
                with st.spinner('공개 영상 정보를 수집하고 있습니다…'):
                    st.session_state.search_results = [youtube.from_url(url)]
    if mode == 'demo':
        st.caption('URL 입력 흐름 예시: demo_001. 실제 YouTube URL이 아닌 가상 식별자입니다.')
    results = st.session_state.get('search_results', [])
    if results:
        max_duration = st.number_input('결과 최대 길이(초, 0이면 전체)', min_value=0, max_value=86400, value=180)
        min_views = st.number_input('최소 조회수', min_value=0, value=0, step=100)
        results = [v for v in results if (not max_duration or v.duration_seconds <= max_duration) and
                   (min_views == 0 or (v.views is not None and v.views >= min_views))]
        st.dataframe(video_table([v.model_dump() for v in results]), hide_index=True, use_container_width=True)
        labels = {v.video_id: video_option_label(v.model_dump()) for v in results}
        selected = st.multiselect('저장할 영상', [v.video_id for v in results],
                                  format_func=labels.__getitem__)
        if st.button('선택 영상 저장', disabled=not selected):
            existing = {r['video_id'] for r in repo.videos('demo' if mode == 'demo' else 'youtube')}
            selected_ids = set(selected)
            for video in results:
                if video.video_id in selected_ids:
                    repo.save_video(video)
            added = len(selected_ids - existing)
            st.success(f'신규 {added}개 저장 · 기존 {len(selected_ids & existing)}개 정보 갱신. 제목이 같아도 영상 ID가 다르면 별도로 저장합니다.')
    elif submitted:
        st.info('검색 결과가 없습니다. 데모에서는 교육, 교사, 체험 등의 키워드를 사용해 보세요.')


def analysis_page(repo, scope, mode, gemini, youtube):
    rows = repo.videos(scope)
    if not rows:
        st.info('영상 검색에서 영상을 저장하거나 사이드바에서 데모 샘플을 불러오세요.')
        return
    labels = {r['id']: video_option_label(r) for r in rows}
    chosen = st.selectbox('분석할 영상', [r['id'] for r in rows], format_func=labels.__getitem__)
    row = next(r for r in rows if r['id'] == chosen)
    show_video_dashboard(row)
    st.caption('기업: ' + (row.get('company_name') or '미확정') + ' · ' + row.get('company_link_status', '미연결') + ' (등록된 채널 ID 기준)')
    if len(row.get('company_candidates', [])) > 1:
        show_prose('같은 채널에 연결된 기업: ' + ', '.join(row['company_candidates']))
    notice = st.session_state.pop('_analysis_notice', None)
    if notice and notice[0] == chosen:
        st.success(notice[1])
    if scope == 'youtube':
        links = st.columns(2)
        url = original_url(row)
        if url:
            links[0].link_button('YouTube 원본 보기 ↗', url)
        if links[1].button('영상 정보 갱신', help='YouTube API로 최신 수치와 썸네일을 가져옵니다.'):
            try:
                video = youtube.from_url(row['url'])
                repo.save_video(video)
                st.rerun()
            except AppError as exc:
                st.error(str(exc))
    with st.container(border=True):
        st.markdown('**이 영상의 표현과 마케팅 포인트 살펴보기**')
        st.caption('동일한 분석 기준의 저장 결과는 재사용합니다.' +
                   (' 새 분석은 공개 영상 URL을 Gemini에 전송하며 API 사용량이 발생합니다.' if scope == 'youtube' else ' 데모 분석은 API를 호출하지 않습니다.'))
        force = st.checkbox('기존 결과를 무시하고 다시 분석', value=False)
        if batch_active(repo):
            st.caption('여러 영상 분석이 진행 중입니다. 저장된 글은 아래에서 볼 수 있고, 개별 재분석은 작업 일시정지 후 실행하세요.')
        if row.get('analysis_excluded'):
            st.info('분석 대상에서 제외한 영상입니다. 기존 리포트는 아래에서 볼 수 있으며, 새 분석은 레퍼런스 관리에서 복원한 뒤 실행하세요.')
        if st.button('분석 실행 / 기존 결과 불러오기', type='primary', disabled=bool(batch_active(repo)) or bool(row.get('analysis_excluded'))):
            try:
                with st.spinner(f'분석 결과를 확인하고 있습니다… (최대 {gemini.timeout_seconds}초)', show_time=True):
                    result, cached = analyze(repo, row, mode, gemini, force)
                st.session_state['_analysis_notice'] = (chosen, '저장된 결과를 재사용했습니다. API를 호출하지 않았습니다.'
                                                        if cached else ('분석 결과를 저장했습니다.' +
                                                        (f' 사용 모델: {gemini.last_model} · 시도 순서: {" → ".join(gemini.attempts)}' if mode != 'demo' else '')))
                st.rerun()
            except AppError as exc:
                st.error(str(exc))
    if row['analysis']:
        value = row['analysis']
        show_analysis(value)
        st.download_button('분석 글 다운로드', report_text(value).encode('utf-8-sig'),
                           f'analysis_{row["video_id"]}.txt', 'text/plain')
        st.caption(f"분석 모델: {row.get('model') or ('demo-template-v1' if mode == 'demo' else gemini.model)}")
        if row.get('raw_response'):
            with st.expander('응답 원문 및 내보내기 안내'):
                st.caption('리포트는 그대로 저장됩니다. 항목별 컬럼은 읽을 수 있는 값만 사용하며, 누락되거나 형식이 다른 값은 비워 둡니다.')
                if row.get('field_notes'):
                    show_prose(row['field_notes'])
                st.download_button('받은 응답 원문 다운로드', row['raw_response'].encode('utf-8-sig'),
                                   f'response_{row["video_id"]}.txt', 'text/plain')
    else:
        st.info('아직 분석 전인 영상입니다. 분석을 실행하면 특징적인 장면, 밈, 마케팅 포인트를 글로 확인할 수 있습니다.')


def library_page(repo, scope, youtube):
    st.header('레퍼런스 관리')
    notice = st.session_state.pop('_library_notice', None)
    if notice:
        st.success(notice)
    rows = repo.videos(scope)
    c1, c2, c3 = st.columns(3)
    query = c1.text_input('제목·키워드·분석 검색')
    content_type = c2.selectbox('콘텐츠 유형', ['전체'] + sorted({r['content_type'] for r in rows if r['content_type']}))
    channel = c3.selectbox('채널', ['전체'] + sorted({r['channel'] for r in rows}))
    company = st.selectbox('기업 필터', ['전체'] + sorted({name for r in rows for name in r.get('company_candidates', [])}))
    link_status = st.selectbox('기업 연결 상태', ['전체', '연결됨', '미연결', '복수 기업 확인 필요'])
    only_analyzed = st.checkbox('분석 완료 영상만 보기', value=False)
    eligibility = st.selectbox('분석 대상 상태', ['전체', '분석 대상만', '제외한 영상만'])
    filtered = [r for r in rows if (not query or query.casefold() in json.dumps(r, ensure_ascii=False).casefold())
                and (content_type == '전체' or r['content_type'] == content_type)
                and (channel == '전체' or r['channel'] == channel)
                and (company == '전체' or company in r.get('company_candidates', []))
                and (link_status == '전체'
                     or (link_status == '미연결' and not r.get('company_candidates'))
                     or (link_status == '연결됨' and len(r.get('company_candidates', [])) == 1)
                     or (link_status == '복수 기업 확인 필요' and len(r.get('company_candidates', [])) > 1))
                and (not only_analyzed or r['analysis'])
                and (eligibility == '전체' or bool(r.get('analysis_excluded')) == (eligibility == '제외한 영상만'))]
    st.caption(f"저장된 영상 {len(rows)}개 · 제외 {sum(bool(r.get('analysis_excluded')) for r in rows)}개 · 필터 결과 {len(filtered)}개")
    if not filtered:
        st.info('표시할 레퍼런스가 없습니다.')
        return
    order = st.selectbox('목록 정렬', ['저장순', '조회수순', '최신 게시순'])
    if order != '저장순':
        filtered.sort(key=lambda r: (r['views'] or 0) if order == '조회수순' else r['published_at'], reverse=True)
    # Selection belongs to stable video IDs, and resets when filters/order/status change.
    signature = hashlib.sha256(json.dumps([(r['id'], bool(r.get('analysis_excluded'))) for r in filtered]).encode()).hexdigest()[:16]
    key = f"reference_selection_{scope}_{signature}_{st.session_state.get('_library_selection_revision', 0)}"
    select_all = st.checkbox('현재 목록 전체 선택', key=key + '_all')
    st.caption('전체 선택은 현재 필터에 맞는 모든 영상에 적용됩니다. 현재 모드의 레퍼런스를 전부 삭제하려면 검색을 비우고 모든 필터를 전체로 설정하며, 분석 완료 영상만 보기를 해제하세요.')
    table = video_table(filtered).set_index('ID', drop=False)
    table.insert(0, '선택', select_all)
    table.insert(1, '분석 대상', ['제외' if r.get('analysis_excluded') else '대상' for r in filtered])
    edited = st.data_editor(table, hide_index=True, width='stretch', num_rows='fixed',
                            column_config={'선택': st.column_config.CheckboxColumn('선택', default=False)},
                            disabled=[c for c in table.columns if c != '선택'] + ['_index'],
                            key=key + ('_checked' if select_all else '_unchecked'))
    checked = set(edited.index[edited['선택'].fillna(False)].tolist()) & {r['id'] for r in filtered}
    checked_rows = [r for r in filtered if r['id'] in checked]
    st.caption(f'체크한 영상 {len(checked)}개 · 제외·복원은 영상과 기존 분석을 보존합니다. 영구 삭제는 아래 삭제 영역에서 실행하세요.')
    exclude_col, restore_col = st.columns(2)
    exclude = exclude_col.button('선택 영상 분석 대상에서 제외', disabled=not any(not r.get('analysis_excluded') for r in checked_rows))
    restore = restore_col.button('선택 영상 분석 대상으로 복원', disabled=not any(r.get('analysis_excluded') for r in checked_rows))
    if exclude or restore:
        changed = repo.set_analysis_excluded(checked, scope, exclude)
        st.session_state['_library_notice'] = f"{changed}개 영상을 분석 대상에서 제외했습니다." if exclude else f"{changed}개 영상을 분석 대상으로 복원했습니다."
        st.session_state['_library_selection_revision'] = st.session_state.get('_library_selection_revision', 0) + 1
        st.rerun()
    st.caption('제외 상태는 앱 재시작·CSV 재가져오기·영상 정보 갱신 후에도 유지됩니다. 이미 분석 중인 요청은 완료될 수 있습니다.')
    mapping_editor(repo, scope, rows, checked_rows)
    with st.container(border=True):
        st.markdown('**선택 영상 삭제**')
        st.caption(f'삭제 대상 {len(checked)}개 · 선택한 영상과 연결된 분석·기획 기록을 로컬 저장소에서 영구 삭제합니다. 원본 CSV 파일과 YouTube 영상은 삭제하지 않습니다.')
        # Approval belongs to the exact selection, not just the number of rows.
        delete_signature = hashlib.sha256(json.dumps(sorted(checked)).encode()).hexdigest()[:16]
        confirm_delete = st.checkbox('선택한 영상과 연결된 분석·기획 기록의 영구 삭제를 확인했습니다.',
                                     key=key + '_delete_' + delete_signature, disabled=not checked)
        running = bool(batch_active(repo))
        if running:
            st.caption('여러 영상 분석을 일시정지하고 현재 영상 처리가 끝난 뒤 삭제할 수 있습니다.')
        if st.button('선택 영상 삭제', disabled=not checked or not confirm_delete or running):
            try:
                deleted = delete_references(repo, scope, checked)
            except AppError as exc:
                st.error(str(exc))
            else:
                for state_key in ('plan', 'plan_refs', 'brief', 'chat', '_analysis_notice'):
                    st.session_state.pop(state_key, None)
                st.session_state['_library_notice'] = f'{deleted}개 영상과 연결된 분석·기획 기록을 삭제했습니다.'
                st.session_state['_library_selection_revision'] = st.session_state.get('_library_selection_revision', 0) + 1
                st.rerun()
    st.download_button('현재 결과와 분석 CSV 내보내기', export_csv(filtered), 'references.csv', 'text/csv')
    st.download_button('Jupyter 분석 데이터 ZIP 내보내기', research_bundle(filtered, repo.channel_mappings()),
                       'research_dataset.zip', 'application/zip')
    st.caption('내보내기는 체크한 영상이 아닌 현재 필터 결과 전체에 적용됩니다. 분석 대상만 내보내려면 분석 대상 상태 필터를 사용하세요. Jupyter ZIP에는 제외 여부(analysis_excluded)도 포함됩니다.')
    comparison_labels = {r['id']: video_option_label(r) for r in filtered}
    selected = st.multiselect('비교할 영상 (최대 4개)', [r['id'] for r in filtered],
                              format_func=comparison_labels.__getitem__)
    comparison = [r for r in filtered if r['id'] in selected]
    if len(comparison) > 4:
        st.info('비교 화면에는 처음 4개를 표시합니다.')
    if comparison:
        cols = st.columns(min(4, len(comparison)))
        for col, row in zip(cols, comparison[:4]):
            with col:
                show_prose(row['title'])
                st.caption(SOURCE_LABEL[row['source']])
                st.write(f"조회수: {row['views'] if row['views'] is not None else '미제공'}")
                if row['analysis']:
                    value = row['analysis']
                    show_prose(report_text(value).split('\n\n')[0])
                    with st.expander('전체 분석 글'):
                        show_analysis(value)
                else:
                    st.caption('분석 전')


def planning_page(repo, scope, mode, gemini):
    st.header('AI 콘텐츠 기획')
    st.write('제작 목적을 입력하면 저장된 분석을 검색하고 기업 자료와 함께 기획안을 만듭니다.')
    if mode == 'demo':
        st.info('데모는 입력값을 반영한 고정 템플릿입니다. 자유로운 대화 수정과 브랜드 문맥 해석은 실제 Gemini 모드에서 실행됩니다.')
    else:
        st.caption('생성 시 입력한 목적·요청, 검색된 정성 분석, 등록 기업 자료, 이전 기획안이 Gemini에 전송됩니다.')
    with st.form('brief_form'):
        objective = st.text_input('제작 목적', '교육 서비스 인지도 높이기', max_chars=1000)
        target = st.text_input('타깃 시청자', '새로운 수업 도구를 찾는 교사', max_chars=1000)
        duration = st.slider('영상 길이(초)', 10, 180, 30, step=5)
        message = st.text_area('전달하고 싶은 메시지', '학습자가 직접 참여하는 수업 아이디어를 소개합니다.', max_chars=2000)
        extra = st.text_area('제작 조건 또는 추가 요청', max_chars=2000)
        submitted = st.form_submit_button('기획안 생성', type='primary')
    if submitted:
        if not all(x.strip() for x in (objective, target, message)):
            raise AppError('제작 목적, 타깃, 전달 메시지를 입력해 주세요.')
        brief = Brief(objective=objective.strip(), target=target.strip(), duration=duration, message=message.strip(), request=extra)
        refs, docs = KeywordRetriever(repo).retrieve(' '.join([objective, target, message, extra]), scope)
        with st.spinner('레퍼런스와 기업 자료를 바탕으로 기획하고 있습니다…'):
            plan = create_plan(repo, brief, mode, refs, docs, gemini)
        st.session_state.plan = plan
        st.session_state.brief = brief
        st.session_state.plan_refs = refs
        st.session_state.chat = []
    plan = st.session_state.get('plan')
    if plan:
        refs = st.session_state.get('plan_refs', [])
        show_plan(plan, refs)
        st.download_button('기획안 JSON 다운로드', plan.model_dump_json(indent=2).encode('utf-8'), 'content_plan.json', 'application/json')
        for request in st.session_state.get('chat', []):
            with st.chat_message('user'):
                show_prose(request)
        request = st.chat_input('기획안 수정 요청 · 예: 도입을 질문형으로 바꿔 주세요', max_chars=2000)
        if request:
            brief = st.session_state.brief.model_copy(update={'request': request})
            refs, docs = KeywordRetriever(repo).retrieve(' '.join([brief.objective, brief.target, brief.message, request]), scope)
            with st.spinner('수정 요청을 반영하고 있습니다…'):
                updated = create_plan(repo, brief, mode, refs, docs, gemini, previous=plan)
            st.session_state.plan = updated
            st.session_state.brief = brief
            st.session_state.plan_refs = refs
            st.session_state.chat = (st.session_state.get('chat', []) + [request])[-10:]
            st.rerun()
    with st.expander('저장된 기획 기록 (최근 30개)'):
        history = repo.plans(scope)
        if history:
            selected = st.selectbox('기획 기록', [r['id'] for r in history],
                                    format_func=lambda x: next(f"#{r['id']} · {r['created_at'][:19]} · {r['model']}" for r in history if r['id'] == x))
            saved = next(r for r in history if r['id'] == selected)
            st.caption('당시 기업 자료 ID: ' + saved['document_ids'])
            show_plan(Plan.model_validate_json(saved['result_json']), repo.videos(scope))
        else:
            st.caption('아직 저장된 기획이 없습니다.')


def company_page(repo, scope):
    st.header('기업 정보와 브랜드 가이드')
    st.info('글로브포인트의 실제 서비스 정보는 기본 제공하지 않습니다. 확인된 소개·기능·금지 표현·출처를 직접 등록하세요.')
    docs = repo.documents(scope)
    choice = st.selectbox('편집할 자료', ['새 자료'] + [d['title'] for d in docs])
    current = next((d for d in docs if d['title'] == choice), None)
    with st.form('company_form_' + str(current['id'] if current else 'new')):
        title = st.text_input('자료 제목 (같은 제목으로 저장하면 갱신)', current['title'] if current else '', max_chars=200)
        body = st.text_area('자료 본문 · 사실, 출처 URL, 확인일, 브랜드 지침', current['body'] if current else '', height=240, max_chars=15000)
        if st.form_submit_button('기업 자료 저장', type='primary'):
            if not title.strip() or not body.strip():
                raise AppError('자료 제목과 본문을 입력해 주세요.')
            size = sum(len(d['body']) for d in docs if d['title'] != title.strip()) + len(body)
            if size > 30000:
                raise AppError('초기 버전의 기업 자료 총 길이는 30,000자까지입니다.')
            repo.save_document(scope, title.strip(), body.strip())
            st.success('자료를 저장했습니다. 다음 기획부터 사용됩니다.')
    if current and st.button('현재 기업 자료 삭제'):
        repo.delete_document(current['id'])
        st.rerun()
    st.caption('데모/실제 모드의 기업 자료도 분리하여 저장합니다. 기존 기획안은 자료 수정 시 자동 변경되지 않습니다.')
