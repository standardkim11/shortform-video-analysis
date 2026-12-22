"""Final answer storage is independent of optional structured field extraction."""
import json
from dataclasses import dataclass

from pydantic import ValidationError

from .models import Analysis, Finding, Segment
from .reporting import analysis_prose


def response_fields(raw_text, duration=None):
    def reject_constant(value):
        raise ValueError('Non-JSON constant')
    try:
        payload = json.loads(raw_text, parse_constant=reject_constant)
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    # Do not repair or invent a report when JSON is incomplete or unexpected.
    result = {'report': payload.get('report') if isinstance(payload.get('report'), str) else raw_text}
    for name in ('content_type',):
        if isinstance(payload.get(name), str):
            result[name] = payload[name]
    for name in ('topic', 'target', 'hook', 'visual_style', 'message_delivery', 'cta'):
        value = payload.get(name)
        if isinstance(value, dict):
            result[name] = finding_fields(value)
    for name in ('takeaways', 'limitations'):
        value = payload.get(name)
        if isinstance(value, list) and all(isinstance(x, str) for x in value):
            result[name] = value
    timeline = payload.get('timeline')
    if isinstance(timeline, list):
        try:
            segments = [Segment.model_validate(x, strict=True) for x in timeline]
            end = 0
            for segment in segments:
                if segment.start < end or (duration is not None and segment.end > duration):
                    raise ValueError('Invalid timeline')
                end = segment.end
            result['timeline'] = [x.model_dump() for x in segments]
        except (ValidationError, ValueError):
            pass
    marketing = payload.get('marketing')
    if isinstance(marketing, dict):
        extracted = {}
        for name in ('memes', 'audience_appeal', 'brand_connection'):
            if isinstance(marketing.get(name), dict):
                extracted[name] = finding_fields(marketing[name])
        for name in ('distinctive_elements', 'attention_points'):
            values = marketing.get(name)
            if isinstance(values, list):
                try:
                    extracted[name] = [Finding.model_validate(x, strict=True).model_dump() for x in values]
                except ValidationError:
                    pass
        ideas = marketing.get('adaptation_ideas')
        if isinstance(ideas, list) and all(isinstance(x, str) for x in ideas):
            extracted['adaptation_ideas'] = ideas
        result['marketing'] = extracted
    return result


def finding_fields(value):
    result = {key: value[key] for key in ('text', 'evidence') if isinstance(value.get(key), str)}
    if value.get('status') in ('관찰', '추정', '확인 불가'):
        result['status'] = value['status']
    return result


@dataclass
class SavedReport:
    """A received report need not satisfy the optional analysis schema."""
    data: dict

    @property
    def report(self):
        return self.data['report']

    def model_dump(self):
        return self.data


def read_response(raw_text, duration=None):
    data = response_fields(raw_text, duration)
    try:
        return Analysis.model_validate(data)
    except ValidationError:
        return SavedReport(data)


def report_text(data):
    if isinstance(data.get('report'), str) and data['report']:
        return data['report']
    try:
        return analysis_prose(Analysis.model_validate(data))
    except ValidationError:
        return data.get('raw_response', '')
