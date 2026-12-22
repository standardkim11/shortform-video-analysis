from html.parser import HTMLParser
import re
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from shortform.db import Repository
from shortform.demo import demo_analysis, sample_videos
from shortform.gemini import GeminiClient
from shortform.models import PROMPT_VERSION, Analysis, AnalysisResponse
from shortform.reporting import analysis_prose, prose_html, readable_report
from shortform.services import analyze


def old_payload():
    return demo_analysis(sample_videos()[0].model_dump()).model_dump(exclude={'report', 'marketing'})


def test_existing_analysis_readable_as_prose_without_new_claims():
    old = Analysis.model_validate(old_payload())
    text = analysis_prose(old)
    assert old.marketing is None and not old.report
    assert old.hook.text in text and old.hook.evidence in text
    assert old.target.status in text
    assert old.limitations[0] in text
    assert '0~3초' in text
    assert '특정 밈' not in text


def test_new_generation_requires_marketing_and_report():
    with pytest.raises(ValidationError):
        AnalysisResponse.model_validate(old_payload())


def test_all_demo_samples_have_complete_prose_and_marketing():
    for sample in sample_videos():
        value = demo_analysis(sample.model_dump())
        AnalysisResponse.model_validate(value.model_dump())
        assert len(value.report.split('\n\n')) == 6
        assert '가상' in value.report and '성과' in value.report
        assert value.marketing.memes.status in ('추정', '확인 불가')
        assert value.marketing.attention_points[0].evidence
        assert value.marketing.adaptation_ideas


def test_markdown_and_html_stay_literal_in_prose():
    text = '0~3초 도입, 3~10초 본문. ~~취소선 아님~~ **강조 아님**\n\n<script>alert(1)</script> & <img src=x>'
    html = prose_html(text)
    tags, data = [], []
    class Parser(HTMLParser):
        def handle_starttag(self, tag, attrs):
            tags.append(tag)
        def handle_data(self, value):
            data.append(value)
    Parser().feed(html)
    assert tags == ['article', 'p', 'p']
    assert '<script>' not in html and '<img' not in html
    assert '0~3초' in ''.join(data) and '~~취소선 아님~~' in ''.join(data)


def test_report_display_does_not_lose_stored_text():
    value = demo_analysis(sample_videos()[0].model_dump())
    assert analysis_prose(value) == value.report


def test_unbroken_report_gets_readable_paragraphs_without_rewriting():
    sample = demo_analysis(sample_videos()[0].model_dump())
    original = sample.report.replace('\n\n', ' ')
    formatted = readable_report(original)
    assert formatted.count('\n\n') >= 3
    assert re.sub(r'\s+', '', formatted) == re.sub(r'\s+', '', original)
    assert readable_report(formatted) == formatted
    assert prose_html(original, auto_paragraphs=True).count('<p>') >= 4
    assert readable_report(sample.report) == sample.report


def test_report_breaks_preserve_numbers_quotes_and_escaped_content():
    sentence = '0~3초에 3.14라는 숫자와 https://example.com/page를 보여 줍니다. '
    text = (sentence + '“이 장면에 주목하세요.” ' + '<script>실행 금지</script>라는 문구도 보입니다. ') * 8
    formatted = readable_report(text)
    assert re.sub(r'\s+', '', formatted) == re.sub(r'\s+', '', text)
    assert formatted.count('3.14') == 8 and formatted.count('https://example.com/page') == 8
    html = prose_html(text, auto_paragraphs=True)
    assert '<script>' not in html and html.count('<p>') > 1
    assert readable_report('첫 문단.\r\n둘째 문단.\r\n \r\n마지막 문단.') == '첫 문단.\n\n둘째 문단.\n\n마지막 문단.'
    assert readable_report('문장 끝 기호가 없는 글 ' * 100).count('\n\n') == 0


def test_analysis_prompt_requests_specific_marketing_evidence():
    client = GeminiClient('', 'test-model')
    client.generate = Mock()
    client.analyze({'duration_seconds':30, 'url':'https://www.youtube.com/watch?v=abcdefghijk'})
    prompt, schema, url = client.generate.call_args.args
    assert schema is AnalysisResponse
    assert all(word in prompt for word in ('밈', '패러디', '반전', '공감', '브랜드', '추정', '5~7개 문단'))
    assert '특정 밈 확인 불가' in prompt


def test_old_cache_preserved_and_new_analysis_uses_new_version(tmp_path):
    repo = Repository(tmp_path / 'cache.db')
    video = sample_videos()[0].model_copy(update={'source':'youtube'})
    video_fk = repo.save_video(video)
    old = Analysis.model_validate(old_payload())
    repo.save_analysis(video_fk, 'test-model', 'analysis-v1', old)
    client = Mock(model='test-model')
    client.analyze.return_value = demo_analysis(sample_videos()[0].model_dump())
    current, cached = analyze(repo, repo.videos('youtube')[0], 'live', client)
    assert not cached and client.analyze.call_count == 1
    assert repo.cached_analysis(video_fk, 'test-model', 'analysis-v1').marketing is None
    assert repo.cached_analysis(video_fk, 'test-model', PROMPT_VERSION).report == current.report
    assert analyze(repo, repo.videos('youtube')[0], 'live', client)[1]
    assert client.analyze.call_count == 1
