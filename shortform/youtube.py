import re
from urllib.parse import parse_qs, urlparse

import requests

from .db import now
from .errors import AppError
from .models import Video
from .thumbnails import select_thumbnail


def video_id(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r'[A-Za-z0-9_-]{11}', value):
        return value
    try:
        parsed = urlparse(value)
        if parsed.scheme not in ('https', 'http') or parsed.username or parsed.password or parsed.port:
            raise ValueError()
        host = parsed.hostname
        parts = parsed.path.strip('/').split('/')
        if host == 'youtu.be' and len(parts) == 1:
            candidate = parts[0]
        elif host in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
            if parsed.path == '/watch':
                candidate = parse_qs(parsed.query).get('v', [''])[0]
            elif len(parts) == 2 and parts[0] in ('shorts', 'embed', 'live'):
                candidate = parts[1]
            else:
                raise ValueError()
        else:
            raise ValueError()
        if re.fullmatch(r'[A-Za-z0-9_-]{11}', candidate):
            return candidate
    except ValueError:
        pass
    raise AppError('올바른 YouTube 영상 URL 또는 11자리 영상 ID를 입력해 주세요.')


def duration_seconds(value: str) -> int:
    match = re.fullmatch(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?', value)
    if not match:
        raise AppError('YouTube에서 알 수 없는 영상 길이 형식을 반환했습니다.')
    d, h, m, s = (int(v or 0) for v in match.groups())
    return d * 86400 + h * 3600 + m * 60 + s


class YouTubeClient:
    def __init__(self, api_key: str, session=None):
        self.api_key = api_key
        self.session = session or requests.Session()

    def _get(self, endpoint, params):
        if not self.api_key:
            raise AppError('.env에 YOUTUBE_API_KEY를 등록해 주세요. 데모 모드에서는 키가 필요 없습니다.')
        try:
            response = self.session.get(f'https://www.googleapis.com/youtube/v3/{endpoint}',
                                        params={**params, 'key': self.api_key}, timeout=(10, 30))
            if response.status_code != 200:
                if response.status_code in (403, 429):
                    raise AppError('YouTube 요청이 제한되었습니다. API 활성화, 키 권한, 할당량을 확인해 주세요.')
                if response.status_code in (400, 401):
                    raise AppError('YouTube API 키 또는 요청 설정을 확인해 주세요.')
                raise AppError('YouTube 서버 요청에 실패했습니다. 잠시 후 다시 시도해 주세요.')
            payload = response.json()
            if not isinstance(payload.get('items'), list):
                raise AppError('YouTube 응답 형식이 올바르지 않습니다.')
            return payload
        except requests.RequestException:
            raise AppError('YouTube 연결이 실패하거나 시간이 초과되었습니다.') from None
        except (ValueError, AttributeError):
            raise AppError('YouTube 응답을 읽을 수 없습니다.') from None

    def details(self, ids: list[str], keywords=None) -> list[Video]:
        if not ids:
            return []
        payload = self._get('videos', {'part': 'snippet,statistics,contentDetails', 'id': ','.join(ids[:50])})
        videos = []
        try:
            for item in payload['items']:
                snippet, stats = item['snippet'], item.get('statistics', {})
                videos.append(Video(
                    video_id=item['id'], source='youtube', title=snippet['title'], channel=snippet['channelTitle'],
                    published_at=snippet['publishedAt'],
                    thumbnail_url=select_thumbnail(snippet.get('thumbnails')),
                    views=int(stats['viewCount']) if 'viewCount' in stats else None,
                    likes=int(stats['likeCount']) if 'likeCount' in stats else None,
                    comments=int(stats['commentCount']) if 'commentCount' in stats else None,
                    channel_id=item['snippet'].get('channelId', ''),
                    duration_seconds=duration_seconds(item['contentDetails']['duration']),
                    url=f'https://www.youtube.com/watch?v={item["id"]}', keywords=keywords or [], collected_at=now(),
                ))
        except (KeyError, ValueError, TypeError):
            raise AppError('YouTube 영상 정보의 필수 항목을 확인할 수 없습니다.') from None
        return videos

    def search(self, query: str, order='relevance', short=True, limit=20) -> list[Video]:
        if not query.strip():
            raise AppError('검색 키워드를 입력해 주세요.')
        if order not in ('relevance', 'date', 'viewCount'):
            raise AppError('지원하지 않는 정렬입니다.')
        result = self._get('search', {'part': 'snippet', 'q': query, 'type': 'video',
                                   'order': order, 'videoDuration': 'short' if short else 'any',
                                   'maxResults': min(max(limit, 1), 50), 'relevanceLanguage': 'ko'})
        ids = [item['id']['videoId'] for item in result['items'] if item.get('id', {}).get('videoId')]
        return self.details(ids, [query])

    def from_url(self, value: str) -> Video:
        result = self.details([video_id(value)])
        if not result:
            raise AppError('공개 영상을 찾을 수 없습니다. 삭제·비공개 여부와 URL을 확인해 주세요.')
        return result[0]
