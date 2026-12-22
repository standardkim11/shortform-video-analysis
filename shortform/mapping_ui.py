"""User-reviewed channel/company links, independent of video analysis."""
import hashlib
import json

import pandas as pd
import streamlit as st

from .csv_import import CHANNEL
from .errors import AppError


def mapping_editor(repo, scope, rows, selected):
    with st.expander('선택 영상의 기업 연결·수정', expanded=bool(selected) and scope == 'youtube'):
        if scope != 'youtube':
            st.caption('기업 연결은 실제 API 모드의 저장된 YouTube 영상에서 사용할 수 있습니다. 연결 작업 자체에는 API 키가 필요하지 않습니다.')
            return
        if not selected:
            st.info('위 표에서 연결하거나 수정할 영상을 체크하세요. 같은 채널에서는 하나만 선택해도 됩니다.')
            return
        if any(not CHANNEL.fullmatch(r.get('channel_id', '')) for r in selected):
            st.warning('선택한 영상 중 채널 ID가 없는 영상이 있습니다. 영상 분석 화면에서 영상 정보를 갱신하거나 해당 영상을 선택 해제해 주세요.')
            return
        channels = {r['channel_id'] for r in selected}
        mappings = repo.channel_mappings()
        links = {cid: sorted(m['company_name'] for m in mappings if m['channel_id'] == cid) for cid in channels}
        names = sorted({m['company_name'] for m in mappings})
        choice = st.selectbox('연결할 기업', [None] + names,
                              format_func=lambda n: '새 기업명 입력' if n is None else n)
        name = st.text_input('새 기업명', max_chars=200).strip() if choice is None else choice
        preview = []
        for cid in sorted(channels):
            affected = [r for r in rows if r['channel_id'] == cid]
            preview.append({'채널': affected[0]['channel'], '채널 ID': cid,
                            '현재 기업': ', '.join(links[cid]) or '미연결',
                            '변경할 기업': name or '기업명 입력 필요',
                            '저장된 영상 수':len(affected)})
        st.dataframe(pd.DataFrame(preview), hide_index=True, width='stretch')
        affected_count = sum(p['저장된 영상 수'] for p in preview)
        st.caption(f'선택 영상 {len(selected)}개 → 채널 {len(channels)}개 · 저장된 영상 {affected_count}개에 적용됩니다. 필터 밖·분석 대상 제외 영상도 포함하며, 이후 같은 채널에서 추가하는 영상에도 자동 연결됩니다.')
        st.caption('영상 제목·통계·기존 분석 결과는 바꾸지 않습니다. 기업명은 사용자가 확인해 지정하며 AI가 판정하지 않습니다.')
        conflicts = any(links[cid] and links[cid] != [name] for cid in channels)
        confirmed = not conflicts
        if conflicts:
            st.warning('기존 기업 연결을 변경합니다. 한 채널에 여러 기업이 연결되어 있다면 선택한 기업 하나로 변경됩니다.')
            signature = hashlib.sha256(json.dumps([sorted(r['id'] for r in selected), name, links], sort_keys=True).encode()).hexdigest()[:16]
            confirmed = st.checkbox('표시된 채널의 기존 기업 연결을 선택한 기업으로 변경합니다.', key='mapping_replace_' + signature)
        if st.button('선택 채널에 기업 연결 저장', disabled=not name or not confirmed):
            try:
                result = repo.assign_channel_company([r['id'] for r in selected], name,
                    expected_channels={r['id']:r['channel_id'] for r in selected}, expected_links=links)
            except AppError as exc:
                st.error(str(exc))
            else:
                st.session_state['_library_notice'] = (f"기업 연결 저장 완료 · {name} · 채널 {result['channels']}개, 영상 {result['videos']}개에 적용했습니다. 영상 정보와 분석 결과는 유지됩니다."
                    if result['changed'] else '선택한 채널은 이미 해당 기업에 연결되어 있습니다.')
                st.session_state['_library_selection_revision'] = st.session_state.get('_library_selection_revision', 0) + 1
                st.rerun()
        st.caption('기업 연결 정보가 포함된 CSV를 다시 가져오면 해당 CSV의 연결로 변경될 수 있습니다.')
