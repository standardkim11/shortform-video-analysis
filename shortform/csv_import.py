"""Offline CSV validation and exact channel-ID joins. No model or network calls."""
import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pandas as pd

from .errors import AppError
from .models import Video
from .thumbnails import safe_thumbnail_url
from .youtube import video_id

CHANNEL = re.compile(r'UC[A-Za-z0-9_-]{22}')


def read_csv(data: bytes) -> pd.DataFrame:
    if len(data) > 20 * 1024 * 1024:
        raise AppError('CSV는 파일당 20MB까지 불러올 수 있습니다.')
    for encoding in ('utf-8-sig', 'cp949'):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise AppError('UTF-8 또는 CP949 인코딩의 CSV를 사용해 주세요.')
    try:
        header = next(csv.reader(io.StringIO(text)))
        names = [v.strip() for v in header]
        if len(names) != len(set(names)):
            raise AppError('CSV에 같은 이름의 열이 중복되어 있습니다.')
        frame = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
        frame.columns = names
        if len(frame) > 10000:
            raise AppError('CSV는 파일당 10,000행까지 불러올 수 있습니다.')
        return frame
    except (pd.errors.ParserError, pd.errors.EmptyDataError, StopIteration, csv.Error, ValueError):
        raise AppError('CSV 형식을 읽을 수 없습니다. 쉼표로 구분한 CSV인지 확인해 주세요.') from None


def cell(row, *names):
    for name in names:
        value = str(row.get(name, '')).strip()
        if value:
            return value
    return ''


def parse_mappings(frame):
    if not {'channel_id', 'company_name'} <= set(frame.columns):
        raise AppError('기업 매핑 CSV에는 channel_id, company_name 열이 필요합니다.')
    result = {}
    for index, row in frame.iterrows():
        cid, name = cell(row, 'channel_id'), cell(row, 'company_name')
        # Unmapped companies from the prior cohort are allowed, but cannot join.
        if not cid:
            continue
        if not CHANNEL.fullmatch(cid) or not name:
            raise AppError(f'기업 매핑 CSV {index + 2}행: 채널 ID 또는 기업명이 올바르지 않습니다.')
        item = dict(channel_id=cid, company_name=name,
                    competitor_scope=cell(row, 'competitor_scope', 'scope'),
                    mapping_status=cell(row, 'mapping_status'))
        key = (cid, name)
        if key in result and result[key] != item:
            raise AppError(f'기업 매핑 CSV {index + 2}행: 같은 기업·채널의 분류가 서로 다릅니다.')
        result[key] = item
    return list(result.values())


def company_link(channel_id, mappings):
    matches = [r for r in mappings if r['channel_id'] == channel_id]
    names = sorted({r['company_name'] for r in matches})
    single = matches[0] if len(names) == 1 else {}
    return dict(company_name=names[0] if len(names) == 1 else '',
                company_candidates=names,
                company_link_status='미연결' if not names else '단일 매핑' if len(names) == 1 else '복수 기업 · 확인 필요',
                competitor_scope=single.get('competitor_scope', ''),
                mapping_status=single.get('mapping_status', ''),
                mapping_file=single.get('mapping_file', ''))


def timestamp(value, label):
    if not value:
        raise ValueError(f'{label} 값이 없습니다.')
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError()
        return dt.astimezone(timezone.utc)
    except ValueError:
        raise ValueError(f'{label}은 시간대가 포함된 ISO 날짜여야 합니다. 예: 2026-12-17T09:00:00+09:00') from None


def number(value, label, required=False):
    if not value or value.lower() in ('nan', 'none', 'null'):
        if required:
            raise ValueError(f'{label} 값이 없습니다.')
        return None
    if not re.fullmatch(r'\d+(?:\.0+)?', value.replace(',', '')):
        raise ValueError(f'{label}은 0 이상의 정수여야 합니다.')
    return int(value.replace(',', '').split('.')[0])


@dataclass
class ImportPreview:
    videos: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    duplicates: int = 0


def parse_videos(frame, current_time=None):
    current_time = current_time or datetime.now(timezone.utc)
    result = ImportPreview()
    seen, conflicts = {}, set()
    for index, row in frame.iterrows():
        try:
            if cell(row, 'source') not in ('', 'youtube') or cell(row, 'platform') not in ('', 'youtube'):
                raise ValueError('실제 YouTube 수집 CSV만 가져올 수 있습니다. 데모 자료는 분리해 주세요.')
            vid = video_id(cell(row, 'video_id') or cell(row, 'video_url', 'url'))
            url = cell(row, 'video_url', 'url')
            if url and video_id(url) != vid:
                raise ValueError('video_id와 영상 URL이 일치하지 않습니다.')
            cid = cell(row, 'channel_id')
            if not CHANNEL.fullmatch(cid):
                raise ValueError('channel_id가 없거나 형식이 올바르지 않습니다.')
            collected = timestamp(cell(row, 'video_collected_at', 'collected_at_video', 'collected_at'), '수집일')
            if collected <= current_time - timedelta(days=29):
                raise ValueError('수집 후 29일이 지난 자료입니다. 원본 수집기를 통해 갱신한 CSV를 사용해 주세요.')
            if collected > current_time + timedelta(minutes=5):
                raise ValueError('수집일이 현재보다 미래입니다.')
            published = timestamp(cell(row, 'video_published_at', 'published_at_video', 'published_at'), '게시일')
            title = cell(row, 'title')
            if not title:
                raise ValueError('영상 제목이 없습니다.')
            video = Video(video_id=vid, source='youtube', channel_id=cid, title=title,
                          channel=cell(row, 'channel_name', 'channel', 'channel_title') or cid,
                          published_at=published.isoformat(), collected_at=collected.isoformat(),
                          duration_seconds=number(cell(row, 'duration_seconds'), '영상 길이', True),
                          views=number(cell(row, 'video_views', 'view_count_video', 'view_count', 'views'), '조회수'),
                          likes=number(cell(row, 'like_count', 'likes'), '좋아요'),
                          comments=number(cell(row, 'comment_count', 'comments'), '댓글'),
                          thumbnail_url=safe_thumbnail_url(cell(row, 'thumbnail_url')),
                          url=f'https://www.youtube.com/watch?v={vid}')
            if vid in seen:
                result.duplicates += 1
                if seen[vid] != video:
                    conflicts.add(vid)
                    raise ValueError('같은 video_id의 영상 정보가 서로 달라 해당 ID 전체를 제외합니다.')
            else:
                seen[vid] = video
        except (ValueError, AppError) as exc:
            result.errors.append({'CSV 행': index + 2, 'video_id': cell(row, 'video_id'), '제외 사유': str(exc)})
    result.videos = [v for k, v in seen.items() if k not in conflicts]
    return result
