import json

from .config import ROOT
from .db import now
from .errors import AppError
from .models import Analysis, Brief, Plan, Video

DEMO_MODEL = 'demo-template-v1'


def fixtures():
    return json.loads((ROOT / 'data' / 'samples.json').read_text(encoding='utf-8'))


def sample_videos() -> list[Video]:
    return [Video(**{k: v for k, v in row.items() if k in Video.model_fields}, source='demo',
                  url=f'demo://{row["video_id"]}', collected_at=now()) for row in fixtures()]


def demo_analysis(video: dict) -> Analysis:
    row = next((r for r in fixtures() if r['video_id'] == video['video_id']), None)
    if not row or video['source'] != 'demo':
        raise AppError('데모 분석은 제공된 가상 샘플에만 사용할 수 있습니다.')
    def finding(text, status='관찰', evidence='가상 예시의 설정이며 실제 영상 관찰이 아님'):
        return {'text': text, 'status': status, 'evidence': evidence}
    end = row['duration_seconds']
    angle = {
        'demo_001': ('교실에서 손을 들지 않는 상황을 질문 하나로 압축하는 점',
                     '교사가 겪는 참여 부족의 고민을 자기 경험과 연결하도록 제안하는 공감 포인트',
                     '실제 수업의 고민을 하나만 고르고 질문과 간단한 도식으로 전개하는 구조'),
        'demo_002': ('화면 목업과 단계 번호로 준비 과정을 작은 단위로 보여주는 점',
                     '막연한 준비 과정을 세 단계로 좁혀 이해 부담을 줄이려는 정보 구성',
                     '검증된 서비스 사용 과정을 세 장면으로 나누고 마지막에 체크리스트를 제시하는 구조'),
        'demo_003': ('질문 카드와 답변자 클로즈업을 번갈아 쓰는 점',
                     '디지털 도구가 오히려 준비 시간을 늘릴 수 있다는 의문을 먼저 꺼내는 지점',
                     '팀이 실제로 받는 질문 하나를 골라 확인된 근거와 함께 답하는 구성'),
        'demo_004': ('두 미션 카드를 나란히 제시해 시청자에게 선택을 맡기는 점',
                     '정답을 바로 주지 않고 어느 미션을 고를지 생각하게 하는 참여 포인트',
                     '실제로 제공 가능한 두 체험을 비교하고 선택 이유를 묻는 마무리'),
    }[row['video_id']]
    meme_text = ('두 선택지를 비교하는 밸런스 게임과 유사한 형식으로 추정되지만, 특정 밈의 인용은 확인 불가'
                 if row['video_id'] == 'demo_004' else
                 '특정 밈의 문구·음원·패러디는 이 가상 설정에서 확인 불가. 질문이나 단계 자막만으로 밈으로 분류하지 않음')
    marketing = {
        'distinctive_elements': [finding(angle[0], evidence=f'가상 설정 3~{end-5}초: {row["visual"]}')],
        'memes': finding(meme_text, '추정' if row['video_id'] == 'demo_004' else '확인 불가'),
        'attention_points': [finding(angle[1], '추정', f'가상 설정 0~3초의 질문과 3~{end-5}초의 전개를 해석')],
        'audience_appeal': finding('수업 아이디어를 찾는 교사가 자신의 문제와 연결하고 이후 참고하려 할 수 있다는 가설', '추정'),
        'brand_connection': finding('가상 설정에 특정 브랜드·서비스 기능 노출은 없으며 행동 제안은 시청자 참여에 초점을 둠'),
        'adaptation_ideas': [angle[2] + '. 실제 서비스와 효과는 확인 후 넣어야 함.'],
    }
    report = (
        f'이 글은 실제 영상을 시청한 결과가 아닌 가상 데모 분석입니다. “{row["title"]}”은 '
        f'{row["content_type"]} 콘텐츠로 설정되어 있습니다. 디지털 수업 아이디어를 찾는 교사가 '
        '관심을 가질 수 있다는 것이 예상 타깃에 대한 가설이며, 실제 시청자 통계는 없습니다.\n\n'
        f'도입부 0~3초에는 “{row["hook"]}”라는 질문을 제시합니다. '
        f'이어지는 3~{end-5}초에는 {row["visual"]}을 사용하고, 마지막 {end-5}~{end}초에는 '
        f'“{row["cta"]}”로 마무리하는 설정입니다. 질문에서 구체적인 예시를 거쳐 행동 제안으로 '
        '이어지는 흐름이므로, 도입에서 만든 기대가 본문에서 충분히 해소되는지 검토할 수 있습니다.\n\n'
        f'이 가상 영상에서 특징적인 부분은 {angle[0]}입니다. 눈여겨볼 포인트는 {angle[1]}입니다. '
        '이는 표현의 의도를 해석한 것으로, 실제 시청 지속 시간이나 반응을 확인한 결과는 아닙니다.\n\n'
        f'밈과 유행 표현에 대해서는 “{meme_text}”라고 구분할 수 있습니다. '
        '일반적인 표현 형식과 특정 밈을 구별해야 하며, 원본 출처나 현재 유행 여부를 이 예시만으로 '
        '단정할 수 없습니다.\n\n'
        '마케팅 관점에서는 교사의 수업 고민과 연결되는지가 중요한 검토 지점입니다. '
        f'마지막의 “{row["cta"]}”는 참여를 제안하지만 실제 댓글이나 저장을 늘렸다는 근거는 없습니다. '
        '가상 설정에는 특정 브랜드나 서비스 기능이 없어 구매 전환이나 광고 목적을 판단할 수 없습니다.\n\n'
        f'팀 콘텐츠에는 {angle[2]}를 응용하는 방안을 생각할 수 있습니다. '
        '이는 제작 아이디어이며 성과 보장이 아닙니다. 실제 서비스 내용과 표현 근거를 확인한 뒤 적용해야 하고, '
        '샘플 조회수는 가상 수치이므로 위 구성과 성과 사이의 인과관계를 설명하는 데 사용할 수 없습니다.'
    )
    return Analysis(
        report=report, marketing=marketing,
        topic=finding(row['title']), content_type=row['content_type'],
        target=finding('디지털 수업 아이디어를 찾는 교사', '추정'),
        hook=finding(row['hook'], evidence='가상 시나리오 0~3초'),
        timeline=[{'start': 0, 'end': 3, 'description': row['hook'], 'evidence': '가상 오프닝'},
                  {'start': 3, 'end': end-5, 'description': row['visual'], 'evidence': '가상 본문'},
                  {'start': end-5, 'end': end, 'description': row['cta'], 'evidence': '가상 엔딩'}],
        visual_style=finding(row['visual']), message_delivery=finding('질문 → 구체 예시 → 행동 제안'),
        cta=finding(row['cta']), takeaways=['초반 질문과 마지막 행동 제안을 연결하는 구성을 기획에 참고'],
        limitations=['모든 수치와 내용은 가상 샘플입니다. 실제 영상 분석이 아닙니다.',
                     '조회수와 구성 요소 사이의 인과관계는 검증되지 않았습니다.'],
    )


def demo_plan(brief: Brief, references, documents, previous=None) -> Plan:
    end = brief.duration
    middle = max(4, end-3)
    rule = '등록한 기업 자료를 검토한 후 실제 서비스 장면과 문구를 확정하세요.' if documents else '기업 정보 미등록: 서비스 기능은 확인 후 삽입하세요.'
    return Plan(
        concept=f'[데모 템플릿] {brief.target}에게 질문으로 시작하는 {brief.objective} 콘텐츠',
        titles=[f'{brief.target}을 위한 {end}초 아이디어', f'{brief.message[:40]} — 함께 생각해 보기'],
        storyboard=[
            {'start': 0, 'end': 3, 'scene': '타깃의 고민을 질문 카드로 제시',
             'narration': f'{brief.target} 여러분, 이런 고민이 있나요?',
             'production': '세로 화면 중앙에 질문, 손 동작 클로즈업', 'subtitle': '이런 고민이 있나요?'},
            {'start': 3, 'end': middle, 'scene': '전달 메시지를 도식으로 시각화',
             'narration': brief.message, 'production': '검증된 자료 또는 직접 제작한 목업 사용. ' + rule,
             'subtitle': brief.message},
            {'start': middle, 'end': end, 'scene': '시청자에게 다음 행동 제안',
             'narration': '여러분의 생각을 댓글로 알려주세요.', 'production': '정지 카드와 댓글 아이콘',
             'subtitle': '여러분의 생각은?'}],
        caption=f'[가상 기획 예시] {brief.message}\n여러분의 경험을 댓글로 나눠 주세요.',
        hashtags=['#교육', '#에듀테크', '#수업아이디어'],
        references=[{'reference_id': r['id'], 'reason': f"가상 {r['analysis']['content_type']} 샘플의 질문형 도입을 적용한 예시입니다."} for r in references],
        checks=['LLM 없이 생성한 고정 템플릿입니다. 실제 브랜드 기획 승인본이 아닙니다.', rule,
                f'추가 요청(수동 반영 필요): {brief.request}' if brief.request else '기업 표현·영상 권리·자막 길이를 제작 전 검토하세요.',
                '이전 기획을 바탕으로 재생성한 데모입니다.' if previous else '예상 성과를 보장하지 않습니다.'],
    )
