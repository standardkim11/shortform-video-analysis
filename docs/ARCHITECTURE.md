# 구조와 저장 설계

## 설계 원칙

Streamlit이 입력과 표시를 담당하고 `services.py`가 분석 캐시·원문 저장을 조합합니다. 영상 정보는 정규화 모델로, 새 영상 분석은 모델의 최종 답변 텍스트로 저장합니다. `responses.py`가 원문을 유지하면서 읽을 수 있는 항목만 추출합니다. 모든 SQL 값은 매개변수 바인딩하며 입력으로 테이블 이름을 구성하지 않습니다. 동적 upsert 열 이름은 고정된 Pydantic 모델 필드에서만 가져옵니다.

API 클라이언트는 네트워크 세션을 주입할 수 있어 외부 통신 없이 응답 계약과 장애를 테스트합니다. 데모는 별도의 고정 샘플 공급자로 동작하며 실제 API 실패의 대체 데이터로 사용하지 않습니다.

## SQLite 스키마 v8

실제 생성 DDL의 단일 원본은 `shortform/db.py`입니다. SQLite foreign_keys=ON, WAL, busy timeout 15초, 트랜잭션 커밋/롤백을 사용합니다. `PRAGMA user_version=6`이며 기존 DB에는 누락된 `thumbnail_url`, `channel_id`, `analysis_excluded` 열과 작업 테이블, 작업의 `fallback_models` JSON 목록과 항목의 `model_used`를 자동 추가합니다. 이전 영상은 기본적으로 분석 대상이며 이전 작업의 대체 모델은 빈 목록으로 유지합니다. `BEGIN IMMEDIATE`로 열 마이그레이션을 직렬화하며 기존 영상과 분석을 유지합니다.

### videos

| 열 | 타입 | 설명 |
|---|---|---|
| id | INTEGER PK | 내부 참조 ID |
| platform | TEXT | 현재 youtube, 향후 다른 수집기에서 확장 |
| video_id | TEXT | 실제 YouTube ID 또는 demo_001 등 가상 ID |
| source | TEXT CHECK | demo / youtube |
| analysis_excluded | INTEGER CHECK(0,1) | 기본 0. 로컬 분석 대상 제외 상태. 수집 모델과 분리하여 CSV/API 갱신에서 덮어쓰지 않음 |
| title, channel | TEXT | 제목, 채널명 |
| published_at | TEXT | 게시 시각 ISO 8601 |
| views, likes, comments | INTEGER NULL | 수집 시점 수치, 미제공은 NULL |
| duration_seconds | INTEGER | 영상 길이 |
| url | TEXT | 정규화한 YouTube URL 또는 demo:// 식별자 |
| keywords | TEXT JSON | 검색/분류 키워드 배열, 재수집 시 병합 |
| collected_at | TEXT | UTC ISO 8601 수집일 |
| thumbnail_url | TEXT | 공식 snippet.thumbnails에서 선택한 URL, 미수집은 빈 문자열 |
| channel_id | TEXT | 공식 채널 ID 또는 기존 CSV의 ID, 구버전 미수집은 빈 문자열 |

`UNIQUE(platform, video_id, source)`로 중복을 막습니다. 재저장은 최신 수치를 갱신하고 분석을 지우지 않습니다. 내용이 변경된 영상은 사용자가 강제 재분석해야 합니다.

`dashboard.py`와 `dashboard.css`가 선택 영상의 썸네일·제목·메타데이터와 통계 카드를 표시합니다. 통계는 수집 시점의 누적 수치이며 시간 이력을 저장하지 않아 추이 그래프는 제공하지 않습니다. 날짜는 화면에서 한국 시각으로 변환하고, 누락 통계는 0 대신 미제공으로 표시합니다. 기존 영상은 명시적으로 정보를 갱신할 때 썸네일을 수집합니다. `thumbnails.py`는 YouTube 이미지 호스트의 URL만 허용하며 브라우저가 이미지를 표시합니다. 데모는 외부 이미지를 요청하지 않는 가상 미리보기를 사용합니다.

### analyses

`id INTEGER PK`, `video_fk INTEGER FK → videos.id ON DELETE CASCADE`, `model TEXT`, `prompt_version TEXT`, `content_type TEXT`, `result_json TEXT`, `created_at TEXT`.

`UNIQUE(video_fk,model,prompt_version)`를 캐시 키로 사용합니다. force=True는 같은 키 결과를 교체합니다. 화면과 검색에는 최근 분석 한 개를 표시하고, 모델/프롬프트별 다른 결과는 DB에 남깁니다. `content_type`에 인덱스가 있습니다.

JSON은 핵심 주제, 콘텐츠 유형, 예상 타깃, Hook, 시간 구간, 자막/시각 표현, 전달 방식, CTA, 참고 요소, 한계를 포함합니다. 핵심 해석 필드는 text/status/evidence 구조입니다.

`analysis-v2-marketing`부터 자연스러운 문단 글 `report`와 마케팅 분석 `marketing`을 추가했습니다. 마케팅 분석은 distinctive_elements(특징), memes(밈 판단), attention_points(주목 포인트), audience_appeal(시청자 욕구/감정), brand_connection(브랜드 연결), adaptation_ideas(응용 제안)로 구성합니다. `AnalysisResponse`는 모델에 요청할 형식을 정의하지만 원문 저장의 필수 조건은 아닙니다. `analyses`는 기존 기록과 데모 저장에 사용하고, 새 실제 응답은 아래 테이블에 저장합니다.

화면에서는 내부 구조화 필드를 나열하지 않고 `report`를 문단으로 표시합니다. 구버전에는 `reporting.analysis_prose`가 저장된 관찰을 이용해 글을 구성하며 추가 관찰을 생성하지 않습니다. 출력은 HTML 이스케이프 후 `st.html`로 표시하여 임의 HTML 실행과 Markdown 취소선을 방지합니다. 비교 화면·CSV·기획 컨텍스트에도 새 필드를 사용할 수 있습니다.

### analysis_responses

`id INTEGER PK`, `video_fk INTEGER FK → videos.id ON DELETE CASCADE`, `model TEXT`, `prompt_version TEXT`, `raw_text TEXT`, `error TEXT`, `created_at TEXT`. `UNIQUE(video_fk,model,prompt_version)`이며 같은 키를 강제 재분석하면 교체합니다. `error`는 선택적 항목 형식 안내일 뿐 상태 분류가 아닙니다.

`GeminiClient.generate`는 완료 응답의 `model_output` 텍스트만 추출합니다. 생각 과정·HTTP 오류 본문은 저장하지 않습니다. 형식이 다르면 최종 텍스트를 담은 `InvalidModelOutput`을 서비스에 전달하며 서비스는 이를 성공적으로 받은 리포트로 저장합니다. 정상 형식도 동일하게 원문을 저장합니다. API 키 문자열은 마스킹합니다.

원문을 커밋한 뒤 `responses.response_fields`가 읽을 수 있는 필드만 추출합니다. 리포트는 문자열 그대로, JSON을 해석할 수 없으면 응답 전체 그대로 사용합니다. 잘못된 개별 필드는 누락값, 겹치거나 영상 길이를 넘는 시간 구간은 timeline 전체를 누락값으로 둡니다. 원문은 영향을 받지 않습니다. 정형 결과가 아니면 `SavedReport`로 반환하며 UI와 내보내기는 전체 스키마 검증을 요구하지 않습니다.

조회와 캐시는 `analyses`와 `analysis_responses` 중 최신 시각을 사용합니다. 예전 분석 기록은 삭제하지 않습니다. 형식 오류에 따른 자동 API 재호출은 없으며 배치에서도 리포트가 저장되면 완료로 처리합니다. 중간 v7 프로토타입의 원문이 있으면 v8 초기화에서 옮겨 재사용합니다. 영상 삭제·TTL에는 원문도 FK로 함께 정리합니다.

### company_documents

이 테이블은 콘텐츠 기획용 자사 가이드입니다. 경쟁사 매핑 테이블과는 별도입니다.

`id INTEGER PK`, `scope TEXT CHECK(demo,youtube)`, `title TEXT`, `body TEXT`, `updated_at TEXT`. `UNIQUE(scope,title)`로 같은 제목 편집을 지원합니다. 현재 모든 등록 가이드를 컨텍스트에 전달하므로 금지 표현 같은 기본 지침이 검색어 불일치로 빠지지 않습니다.

### plans

`id INTEGER PK`, `scope TEXT`, `brief_json TEXT`, `result_json TEXT`, `reference_ids TEXT JSON`, `document_ids TEXT JSON`, `model TEXT`, `created_at TEXT`.

참고 ID 배열은 정규화 연결 테이블 대신 JSON으로 둡니다. 기획 생성 시 현재 제공된 참고 ID 집합과 일치하는지 검사합니다. 영상 삭제 시 서비스가 해당 ID를 포함하는 기획을 함께 삭제합니다. 기업 문서의 원문 스냅샷/버전은 저장하지 않으므로 이후 변경된 자료로 당시 기획을 완전히 재현하지는 못합니다.

## 흐름과 오류 경계

레퍼런스의 영구 삭제도 표 체크박스의 영상 ID 집합을 사용합니다. 삭제 확인 위젯은 정확한 선택 ID에 연결하여 선택 변경 시 초기화합니다. `batch.delete_references`는 작업 시작과 같은 프로세스 잠금으로 실행 중 작업을 확인합니다. `Repository.delete_videos`는 모드와 존재 여부로 선택 ID를 제한하고, `BEGIN IMMEDIATE` 트랜잭션에서 영상·FK 종속 기록과 참조 기획을 함께 삭제합니다. 실패 시 전체 롤백하며 기업 자료·채널 매핑은 보존합니다. 작업 항목의 video_fk는 SET NULL로 남아 기존 작업 재개 시 건너뜁니다.

레퍼런스의 체크박스 선택은 영상 ID에 연결하고 필터·정렬·제외 상태가 바뀌면 초기화합니다. `set_analysis_excluded`는 선택한 모드의 행만 변경하고 기존 분석을 보존합니다. 작업 생성 시 제외 영상을 거부하며, 실행 시 각 항목의 running 전환과 최신 제외 여부 검사를 같은 `BEGIN IMMEDIATE` 트랜잭션에서 처리합니다. 이미 running인 항목의 요청은 중단하지 않습니다. 제외로 skipped가 된 항목은 복원해도 자동 실행하지 않으며 새 작업으로 처리합니다. 내보내기에는 제외 여부를 포함하고 상태 필터를 적용합니다.

### 순차 분석 대기열

`analysis_jobs`: id, scope, model, prompt_version, status(paused/running/completed), timeout_seconds, interval_seconds, created_at, message. API 키를 저장하지 않습니다.

`analysis_job_items`: id, job_fk(CASCADE), video_fk(SET NULL), status(pending/running/succeeded/cached/failed/skipped), error. 작업 내 영상 FK 중복을 방지합니다. 삭제된 영상의 제목과 URL을 복제해서 보관하지 않습니다.

`batch.py`는 DB당 한 백그라운드 스레드를 유지하고 기존 `services.analyze`를 순차 호출합니다. 각 결과는 기존 analyses 테이블에 즉시 저장합니다. UI에서 조회 가능한 상태는 SQLite에 기록하며 `batch_ui.py`의 fragment가 2초 간격으로 표시만 갱신합니다. 시작/이어하기 버튼만 작업을 실행하며 단순 화면 새로고침으로 API를 재호출하지 않습니다.

503은 해당 영상에서 설정된 대체 모델까지 시도하고, 모두 실패하거나 다른 오류이면 실패 행을 보존하고 일시정지합니다. 일시정지는 현재 영상의 모델 전환을 포함한 처리 후 적용되며 요청 간격 대기는 즉시 해제합니다. 서버 재시작 후 살아 있는 작업자가 없으면 running을 pending/paused로 복구하고 수동 재개를 기다립니다. 결과 저장 후 상태 갱신 전에 중단된 경우 기존 분석 캐시를 재사용합니다. 단일 로컬 서버 전제이며 여러 서버 프로세스 간 분산 잠금은 구현하지 않습니다.

CSV 흐름은 `csv_import.py`(읽기·검증·ID 일치 연결), `import_ui.py`(미리보기와 명시적 저장), `Repository.import_dataset`(트랜잭션 저장), `export.research_bundle`(Jupyter ZIP)으로 구성합니다. 기존 분석 JSON과 글 표시를 유지합니다.

`channel_companies`는 `(channel_id, company_name)` 복합 PK, `competitor_scope`, `mapping_status`, `mapping_file`, `imported_at`을 저장합니다. 실제 데이터용 사용자 매핑만 저장하며 데모에는 적용하지 않습니다. 가져온 채널의 매핑만 교체합니다. 미연결·복수 기업을 자동 확정하지 않으며 조회 결과는 영상당 한 행입니다.

`mapping_ui.py`는 레퍼런스 표의 선택 영상에서 채널을 추출하고 필터 밖 영상까지 적용 범위를 보여 줍니다. `Repository.assign_channel_company`는 `BEGIN IMMEDIATE`에서 선택 영상·채널 ID·현재 연결 스냅샷을 재검증하고 선택 채널의 매핑만 지정 기업 하나로 교체합니다. 이미 단일 연결된 동일 기업은 변경하지 않습니다. 복수 연결을 정리할 때 선택 기업의 기존 `competitor_scope`는 유지하지만 다른 기업의 분류는 이전하지 않습니다. 여러 채널 변경은 한 트랜잭션이며 videos/analyses에는 쓰지 않습니다. 기업 연결 기능 자체는 기존 테이블을 재사용합니다.

`video_imports`는 `video_fk` PK/FK(영상 삭제 시 CASCADE), `import_file`, `imported_at`을 저장합니다. 마지막 가져오기 출처이고 `collected_at`과는 별개입니다. CSV가 더 오래된 경우 API 메타데이터는 보존하면서 연결과 가져오기 출처만 갱신합니다. 분석은 보존하며 수집 정보 변경만으로 자동 재분석하지 않습니다.

1. URL은 허용한 YouTube 호스트에서만 ID를 추출합니다. 임의 URL을 서버가 내려받지 않습니다.
2. 검색 결과는 세션에만 존재하고, 선택 저장한 영상만 DB로 이동합니다.
3. 분석은 모델/프롬프트 캐시를 먼저 조회합니다. 받은 최종 텍스트를 먼저 저장하고 항목 추출은 별도로 수행합니다. 문법·필드·시간 범위 오류가 리포트 저장을 막지 않습니다.
4. 키워드 검색은 소문자 토큰의 부분 문자열 일치 점수를 사용하며 일치하지 않는 영상은 제외합니다. 검색 대상은 분석 완료 데이터뿐입니다.
5. 기획에 조회수·좋아요·댓글 수를 보내지 않습니다. 정성 분석, 제작 조건, 기업 자료, 수정 시 직전 기획만 전달합니다.
6. 기획 스토리보드는 0초부터 요청 길이까지 연속이어야 합니다. 제공되지 않은 레퍼런스 ID는 거절합니다.
7. HTTP 실패/제한/타임아웃/빈 결과는 안전한 한국어 메시지로 바꿉니다. HTTP 오류 본문과 원본 예외는 노출하지 않습니다. 완료된 분석의 JSON 오류는 받은 리포트 저장을 막지 않습니다. 영상 분석의 503에만 선택된 다른 모델을 최대 2개까지 순차 호출합니다. 각 모델은 한 번만 시도하며 다른 오류와 기획은 자동 전환하지 않습니다.

## 보관과 삭제

### Gemini 요청 수명

`GeminiClient.generate`는 영상 입력일 때만 `candidate_models` 순서로 503 대체 호출을 수행합니다. monotonic deadline 하나를 모든 호출·지수 증가 휴식(jitter 포함)이 공유하고, 남은 시간만 각 자식 작업에 전달합니다. 완료 후 `last_model`로 실제 사용 모델을 기록합니다. 분석 서비스는 후보 모델들의 동일 프롬프트 캐시를 우선 조회하고, 성공 결과를 실제 모델 아래 저장합니다. 작업 생성 시 모델 목록을 저장하여 재시작 후에도 같은 정책으로 이어갑니다.

`gemini_transport.py`는 `subprocess.run(timeout=...)`으로 `shortform.gemini_worker`를 실행합니다. API 키와 요청은 명령 인수가 아닌 stdin으로 전달합니다. 기본 120초, UI/환경 변수에서 30~300초입니다. 시간 초과 시 자식 프로세스를 종료·회수하고 안전한 AppError를 반환합니다. 응답 HTTP 오류 본문과 stderr는 사용자 화면에 전달하지 않습니다. 작업은 DB에 접근하지 않으며 완료된 최종 답변을 부모 프로세스가 원문으로 저장하고 항목을 추출합니다. Google 측 요청 취소는 구현하지 않습니다. 테스트용으로 주입한 가짜 세션은 별도 프로세스 없이 호출 계약을 검증합니다.

실제 영상은 29일 TTL로 정리하며 FK로 분석을 제거하고 연결 기획도 삭제합니다. 실제 기획 기록 자체에도 29일 TTL을 적용합니다. 앱 실행 시와 독립 cleanup CLI에서 같은 함수를 사용합니다. 앱 미실행 기간에 대한 자동 실행 보장은 없으므로 장기 보관 시 외부 스케줄러가 필요합니다. 데모와 사용자가 등록한 기업 자료에는 영상 API TTL을 적용하지 않습니다.

## 확장 경계

| 예정 기능 | 확장 위치 | 현재 상태 |
|---|---|---|
| Instagram 릴스 | 별도 공식 수집 클라이언트, source 제약/모델 마이그레이션 | 미구현 |
| 기업 RAG | Retriever 구현 교체, 문서 청크/임베딩 테이블 추가 | 인터페이스만 존재 |
| AI 영상 검수 | 별도 출력 스키마와 검수 서비스 | 미구현 |
| 성과 대시보드 | 권한 있는 통계 수집과 독립 통계 테이블 | 미구현 |
| GA4 | 인증된 GA4 어댑터와 캠페인 연결 | 미구현 |
| 주간 보고서 | 승인된 성과 데이터, 보고서 모듈, 스케줄러 | 미구현 |

단일 SQLite와 화면 모듈 구조를 유지하며, 실제 요구가 생겼을 때만 작업 큐·벡터 DB·API 서버를 추가하도록 했습니다.
