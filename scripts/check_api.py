"""Explicit live smoke check. Prints no credentials or raw HTTP error bodies."""
import argparse
import json
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shortform.config import settings
from shortform.db import Repository
from shortform.errors import AppError
from shortform.gemini import GeminiClient
from shortform.services import analyze
from shortform.youtube import YouTubeClient


def report(event, **fields):
    print(json.dumps({'event': event, **fields}, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--analyze', action='store_true', help='Analyze one stored live video; may incur API charges.')
    args = parser.parse_args()
    config = settings()
    report('settings', youtube_key_present=bool(config.youtube_key),
           gemini_key_present=bool(config.gemini_key), live_mode=config.mode == 'live')
    repo = Repository(config.db_path)
    if args.analyze:
        candidates = [r for r in repo.videos('youtube') if 10 <= r['duration_seconds'] <= 60]
        if not candidates:
            report('analysis', ok=False, reason='No stored 10-60 second live video')
            return 1
        row = min(candidates, key=lambda r: r['duration_seconds'])
        report('analysis_started', title=row['title'], duration_seconds=row['duration_seconds'])
        result, cached = analyze(repo, row, 'live', GeminiClient(config.gemini_key, config.model))
        report('analysis', ok=True, cached=cached, observed_segments=len(result.timeline),
               topic_status=result.topic.status, video_id=row['video_id'])
        return 0
    ok = True
    try:
        videos = YouTubeClient(config.youtube_key).search('교육 에듀테크 shorts', limit=10)
        report('youtube_search', ok=True, result_count=len(videos))
        candidates = [v for v in videos if 10 <= v.duration_seconds <= 60]
        if candidates:
            chosen = min(candidates, key=lambda v: v.duration_seconds)
            repo.save_video(chosen)
            report('youtube_saved', title=chosen.title, duration_seconds=chosen.duration_seconds,
                   video_id=chosen.video_id)
    except AppError as exc:
        report('youtube_search', ok=False, reason=str(exc))
        ok = False
    if config.gemini_key:
        try:
            response = requests.get('https://generativelanguage.googleapis.com/v1beta/models',
                                    headers={'x-goog-api-key': config.gemini_key}, timeout=(10, 30))
            if response.status_code == 200:
                names = [m['name'].removeprefix('models/') for m in response.json().get('models', [])]
                report('gemini_models', ok=True, configured_model_available=config.model in names,
                       candidates=[n for n in names if n.startswith('gemini-') and 'flash' in n][:12])
            else:
                report('gemini_models', ok=False, http_status=response.status_code)
                ok = False
        except requests.RequestException:
            report('gemini_models', ok=False, reason='Network connection failed or timed out')
            ok = False
    else:
        ok = False
    return 0 if ok else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except AppError as exc:
        report('failed', reason=str(exc))
        sys.exit(1)
    except Exception as exc:
        report('failed', error_type=type(exc).__name__)
        sys.exit(1)
