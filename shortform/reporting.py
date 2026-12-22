"""Plain prose presentation, independent of Streamlit and model calls."""
from html import escape
import re

from .models import Analysis, Finding


def readable_report(text: str) -> str:
    """Add reading breaks only; retain the original words and punctuation.

    Existing short paragraphs stay intact. Long unbroken blocks are grouped
    at sentence boundaries, not rewritten or assigned invented topic headings.
    """
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    paragraphs = []
    for block in re.split(r'[\n\u2028\u2029]+', text):
        block = block.strip()
        if not block:
            continue
        if len(block) <= 450:
            paragraphs.append(block)
            continue
        # Whitespace after terminal punctuation excludes decimal points, URLs,
        # and timestamps. Keep any closing quotation mark with its sentence.
        sentences, start = [], 0
        for match in re.finditer(r'''[.!?。！？]["'”’」』)）]*[ \t]+''', block):
            sentences.append(block[start:match.end()].strip())
            start = match.end()
        if block[start:].strip():
            sentences.append(block[start:].strip())
        groups, current = [], []
        for part in sentences:
            current.append(part)
            if len(' '.join(current)) >= 240 or len(current) >= 3:
                groups.append(' '.join(current))
                current = []
        if current:
            tail = ' '.join(current)
            if groups and len(tail) < 90 and len(groups[-1]) + len(tail) < 450:
                groups[-1] += ' ' + tail
            else:
                groups.append(tail)
        paragraphs.extend(groups)
    return '\n\n'.join(paragraphs)


def prose_html(text: str, *, auto_paragraphs: bool = False) -> str:
    """Escape all untrusted content and bypass Markdown, including ~strikethrough~."""
    if auto_paragraphs:
        text = readable_report(text)
    paragraphs = [p.strip() for p in text.replace('\r\n', '\n').split('\n\n') if p.strip()]
    classes = 'analysis-prose analysis-report' if auto_paragraphs else 'analysis-prose'
    return f'<article class="{classes}">' + ''.join(
        '<p>' + escape(p) + '</p>' for p in paragraphs
    ) + '</article>'


def sentence(text: str, lead: str = '') -> str:
    """Only adjust common note endings; keep the observation's actual content."""
    text = text.strip()
    if text.endswith(('.', '?', '!', '다', '요')):
        return text if text.endswith(('.', '?', '!')) else text + '.'
    for suffix, ending in [('않음', '않습니다'), ('없음', '없습니다'), ('있음', '있습니다'),
                           ('보임', '보입니다'), ('함', '합니다'), ('됨', '됩니다')]:
        if text.endswith(suffix):
            return text[:-len(suffix)] + ending + '.'
    return f'{lead} “{text}”입니다.'.strip()


def finding_prose(finding: Finding, lead: str) -> str:
    body = sentence(finding.text, lead)
    if finding.status == '추정':
        body += ' 이는 관찰을 바탕으로 한 추정입니다.'
    elif finding.status == '확인 불가':
        body += ' 이 내용은 영상만으로 확인할 수 없습니다.'
    return f'{body} (근거: {finding.evidence})'


def analysis_prose(value: Analysis) -> str:
    if value.report.strip():
        return value.report.strip()
    # Rendering only: do not invent new marketing observations for older records.
    paragraphs = [
        f'이 영상은 {value.content_type} 콘텐츠입니다. '
        + finding_prose(value.topic, '중심 주제는') + ' '
        + finding_prose(value.target, '예상 시청자에 대한 해석은'),
        finding_prose(value.hook, '초반에 시선을 끄는 방식은') + ' '
        + finding_prose(value.visual_style, '자막과 화면의 특징은'),
    ]
    if value.timeline:
        paragraphs.append('영상의 흐름을 순서대로 살펴보면, ' + ' '.join(
            f'{s.start}~{s.end}초에는 {sentence(s.description)} (관찰 근거: {s.evidence}).' for s in value.timeline
        ))
    paragraphs.append(finding_prose(value.message_delivery, '메시지 전달 방식은') + ' '
                      + finding_prose(value.cta, '시청자 행동을 유도하는 요소는'))
    if value.marketing:
        m = value.marketing
        paragraphs.append(' '.join(finding_prose(f, '특징적인 표현은') for f in m.distinctive_elements)
                          + ' ' + finding_prose(m.memes, '밈·유행 표현에 대한 판단은'))
        paragraphs.append(' '.join(finding_prose(f, '주목할 지점은') for f in m.attention_points)
                          + ' ' + finding_prose(m.audience_appeal, '시청자에게 호소하는 지점은')
                          + ' ' + finding_prose(m.brand_connection, '브랜드와의 연결은'))
        paragraphs.append('제작에 적용할 아이디어도 살펴볼 수 있습니다. ' + ' '.join(sentence(t) for t in m.adaptation_ideas))
    if value.takeaways:
        paragraphs.append('이 영상에서 제작에 참고할 내용은 다음과 같습니다. ' + ' '.join(sentence(t) for t in value.takeaways))
    if value.limitations:
        paragraphs.append('해석할 때 고려할 한계도 있습니다. ' + ' '.join(sentence(t) for t in value.limitations))
    return '\n\n'.join(paragraphs)
