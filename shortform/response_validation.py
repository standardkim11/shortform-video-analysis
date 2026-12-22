"""Safe diagnostics: schema paths and error categories, never raw model output."""


ERROR_LABELS = {
    'json_invalid': 'JSON 문법 오류 또는 불완전한 JSON',
    'missing': '필수 항목 누락',
    'string_too_short': '문자열이 요구한 최소 길이보다 짧음',
    'too_short': '목록의 항목 수가 요구한 최소 개수보다 적음',
    'literal_error': '허용된 분류값과 다름',
    'int_parsing': '정수로 읽을 수 없는 값',
    'int_type': '정수가 필요한 항목',
    'int_from_float': '정수 초 대신 소수 값이 반환됨',
    'float_parsing': '숫자로 읽을 수 없는 값',
    'string_type': '문자열이 필요한 항목',
    'list_type': '목록이 필요한 항목',
    'dict_type': '객체가 필요한 항목',
    'model_type': '객체가 필요한 항목',
    'greater_than': '허용 최솟값 이하',
    'greater_than_equal': '허용 최솟값 미만',
    'less_than': '허용 최댓값 이상',
    'less_than_equal': '허용 최댓값 초과',
    'value_error': '항목 간 조건 불일치',
}


def validation_message(error, schema):
    # Only use field names defined by our schema. Pydantic inputs/context/messages
    # can contain arbitrary model content and must not be surfaced or persisted.
    known_fields = set()
    def visit(node):
        if isinstance(node, dict):
            known_fields.update(node.get('properties', {}))
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(schema.model_json_schema())
    errors = error.errors(include_input=False, include_context=False, include_url=False)
    details = []
    for item in errors[:3]:
        parts = []
        for part in item.get('loc', ()):
            if isinstance(part, int):
                parts.append(f'[{part}]')
            elif part in known_fields:
                parts.append(('.' if parts else '') + part)
            else:
                parts.append(('.' if parts else '') + '항목')
        path = ''.join(parts) or '응답 전체'
        reason = ERROR_LABELS.get(item['type'], '형식 또는 값의 조건 불일치')
        if item['type'] == 'value_error' and item.get('loc', (None,))[0:1] == ('timeline',):
            reason = '구간 종료 시간이 시작 시간보다 늦어야 함'
        details.append(f'{path}: {reason}')
    if len(errors) > 3:
        details.append(f'외 {len(errors) - 3}개 오류')
    return ('Gemini 응답의 항목 형식 안내: '
            + ' / '.join(details)
            + '. 자동 재호출하지 않습니다.')
