from typing import Literal

from pydantic import BaseModel, Field, model_validator

Source = Literal['demo', 'youtube']
PROMPT_VERSION = 'analysis-v2-marketing'


class Video(BaseModel):
    platform: str = 'youtube'
    video_id: str
    source: Source
    title: str
    channel: str
    published_at: str
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    duration_seconds: int = Field(ge=0)
    url: str
    keywords: list[str] = Field(default_factory=list)
    collected_at: str
    thumbnail_url: str = ''
    channel_id: str = ''


class Finding(BaseModel):
    text: str
    status: Literal['관찰', '추정', '확인 불가']
    evidence: str = Field(description='관찰 근거 및 초 단위 시점. 근거가 없으면 확인 불가.')


class Segment(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    description: str
    evidence: str

    @model_validator(mode='after')
    def ordered(self):
        if self.end <= self.start:
            raise ValueError('구간 종료는 시작보다 커야 합니다.')
        return self


class MarketingAnalysis(BaseModel):
    distinctive_elements: list[Finding] = Field(min_length=1, description='이 영상에서 구체적으로 눈에 띄는 표현·연출과 시점 근거')
    memes: Finding = Field(description='밈·패러디·유행 어투·음원·편집 문법. 식별 불확실성과 실제 관찰을 구분')
    attention_points: list[Finding] = Field(min_length=1, description='유머·반전·대비·공감 등 주목할 순간과 근거')
    audience_appeal: Finding = Field(description='어떤 욕구·감정·문제에 호소하는지. 반응·공유·저장 동기는 가설')
    brand_connection: Finding = Field(description='브랜드·제품·서비스 노출과 가치 제안. 없거나 불명확하면 명시')
    adaptation_ideas: list[str] = Field(min_length=1, description='팀 콘텐츠에 참고할 구체적인 구성 및 제작 제안')


class Analysis(BaseModel):
    topic: Finding
    content_type: str
    target: Finding
    hook: Finding
    timeline: list[Segment]
    visual_style: Finding
    message_delivery: Finding
    cta: Finding
    takeaways: list[str]
    limitations: list[str]
    # Defaults preserve existing v1 SQLite records without an API call or migration.
    report: str = ''
    marketing: MarketingAnalysis | None = None


class AnalysisResponse(Analysis):
    """New generations must contain the report; old stored records remain readable."""
    report: str = Field(min_length=80, description='한국어 5~7개 자연스러운 문단. 제목·목록·표·Markdown 없이 서술. 근거 시점과 추정 구분 포함')
    marketing: MarketingAnalysis


class Scene(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    scene: str
    narration: str
    production: str
    subtitle: str


class Citation(BaseModel):
    reference_id: int
    reason: str


class Plan(BaseModel):
    concept: str
    titles: list[str] = Field(min_length=1)
    storyboard: list[Scene] = Field(min_length=1)
    caption: str
    hashtags: list[str]
    references: list[Citation]
    checks: list[str]


class Brief(BaseModel):
    objective: str = Field(min_length=1, max_length=1000)
    target: str = Field(min_length=1, max_length=1000)
    duration: int = Field(ge=10, le=180)
    message: str = Field(min_length=1, max_length=2000)
    request: str = Field(default='', max_length=2000)


def validate_analysis(value: Analysis, duration: int) -> Analysis:
    last_end = 0
    for segment in value.timeline:
        if segment.start < last_end or segment.end > duration:
            raise ValueError('영상 분석 구간이 겹치거나 영상 길이를 초과합니다.')
        last_end = segment.end
    return value


def validate_plan(value: Plan, duration: int, reference_ids: set[int]) -> Plan:
    end = 0
    for scene in value.storyboard:
        if scene.start != end or scene.end <= scene.start:
            raise ValueError('스토리보드 시간은 0초부터 연속되어야 합니다.')
        end = scene.end
    if end != duration:
        raise ValueError('스토리보드 길이가 요청한 영상 길이와 다릅니다.')
    if any(c.reference_id not in reference_ids for c in value.references):
        raise ValueError('저장된 레퍼런스에 없는 출처가 포함되어 있습니다.')
    return value
