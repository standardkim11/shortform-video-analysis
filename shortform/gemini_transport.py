import json
import os
from pathlib import Path
import subprocess
import sys

from .errors import AppError


def timeout_message(seconds):
    return (f'Gemini 대기 제한 {seconds:g}초에 도달했거나 통신 시간이 초과되어 이번 요청을 중단했습니다. '
            '새 결과는 저장하지 않았고 기존 결과는 유지됩니다. 자동 재시도하지 않습니다. '
            'Google 서버에서 이미 시작된 처리·과금까지 취소되는 것은 보장되지 않습니다.')


def run_bounded(command, data, seconds):
    """run(timeout) kills and reaps the child before raising TimeoutExpired."""
    try:
        completed = subprocess.run(
            command, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=seconds, check=False,
            cwd=Path(__file__).resolve().parents[1],
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    except subprocess.TimeoutExpired:
        raise AppError(timeout_message(seconds)) from None
    except OSError:
        raise AppError('Gemini 요청 작업을 시작할 수 없습니다. Python 실행 환경을 확인해 주세요.') from None
    if completed.returncode != 0:
        raise AppError('Gemini 요청 작업이 종료되었습니다. 새 결과는 저장하지 않았습니다.')
    return completed.stdout


def request_with_deadline(api_key, body, seconds):
    data = json.dumps({'api_key': api_key, 'body': body, 'seconds': seconds}).encode('utf-8')
    output = run_bounded([sys.executable, '-m', 'shortform.gemini_worker'], data, seconds)
    try:
        return json.loads(output)
    except (ValueError, UnicodeDecodeError):
        raise AppError('Gemini 요청 작업의 응답을 읽을 수 없습니다. 새 결과는 저장하지 않았습니다.') from None
