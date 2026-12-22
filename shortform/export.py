import json
import io
import zipfile

import pandas as pd

from .responses import report_text


def safe_cell(value):
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r', '\n')):
        return "'" + value
    return value


def export_csv(rows: list[dict]) -> bytes:
    output = []
    for row in rows:
        item = {k: v for k, v in row.items() if k != 'analysis'}
        item['데이터 구분'] = '가상 데모' if row['source'] == 'demo' else 'YouTube API'
        for key, value in (row.get('analysis') or {}).items():
            item[f'정성분석_{key}'] = value
        output.append({k: safe_cell(v) for k, v in item.items()})
    return pd.DataFrame(output).to_csv(index=False).encode('utf-8-sig')


FINDINGS = ('topic', 'target', 'hook', 'visual_style', 'message_delivery', 'cta')
MARKETING_FINDINGS = ('memes', 'audience_appeal', 'brand_connection')
BASE_COLUMNS = ('video_id', 'channel_id', 'company_name', 'company_link_status',
                'company_candidates_json', 'competitor_scope', 'mapping_status', 'mapping_file',
                'source', 'title', 'channel', 'video_url', 'published_at', 'collected_at',
                'duration_seconds', 'views', 'likes', 'comments', 'import_file', 'imported_at',
                'analysis_excluded', 'analysis_status', 'analyzed_at', 'model', 'prompt_version', 'content_type', 'report',
                'raw_response', 'field_notes')
RESEARCH_COLUMNS = list(BASE_COLUMNS)
for field in FINDINGS + tuple('marketing_' + f for f in MARKETING_FINDINGS):
    RESEARCH_COLUMNS.extend(field + '_' + suffix for suffix in ('text', 'status', 'evidence'))
RESEARCH_COLUMNS += ['timeline_json', 'takeaways_json', 'limitations_json',
                     'distinctive_elements_json', 'attention_points_json', 'adaptation_ideas_json']


def research_records(rows):
    """One row per video; no invented categories, review verdicts, or scores."""
    result = []
    for row in rows:
        item = {key: row.get(key) for key in BASE_COLUMNS}
        analysis = row.get('analysis') or {}
        marketing = analysis.get('marketing')
        if not isinstance(marketing, dict):
            marketing = {}
        item.update(video_url=row['url'],
                    analysis_excluded=bool(row.get('analysis_excluded')),
                    company_candidates_json=json.dumps(row.get('company_candidates', []), ensure_ascii=False),
                    analysis_status=('demo' if row['source'] == 'demo' else 'ai_unreviewed') if analysis else 'not_analyzed',
                    content_type=analysis.get('content_type') if isinstance(analysis.get('content_type'),str) else None,
                    report=report_text(analysis) if analysis else None)
        for field in FINDINGS + MARKETING_FINDINGS:
            finding = (analysis if field in FINDINGS else marketing).get(field) or {}
            if not isinstance(finding, dict):
                finding = {}
            prefix = field if field in FINDINGS else 'marketing_' + field
            for suffix in ('text', 'status', 'evidence'):
                value = finding.get(suffix)
                item[f'{prefix}_{suffix}'] = value if isinstance(value, str) else None
        for field in ('timeline', 'takeaways', 'limitations', 'distinctive_elements', 'attention_points', 'adaptation_ideas'):
            values = (analysis if field in ('timeline', 'takeaways', 'limitations') else marketing).get(field)
            item[field + '_json'] = json.dumps(values, ensure_ascii=False) if isinstance(values, list) else None
        result.append(item)
    return result


def research_bundle(rows, mappings):
    records = research_records(rows)
    csv_data = pd.DataFrame([{k: safe_cell(v) for k, v in r.items()} for r in records],
                            columns=RESEARCH_COLUMNS).to_csv(index=False).encode('utf-8-sig')
    # JSONL keeps exact strings (CSV escapes Excel formula-like text).
    jsonl = '\n'.join(json.dumps(r, ensure_ascii=False, allow_nan=False) for r in records)
    ids = {r.get('channel_id') for r in rows if r['source'] == 'youtube'}
    mapping_data = [m for m in mappings if m['channel_id'] in ids]
    readme = '''Jupyter용 분석 데이터 v1
analysis.jsonl: 원문을 보존하는 분석용 파일. pd.read_json('analysis.jsonl', lines=True, dtype=False, convert_dates=False)
analysis.csv: Excel용 UTF-8 BOM CSV. 수식으로 해석될 수 있는 문자열 앞에는 작은따옴표가 추가됩니다. 정확한 ID 병합에는 JSONL을 권장합니다.
company_channels.jsonl: 내보낸 영상의 채널에 연결된 모든 기업 매핑. 복수 매핑을 그대로 보존합니다.
영상당 한 행이며 가장 최근에 저장된 분석을 내보냅니다. video_id를 기준으로 원본 데이터와 병합하세요.
company_name: 채널에 기업이 하나만 매핑되면 기록. 미연결·복수 매핑은 빈 문자열입니다.
company_link_status: CSV 또는 레퍼런스 관리에서 등록한 channel_id의 기업 연결 여부. 공식 채널/경쟁사 여부를 AI가 검증한 결과가 아닙니다.
competitor_scope, mapping_status: 사용자가 제공한 매핑 CSV의 기존 분류와 검수 상태입니다.
analysis_status: not_analyzed / ai_unreviewed / demo. ai_unreviewed는 AI 응답이 저장되었다는 뜻이며 사실 검증이나 사람의 검수를 의미하지 않습니다. 형식에 따라 별도 상태를 나누지 않습니다.
report: 받은 리포트 글 그대로. JSON에서 리포트 항목을 읽을 수 없으면 받은 응답 전체를 담습니다.
raw_response: 새로 받은 모델 최종 응답 원문. 구버전에는 null입니다. API 키 문자열은 마스킹합니다.
field_notes: 항목 형식 안내. 누락·다른 자료형·잘못된 시간 구간은 해당 컬럼만 null로 두며 리포트와 원문 저장에는 영향이 없습니다.
analysis_excluded: true이면 사용자가 분석 대상에서 제외한 영상입니다. 기존 분석과 원본 정보는 남아 있으며 전체 목록 내보내기에도 포함될 수 있습니다.
*_text / *_status / *_evidence: 저장된 해석, 관찰·추정·확인 불가 구분, 근거.
*_json: 가변 길이 목록을 JSON 문자열로 보존합니다. json.loads로 해석하세요.
content_type은 현재 자유 문구입니다. 유형별 집계 전에 공통 분류 기준으로 정리하세요.
모델/프롬프트 버전과 analyzed_at을 함께 확인하세요. 구버전에 없는 마케팅 필드는 누락값으로 유지됩니다.
수집일과 가져온 시각은 별개입니다. 내보낸 실제 API 데이터와 백업의 갱신·삭제 기한은 직접 관리하세요.
'''
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('analysis.csv', csv_data)
        archive.writestr('analysis.jsonl', jsonl.encode('utf-8'))
        archive.writestr('company_channels.jsonl', '\n'.join(json.dumps(m, ensure_ascii=False) for m in mapping_data).encode('utf-8'))
        archive.writestr('README.txt', readme.encode('utf-8-sig'))
    return output.getvalue()
