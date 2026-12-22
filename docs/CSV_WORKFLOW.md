# 기존 CSV → 영상 분석 → Jupyter

## 기업 연결의 의미

AI는 기업 연결에 사용하지 않습니다. 사용자가 준비한 기업·채널 매핑의 `channel_id`와 영상 CSV의 `channel_id`가 정확히 같을 때 연결합니다. 기업명·채널명의 유사성으로 연결하지 않습니다. CSV의 연결은 공식 채널이나 현재 경쟁사 여부를 새로 검증한 결과가 아닙니다.

CSV를 다시 만들지 않고 **실제 API 모드 → 레퍼런스 관리**에서도 기업을 연결·수정할 수 있습니다. 표에서 영상을 체크하고 **선택 영상의 기업 연결·수정**에서 기존 기업 또는 새 기업명을 지정하면 같은 채널 전체에 반영합니다. 기존 연결 변경은 화면에서 확인한 뒤 저장하며, 영상 정보와 기존 분석은 바뀌지 않습니다. 새 기업 연결에는 다른 기업의 경쟁 분류를 임의로 복사하지 않습니다. 수동 연결 이후에도 기업 매핑이 포함된 CSV를 재가져오면 CSV 내용으로 연결이 바뀔 수 있습니다.

- 하나의 기업: `company_name`에 기록하고 `단일 매핑`으로 표시합니다.
- 여러 기업이 같은 채널을 공유: `company_name`을 비워 두고 모든 후보를 보존합니다. 영상은 한 행만 저장합니다.
- 일치 없음: `미연결`로 저장합니다. 분석은 가능하지만 기업별 집계에는 바로 포함하지 마세요.
- 매핑 수정: 수정한 기업 매핑 CSV와 같은 영상 CSV를 다시 가져오세요. 포함된 채널의 매핑만 교체하며 다른 채널은 유지합니다. 같은 채널의 모든 기업을 파일에 포함해야 합니다.

## 가져오기

1. 사이드바에서 **실제 API 모드 → CSV 가져오기**를 선택합니다. 파일 가져오기에는 API 키가 필요하지 않습니다.
2. 기존 수집기의 `videos.csv`와 `competitor_channels.csv`를 업로드합니다. 노트북에서 병합한 CSV도 지원합니다.
3. 미리보기에서 기업 연결과 제외 사유를 확인하고 **정상 영상 N개 가져오기**를 누릅니다. 미리보기만으로 DB에 저장하지 않습니다.
4. **영상 분석**에서 필요한 영상을 선택해 분석합니다. 이 단계의 새 분석에만 Gemini API가 필요합니다.
5. **레퍼런스 관리**에서 기업·채널·분석 완료 여부를 선택한 뒤 **Jupyter 분석 데이터 ZIP 내보내기**를 누릅니다.

영상 CSV의 필수 정보:

| 정보 | 지원 열 이름 (앞쪽 이름 우선) |
|---|---|
| 영상 식별 | `video_id`, 없으면 `video_url` 또는 `url` |
| 채널 식별 | `channel_id` |
| 제목 | `title` |
| 게시일 | `video_published_at`, `published_at_video`, `published_at` |
| 수집일 | `video_collected_at`, `collected_at_video`, `collected_at` |
| 길이 | `duration_seconds` |
| 조회수 (선택) | `video_views`, `view_count_video`, `view_count`, `views` |
| 좋아요 (선택) | `like_count`, `likes` |
| 댓글 (선택) | `comment_count`, `comments` |
| 채널명 (선택) | `channel_name`, `channel`, `channel_title` |

매핑 CSV는 `channel_id`, `company_name`이 필수입니다. `competitor_scope` 또는 `scope`, `mapping_status`, `channel_name`은 선택입니다. 노트북 병합 CSV에 `company_name`이 있으면 별도의 매핑 파일 없이 사용할 수 있습니다. 별도 매핑 파일이 있으면 그 파일을 우선합니다. 둘 다 없으면 저장된 매핑을 사용합니다. 채널명이 없으면 ID를 표시합니다.

UTF-8(BOM 포함)과 CP949를 지원합니다. 파일당 20MB·10,000행까지 처리합니다. 빈 통계는 누락값으로 유지합니다. 영상 ID와 URL이 충돌하거나 같은 ID의 메타데이터가 서로 다르면 제외 사유를 표시합니다. 서로 다른 회사로 병합되었지만 영상 메타데이터가 같은 중복 행은 한 영상으로 합칩니다.

날짜에는 `2026-12-17T09:00:00+09:00` 또는 `2026-12-17T00:00:00Z`처럼 시간대가 필요합니다. 수집 후 29일이 지난 자료는 기존 수집기에서 갱신한 뒤 가져오세요. 업로드 날짜로 수집일을 덮어쓰지 않습니다. 오래된 CSV는 최신 저장 수치를 덮어쓰지 않으며 기존 분석을 보존합니다. 저장된 영상과 새 CSV의 채널 ID가 다르면 해당 가져오기 전체를 취소합니다.

## 내보내기

ZIP에는 아래 파일이 들어 있습니다.

- `analysis.jsonl`: Jupyter용 원문 데이터. 영상당 한 행, 최신 저장 분석 한 개입니다.
- `analysis.csv`: Excel용 UTF-8 BOM CSV. 수식으로 해석될 수 있는 문구 앞에 작은따옴표를 붙입니다. 정확한 ID와 원문 병합에는 JSONL을 권장합니다.
- `company_channels.jsonl`: 해당 영상의 채널에 연결된 기업 매핑입니다. 복수 연결을 확인할 때 사용합니다.
- `README.txt`: 열 설명과 누락값 처리 안내입니다.

`analysis_status`는 `not_analyzed`(분석 전), `ai_unreviewed`(AI 응답 저장됨), `demo`입니다. 형식에 따라 정상/검토 필요로 나누지 않습니다. 이 값은 사람의 검토 여부나 내용의 정확성을 뜻하지 않습니다. 기존 기록에 없는 정보는 누락값으로 두며 추측해 채우지 않습니다.

레퍼런스 관리에서 체크박스로 분석 대상을 제외·복원할 수 있습니다. 이 상태는 CSV를 다시 가져와도 유지되며 분석 결과는 삭제하지 않습니다. `analysis_excluded`가 true이면 제외한 영상입니다. 내보내기는 현재 필터 결과 전체에 적용되므로, 제외 영상을 빼려면 **분석 대상 상태 → 분석 대상만**으로 설정하거나 Jupyter에서 `content_df.loc[~content_df['analysis_excluded']]`로 고르세요. 이미 처리 중인 영상의 결과는 제외 상태에서도 남을 수 있습니다.

`topic`, `target`, `hook`, `visual_style`, `message_delivery`, `cta`와 마케팅의 `memes`, `audience_appeal`, `brand_connection`은 각각 `_text`, `_status`, `_evidence` 열로 내보냅니다. 시간대별 구성과 복수 특징은 `_json` 열로 보존합니다. `report`에는 화면과 같은 글이 들어 있습니다.

새로 받은 리포트는 컬럼 형식이 맞지 않아도 저장됩니다. `report`는 원래 리포트 문자열, `raw_response`는 받은 최종 응답 전체이며 `field_notes`는 항목 형식 안내입니다. 읽을 수 없는 항목만 null로 두고 다른 항목과 원문은 유지합니다. JSON이 깨져 리포트를 구분할 수 없으면 `report`에도 전체 응답을 담습니다. 이전 버전의 분석에는 `raw_response`가 없을 수 있습니다. 정확한 공백·줄바꿈은 JSONL을 사용하세요.

`content_type`은 현재 모델이 작성한 자유 문구이므로 집계 전 공통 분류표로 정리하세요. 이번 변경은 새로운 마케팅 분류 체계를 도입하거나 기존 영상을 재분석하지 않습니다. 예상 타깃은 실제 시청자 통계가 아니며, 마케팅 메시지는 검증된 제품 효과가 아닙니다.

## Jupyter에서 병합

```python
import pandas as pd
from zipfile import ZipFile

with ZipFile('research_dataset.zip') as z:
    with z.open('analysis.jsonl') as f:
        content_df = pd.read_json(f, lines=True, dtype=False, convert_dates=False)

# 기존 analysis_df에 분석에 필요한 열을 추가합니다.
features = content_df[[
    'video_id', 'analysis_status', 'content_type',
    'target_text', 'hook_text', 'cta_text', 'report',
    'company_link_status', 'model', 'prompt_version'
]]
combined = analysis_df.merge(
    features, on='video_id', how='left', validate='many_to_one',
    suffixes=('', '_ai'), indicator='content_join'
)
```

이미 병합한 원본에 한 영상이 여러 기업 행으로 들어 있다면 결과도 여러 행입니다. 영상 수를 셀 때 `video_id`의 중복을 확인하세요. 기업 매핑 파일을 다시 병합하여 복수 기업 영상을 무심코 증식시키지 마세요.

실행 가능한 읽기·검토 예시는 `examples/research_analysis.ipynb`에 있습니다. 내보낸 ZIP을 노트북과 같은 폴더에 두면 됩니다. 실제 API 데이터와 내보낸 파일의 보관 기한은 직접 관리해야 합니다.
