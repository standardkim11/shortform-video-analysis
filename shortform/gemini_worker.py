"""Isolated HTTP worker. Secrets arrive over stdin, never command arguments."""
import json
import sys

import requests


def request_result(session, api_key, body, seconds):
    try:
        response = session.post(
            'https://generativelanguage.googleapis.com/v1beta/interactions',
            headers={'x-goog-api-key': api_key, 'Content-Type': 'application/json'},
            json=body, timeout=(min(10, seconds), seconds))
        # Never forward raw HTTP error bodies (they may contain sensitive data).
        return {'kind': 'response', 'status': response.status_code,
                'payload': response.json() if response.status_code == 200 else None}
    except requests.Timeout:
        return {'kind': 'timeout'}
    except requests.RequestException:
        return {'kind': 'connection'}
    except (ValueError, TypeError):
        return {'kind': 'invalid'}


def main():
    try:
        data = json.load(sys.stdin)
        with requests.Session() as session:
            result = request_result(session, data['api_key'], data['body'], data['seconds'])
        sys.stdout.write(json.dumps(result, ensure_ascii=True))
    except Exception:
        # Parent reports a safe message; do not print requests, keys, or traceback.
        sys.stdout.write('{"kind":"worker_error"}')


if __name__ == '__main__':
    main()
