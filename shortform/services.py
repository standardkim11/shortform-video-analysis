from .demo import DEMO_MODEL, demo_analysis, demo_plan, sample_videos
from .errors import AppError, InvalidModelOutput
from .models import PROMPT_VERSION, validate_analysis, validate_plan
from .responses import read_response


def seed_demo(repo):
    count = 0
    existing = {r['video_id'] for r in repo.videos('demo')}
    for video in sample_videos():
        if video.video_id not in existing:
            repo.save_video(video)
            count += 1
    if not repo.documents('demo'):
        repo.save_document('demo', '[가상 예시] 브랜드 작성 원칙',
                           '이 문서는 기능 확인용 가상 가이드입니다. 글로브포인트의 실제 서비스 정보가 아닙니다. '
                           '친근한 존댓말을 사용하고 확인되지 않은 교육 효과·가격·기능을 주장하지 않습니다.')
    return count


def analyze(repo, row, mode, client=None, force=False):
    if (row['source'] == 'demo') != (mode == 'demo'):
        raise AppError('데모와 실제 데이터의 분석 모드가 다릅니다.')
    if row['duration_seconds'] <= 0 or row['duration_seconds'] > 600:
        raise AppError('초기 버전은 길이를 확인할 수 있는 1~600초 영상만 분석합니다.')
    model = DEMO_MODEL if mode == 'demo' else client.model
    candidates = (model,) if mode == 'demo' else getattr(client, 'candidate_models', (model,))
    if not isinstance(candidates, (tuple, list)):
        candidates = (model,)
    if not force:
        for candidate in candidates:
            cached = repo.cached_analysis(row['id'], candidate, PROMPT_VERSION)
            if cached:
                if mode != 'demo':
                    client.last_model = candidate
                    client.attempts = []
                return cached, True
    if mode == 'demo':
        result = validate_analysis(demo_analysis(row), row['duration_seconds'])
        repo.save_analysis(row['id'], model, PROMPT_VERSION, result)
        return result, False
    notes = ''
    try:
        result = client.analyze(row)
    except InvalidModelOutput as exc:
        text, used, notes = exc.final_text, exc.model, str(exc)
    else:
        text = getattr(client, 'last_output_text', None)
        if not isinstance(text, str) or not text:
            text = result.model_dump_json()
        used = getattr(client, 'last_model', None)
        try:
            validate_analysis(result, row['duration_seconds'])
        except ValueError:
            notes = '시간 구간이 겹치거나 영상 길이를 초과하여 timeline 컬럼을 비웠습니다.'
    key = getattr(client, 'api_key', None)
    if isinstance(key, str) and key:
        text = text.replace(key, '[API_KEY_REDACTED]')
    used = used if isinstance(used, str) and used else model
    # Save before extracting columns. No schema failure can discard this answer.
    repo.save_response(row['id'], used, PROMPT_VERSION, text, notes)
    client.last_model = used
    return read_response(text, row['duration_seconds']), False


def create_plan(repo, brief, mode, references, documents, client=None, previous=None):
    scope = 'demo' if mode == 'demo' else 'youtube'
    if any(r['source'] != scope for r in references) or any(d['scope'] != scope for d in documents):
        raise AppError('데모와 실제 자료를 함께 기획에 사용할 수 없습니다.')
    if sum(len(d['body']) for d in documents) > 30000:
        raise AppError('기업 자료 총 길이는 초기 버전에서 30,000자 이내로 줄여 주세요.')
    try:
        result = demo_plan(brief, references, documents, previous) if mode == 'demo' else client.plan(brief, references, documents, previous)
        validate_plan(result, brief.duration, {r['id'] for r in references})
    except ValueError:
        raise AppError('기획안의 시간 구간 또는 참고 출처가 올바르지 않아 저장하지 않았습니다.') from None
    repo.save_plan(scope, brief, result, references, documents, DEMO_MODEL if mode == 'demo' else client.model)
    return result
