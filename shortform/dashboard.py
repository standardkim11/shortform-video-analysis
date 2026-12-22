"""Presentation for one selected video. All values are observed snapshot data."""
import re
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

import streamlit as st

from .thumbnails import safe_thumbnail_url

KST = timezone(timedelta(hours=9))
CSS = Path(__file__).with_name('dashboard.css').read_text(encoding='utf-8')


def format_count(value: int | None) -> str:
    return '미제공' if value is None else f'{value:,}'


def format_date(value: str | None, include_time=False) -> str:
    if not value:
        return '미확인'
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST).strftime('%Y.%m.%d %H:%M KST' if include_time else '%Y.%m.%d')
    except (ValueError, TypeError):
        return '미확인'


def format_duration(seconds: int) -> str:
    if seconds <= 0:
        return '길이 미확인'
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes}:{seconds:02}'


def original_url(row: dict) -> str:
    if row['source'] == 'youtube' and re.fullmatch(r'[A-Za-z0-9_-]{11}', row['video_id']):
        return 'https://www.youtube.com/watch?v=' + row['video_id']
    return ''


def overview_html(row: dict) -> str:
    demo = row['source'] == 'demo'
    title, channel = escape(row['title']), escape(row['channel'])
    thumb = safe_thumbnail_url(row.get('thumbnail_url'))
    duration = format_duration(row['duration_seconds'])
    if demo:
        headlines = {
            'demo_001': ('함께 참여하는', '교실의 시작', 'CLASSROOM IDEAS'),
            'demo_002': ('가상공간 수업,', '세 단계로 준비', 'STEP BY STEP'),
            'demo_003': ('디지털 수업,', '교사가 묻다', 'TEACHER Q&A'),
            'demo_004': ('어떤 미션을', '고르시겠어요?', 'CHOOSE YOUR MISSION'),
        }
        line1, line2, kicker = headlines.get(row['video_id'], ('새로운 수업', '새로운 아이디어', 'DEMO PREVIEW'))
        preview = (f'<div class="video-preview demo-preview" role="img" aria-label="가상 데모 썸네일: {title}">'
                   '<span class="demo-tag">가상 썸네일</span>'
                   f'<span class="preview-kicker">{kicker}</span>'
                   f'<strong class="preview-headline">{line1}<br>{line2}</strong>'
                   '<span class="preview-caption">실제 영상 이미지가 아닌 화면 예시입니다</span>'
                   f'<span class="duration-tag">{duration}</span></div>')
    elif thumb:
        preview = (f'<div class="video-preview"><img src="{escape(thumb, quote=True)}" '
                   f'alt="{title} 영상 썸네일" referrerpolicy="no-referrer" loading="lazy">'
                   f'<span class="duration-tag">{duration}</span></div>')
    else:
        preview = ('<div class="video-preview empty-preview" role="img" aria-label="썸네일 미수집">'
                   '<span class="empty-icon" aria-hidden="true">▧</span><strong>썸네일 미수집</strong>'
                   '<span>영상 정보를 갱신하면 썸네일도 함께 가져옵니다.</span>'
                   f'<span class="duration-tag">{duration}</span></div>')
    source_label = '가상 데모' if demo else 'YouTube'
    analysis_label = '분석 저장됨' if row.get('analysis') else '분석 전'
    state_class = 'is-ready' if row.get('analysis') else 'is-pending'
    tags = ''.join(f'<span class="keyword-chip">{escape(k)}</span>' for k in row.get('keywords', [])[:5])
    return (f'<style>{CSS}</style><section class="video-overview" aria-label="선택 영상 정보">{preview}'
            '<div class="video-details"><div class="video-badges">'
            f'<span class="source-chip {"is-demo" if demo else "is-youtube"}">{source_label}</span>'
            f'<span class="state-chip {state_class}">{analysis_label}</span></div>'
            f'<h2 class="video-title">{title}</h2><p class="video-channel">{channel}</p>'
            '<dl class="video-metadata">'
            f'<div><dt>게시일</dt><dd>{format_date(row["published_at"])}</dd></div>'
            f'<div><dt>영상 길이</dt><dd>{duration}</dd></div></dl>'
            f'<div class="video-keywords">{tags}</div></div></section>')


def show_video_dashboard(row: dict):
    st.html(overview_html(row))
    st.markdown('**영상 통계**')
    columns = st.columns(3)
    demo = row['source'] == 'demo'
    for column, label, field in zip(columns, ('조회수', '좋아요', '댓글'), ('views', 'likes', 'comments')):
        with column:
            st.metric(label, format_count(row[field]), help='가상 샘플 수치입니다.' if demo else 'YouTube API 수집 시점의 누적 수치입니다. 미제공은 0과 다릅니다.')
    source = '가상 샘플 수치' if demo else 'YouTube API · 수집 시점의 누적 수치'
    st.caption(f'{source}  ·  수집 {format_date(row["collected_at"], include_time=True)}')
    if any(row[field] is None for field in ('views', 'likes', 'comments')):
        st.caption('미제공은 API 응답에 해당 수치가 없다는 뜻이며 0으로 계산하지 않습니다.')
