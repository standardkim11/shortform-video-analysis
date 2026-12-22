import pandas as pd
import streamlit as st

from .csv_import import company_link, parse_mappings, parse_videos, read_csv
from .errors import AppError


def import_page(repo, scope):
    st.header('CSV 가져오기')
    st.write('기존 수집 파일을 불러와 기업과 영상을 연결합니다. API 키 없이 사용할 수 있으며 AI 분석은 별도로 실행합니다.')
    st.info('기업 연결은 channel_id의 정확한 일치로만 처리합니다. AI가 기업을 추측하거나 경쟁사 여부를 판정하지 않습니다.')
    if scope != 'youtube':
        st.warning('실제 수집 CSV를 가져오려면 왼쪽에서 실제 API 모드로 전환하세요. 파일 가져오기 자체는 API를 호출하지 않습니다.')
        return
    with st.expander('지원하는 CSV와 처리 기준'):
        st.write('영상 CSV: video_id 또는 video_url, channel_id, title, published_at, collected_at, duration_seconds가 필요합니다. view_count, like_count, comment_count는 선택입니다. 기존 노트북의 video_views, video_published_at, video_collected_at 열도 지원합니다.')
        st.write('기업 매핑 CSV: channel_id, company_name 필수. scope(기존 경쟁 분류), mapping_status, channel_name은 선택입니다. 매핑 파일이 없으면 저장된 매핑을 사용하며, 병합 CSV에 company_name이 있으면 그 열을 사용합니다.')
        st.write('UTF-8/CP949, 파일당 20MB·10,000행까지 지원합니다. 수집일은 시간대가 포함된 ISO 날짜가 필요합니다. 29일이 지난 수집 정보는 원래 수집기로 갱신해 주세요. 가져온 날짜로 수집일을 바꾸지 않습니다.')
        st.write('재가져오기 시 같은 영상은 중복 생성하지 않습니다. 최신 수집 정보와 기존 분석은 보존합니다. 매핑 파일에 포함된 채널은 해당 파일의 기업 목록으로 교체되므로, 같은 채널을 공유하는 기업은 모두 포함해 주세요.')
    video_file = st.file_uploader('영상 CSV 또는 노트북 병합 CSV', type=['csv'])
    mapping_file = st.file_uploader('기업·채널 매핑 CSV (선택)', type=['csv'])
    if not video_file:
        return
    frame = read_csv(video_file.getvalue())
    preview = parse_videos(frame)
    mappings = parse_mappings(read_csv(mapping_file.getvalue())) if mapping_file else (
        parse_mappings(frame) if 'company_name' in frame.columns else [])
    replacement_ids = {m['channel_id'] for m in mappings}
    effective = [r for r in repo.channel_mappings() if r['channel_id'] not in replacement_ids] + mappings
    channel_names = {}
    if mapping_file:
        mapping_frame = read_csv(mapping_file.getvalue())
        if 'channel_name' in mapping_frame.columns:
            channel_names = dict(zip(mapping_frame['channel_id'], mapping_frame['channel_name']))
    for video in preview.videos:
        if video.channel == video.channel_id and channel_names.get(video.channel_id):
            video.channel = channel_names[video.channel_id]
    display = []
    for video in preview.videos:
        link = company_link(video.channel_id, effective)
        display.append({'video_id': video.video_id, '제목': video.title, 'channel_id': video.channel_id,
                        '기업': link['company_name'], '연결 상태': link['company_link_status'],
                        '기업 후보': ', '.join(link['company_candidates']), '기존 경쟁 분류': link['competitor_scope']})
    st.caption(f'원본 {len(frame)}행 · 가져올 고유 영상 {len(display)}개 · 중복 행 {preview.duplicates}개 · 오류 행 {len(preview.errors)}개')
    if display:
        st.dataframe(pd.DataFrame(display), hide_index=True, width='stretch')
    if preview.errors:
        st.warning('아래 오류 행은 저장하지 않습니다. 정상 영상만 가져오거나 원본 파일을 수정해 다시 업로드하세요.')
        st.dataframe(pd.DataFrame(preview.errors), hide_index=True, width='stretch')
    if any(r['연결 상태'] != '단일 매핑' for r in display):
        st.warning('미연결·복수 기업 영상도 저장하지만 기업명을 확정하지 않습니다. 기업 매핑 CSV를 수정해 같은 영상을 다시 가져오면 연결을 갱신할 수 있습니다.')
    if st.button(f'정상 영상 {len(display)}개 가져오기', type='primary', disabled=not display):
        try:
            counts = repo.import_dataset(preview.videos, mappings, video_file.name,
                                         mapping_file.name if mapping_file else video_file.name)
        except ValueError as exc:
            raise AppError(str(exc)) from None
        st.success(f"저장 완료 · 새 영상 {counts['added']}개 / 정보 갱신 {counts['updated']}개 / 기존 최신 정보 유지 {counts['kept']}개. 영상 분석 또는 레퍼런스 관리에서 확인하세요.")
