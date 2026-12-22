from collections import Counter
import json

import pandas as pd
import streamlit as st

from . import batch
from .errors import AppError

LABELS = {'pending':'대기', 'running':'분석 중', 'succeeded':'완료', 'cached':'기존 결과 재사용',
          'failed':'실패', 'skipped':'제외', 'paused':'일시정지', 'completed':'작업 완료'}


@st.fragment(run_every='2s')
def job_panel(repo, scope, api_key):
    batch.recover(repo)
    saved = batch.jobs(repo, scope)
    if not saved:
        st.info('선택한 영상으로 작업을 만들어 주세요.')
        return
    selected = st.selectbox('저장된 분석 작업', [j['id'] for j in saved],
                            format_func=lambda i: next(f"작업 #{j['id']} · {j['created_at'][:19]}" for j in saved if j['id'] == i))
    job = next(j for j in saved if j['id'] == selected)
    records = batch.items(repo, selected)
    counts = Counter(i['status'] for i in records)
    done = counts['succeeded'] + counts['cached'] + counts['skipped']
    st.progress(done / len(records) if records else 0,
                text=f"{LABELS[job['status']]} · 완료 {counts['succeeded']} / 재사용 {counts['cached']} / 실패 {counts['failed']} / 제외 {counts['skipped']} / 대기 {counts['pending']}")
    st.caption(f"모델 {job['model']} · 영상 하나의 분석 시간 제한 {job['timeout_seconds']}초 · 분석 완료 후 다음 영상까지 {job['interval_seconds']}초 휴식 · {job['prompt_version']}")
    fallbacks = json.loads(job['fallback_models'])
    st.caption('503 발생 시 전환 순서: ' + ' → '.join([job['model'], *fallbacks]) if fallbacks
               else '이 작업에는 대체 모델이 없습니다. 자동 전환을 사용하려면 사이드바에서 설정한 뒤 새 작업을 저장하세요. 기존 분석 결과는 재사용됩니다.')
    if job['message']:
        st.warning(job['message'])
    running = batch.active(repo)
    if running:
        st.info(f'작업 #{running[0]} 실행 중입니다. 화면을 이동해도 앱 서버가 켜져 있으면 계속 처리합니다.')
        if st.button('현재 영상 처리 후 일시정지'):
            batch.pause(repo)
        if running[2].is_set():
            st.caption('일시정지 요청됨 · 진행 중인 영상은 완료 또는 시간 제한까지 처리하고 다음 영상은 시작하지 않습니다.')
    else:
        retry = st.checkbox('실패한 영상도 다시 시도', value=False, key=f'retry_job_{selected}')
        if st.button('분석 시작 / 남은 영상 이어하기', type='primary',
                     disabled=not (counts['pending'] or (retry and counts['failed']))):
            try:
                batch.start(repo, selected, api_key, retry)
                st.rerun()
            except AppError as exc:
                st.error(str(exc))
    st.dataframe(pd.DataFrame([{'영상':r['title'] or '삭제·만료된 영상', '상태':LABELS[r['status']],
                                '분석 모델':r['model_used'], '안내':r['error']} for r in records]), hide_index=True, width='stretch')
    st.caption('완료된 영상의 글 리포트는 영상 분석 화면에서 하나씩 확인하고, 레퍼런스 관리에서 Jupyter 데이터로 내보낼 수 있습니다.')


def batch_page(repo, scope, gemini):
    st.header('여러 영상 분석')
    st.write('영상을 선택해 작업을 저장한 뒤 실행하세요. 한 번에 한 영상씩 분석하며 결과는 매번 저장합니다.')
    st.caption('선택한 모델 중 동일 분석 기준의 저장 결과는 재사용합니다. 503은 설정된 대체 모델로 전환하고, 해결되지 않거나 다른 오류이면 일시정지합니다. 새 API 분석에는 사용량이 발생하며, 요청 간격은 무료 한도를 보장하지 않습니다.')
    all_videos = repo.videos(scope)
    rows = [r for r in all_videos if not r.get('analysis_excluded')]
    st.caption(f'분석 대상 {len(rows)}개 · 대상에서 제외 {len(all_videos) - len(rows)}개. 제외한 영상은 레퍼런스 관리에서 복원할 수 있습니다.')
    st.caption('저장된 작업도 영상 처리 직전에 제외 여부를 확인합니다. 이미 처리 중인 영상은 완료될 수 있으며, 제외로 건너뛴 영상을 복원한 뒤에는 새 작업에 추가해 주세요.')
    with st.expander('새 분석 작업 만들기', expanded=not batch.jobs(repo, scope)):
        companies = sorted({n for r in rows for n in r.get('company_candidates', [])})
        company = st.selectbox('대상 기업', [None, ''] + companies,
                               format_func=lambda n: '전체 기업의 영상' if n is None else (n or '기업 미연결 영상'),
                               help='등록된 기업·채널 연결 정보를 이용합니다. 기업만 선택하면 연결된 채널의 영상을 자동으로 모읍니다.')
        company_rows = [r for r in rows if company is None
                        or (company == '' and not r.get('company_candidates'))
                        or company in r.get('company_candidates', [])]
        channels = sorted({r['channel'] for r in company_rows})
        st.caption(f'현재 대상: 채널 {len(channels)}개 · 영상 {len(company_rows)}개. 채널을 따로 선택할 필요는 없습니다.')
        st.caption('기업 연결은 CSV 또는 레퍼런스 관리에서 등록한 정보를 사용하며 AI가 추측하지 않습니다. 연결되지 않은 영상도 전체 또는 기업 미연결 영상에서 분석할 수 있습니다.')
        with st.expander('영상 범위 좁히기 (선택 사항)'):
            channel = st.selectbox('특정 채널만 보기', [None] + channels,
                                   format_func=lambda n: '연결된 모든 채널' if n is None else n,
                                   key=f'batch_channel_{scope}_{company!r}')
            keyword = st.text_input('영상 제목 검색')
            duration = st.number_input('최대 영상 길이(초)', min_value=1, max_value=600, value=180)
        filtered = [r for r in company_rows
                    if (channel is None or channel == r['channel']) and keyword.casefold() in r['title'].casefold()
                    and 0 < r['duration_seconds'] <= duration]
        st.caption(f'선택 가능한 영상 {len(filtered)}개 · 최대 길이 {duration}초 적용. 더 긴 영상은 영상 범위 좁히기에서 조정하세요.')
        lookup = {r['id']: r for r in filtered}
        all_rows = st.checkbox('필터 결과 전체 선택', value=False)
        selected = st.multiselect('분석할 영상들', list(lookup), default=list(lookup) if all_rows else [],
                                  format_func=lambda i: f"{lookup[i]['channel']} · {lookup[i]['title']} (#{i})")
        with st.expander('분석 속도 설정 (기본값으로 사용 가능)'):
            interval = st.number_input('분석 완료 후 다음 영상까지 쉬는 시간(초)', min_value=1, max_value=60, value=10,
                                       help='A 영상 분석 완료 → 설정한 시간만큼 휴식 → B 영상 분석 시작. 영상에서 프레임을 추출하는 간격이 아닙니다.')
            st.caption('예: 10초로 설정하면 한 영상의 분석이 끝난 뒤 10초 쉬고 다음 영상을 분석합니다. API 요청을 연속으로 보내지 않기 위한 설정이며, 분석 시간 제한과는 별개입니다. 데모와 기존 결과 재사용에는 이 휴식을 적용하지 않습니다.')
        st.caption(f'선택 {len(selected)}개 · 영상 하나의 분석 시간 제한 {gemini.timeout_seconds}초 · 분석 사이 휴식 {interval}초. 기업 필터에는 복수 매핑의 후보 기업도 포함됩니다.')
        if scope != 'demo':
            st.caption('이 작업의 모델 순서: ' + ' → '.join(gemini.candidate_models)
                       + ' · 전환 대기도 영상 하나의 시간 제한에 포함됩니다. 저장 후에는 작업 설정이 유지됩니다.')
        if st.button('선택 영상으로 작업 저장', disabled=not selected):
            batch.create_job(repo, scope, selected, gemini.model, gemini.timeout_seconds, interval, gemini.fallback_models)
            st.success('작업을 저장했습니다. 아래에서 분석 시작을 누르세요.')
    st.subheader('진행 상황과 이어하기')
    job_panel(repo, scope, gemini.api_key)
