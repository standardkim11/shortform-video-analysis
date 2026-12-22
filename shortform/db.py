import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .models import Analysis, Video
from .responses import read_response, response_fields


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False)


class Repository:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS videos (
                    id INTEGER PRIMARY KEY,
                    platform TEXT NOT NULL,
                    video_id TEXT NOT NULL,
                    source TEXT NOT NULL CHECK(source IN ('demo','youtube')),
                    title TEXT NOT NULL, channel TEXT NOT NULL,
                    published_at TEXT NOT NULL,
                    views INTEGER, likes INTEGER, comments INTEGER,
                    duration_seconds INTEGER NOT NULL,
                    url TEXT NOT NULL, keywords TEXT NOT NULL,
                    collected_at TEXT NOT NULL,
                    thumbnail_url TEXT NOT NULL DEFAULT '',
                    UNIQUE(platform, video_id, source)
                );
                CREATE TABLE IF NOT EXISTS analyses (
                    id INTEGER PRIMARY KEY,
                    video_fk INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    model TEXT NOT NULL, prompt_version TEXT NOT NULL,
                    content_type TEXT NOT NULL, result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(video_fk, model, prompt_version)
                );
                CREATE INDEX IF NOT EXISTS analysis_type ON analyses(content_type);
                CREATE TABLE IF NOT EXISTS analysis_responses (
                    id INTEGER PRIMARY KEY,
                    video_fk INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                    model TEXT NOT NULL, prompt_version TEXT NOT NULL,
                    raw_text TEXT NOT NULL, error TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(video_fk, model, prompt_version)
                );
                CREATE TABLE IF NOT EXISTS company_documents (
                    id INTEGER PRIMARY KEY,
                    scope TEXT NOT NULL CHECK(scope IN ('demo','youtube')),
                    title TEXT NOT NULL, body TEXT NOT NULL,
                    updated_at TEXT NOT NULL, UNIQUE(scope, title)
                );
                CREATE TABLE IF NOT EXISTS plans (
                    id INTEGER PRIMARY KEY,
                    scope TEXT NOT NULL,
                    brief_json TEXT NOT NULL, result_json TEXT NOT NULL,
                    reference_ids TEXT NOT NULL, document_ids TEXT NOT NULL,
                    model TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS channel_companies (
                    channel_id TEXT NOT NULL, company_name TEXT NOT NULL,
                    competitor_scope TEXT NOT NULL DEFAULT '',
                    mapping_status TEXT NOT NULL DEFAULT '',
                    mapping_file TEXT NOT NULL, imported_at TEXT NOT NULL,
                    PRIMARY KEY(channel_id, company_name)
                );
                CREATE TABLE IF NOT EXISTS video_imports (
                    video_fk INTEGER PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                    import_file TEXT NOT NULL, imported_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS analysis_jobs (
                    id INTEGER PRIMARY KEY, scope TEXT NOT NULL,
                    model TEXT NOT NULL, prompt_version TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'paused',
                    timeout_seconds INTEGER NOT NULL, interval_seconds INTEGER NOT NULL,
                    created_at TEXT NOT NULL, message TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS analysis_job_items (
                    id INTEGER PRIMARY KEY, job_fk INTEGER NOT NULL REFERENCES analysis_jobs(id) ON DELETE CASCADE,
                    video_fk INTEGER REFERENCES videos(id) ON DELETE SET NULL,
                    status TEXT NOT NULL DEFAULT 'pending', error TEXT NOT NULL DEFAULT '',
                    UNIQUE(job_fk, video_fk)
                );
            ''')
            # Serialize the small additive migration across concurrent Streamlit sessions.
            conn.execute('BEGIN IMMEDIATE')
            columns = {r['name'] for r in conn.execute('PRAGMA table_info(videos)')}
            if 'thumbnail_url' not in columns:
                conn.execute("ALTER TABLE videos ADD COLUMN thumbnail_url TEXT NOT NULL DEFAULT ''")
            if 'channel_id' not in columns:
                conn.execute("ALTER TABLE videos ADD COLUMN channel_id TEXT NOT NULL DEFAULT ''")
            if 'analysis_excluded' not in columns:
                conn.execute('ALTER TABLE videos ADD COLUMN analysis_excluded INTEGER NOT NULL DEFAULT 0 CHECK(analysis_excluded IN (0,1))')
            job_columns = {r['name'] for r in conn.execute('PRAGMA table_info(analysis_jobs)')}
            if 'fallback_models' not in job_columns:
                conn.execute("ALTER TABLE analysis_jobs ADD COLUMN fallback_models TEXT NOT NULL DEFAULT '[]'")
            item_columns = {r['name'] for r in conn.execute('PRAGMA table_info(analysis_job_items)')}
            if 'model_used' not in item_columns:
                conn.execute("ALTER TABLE analysis_job_items ADD COLUMN model_used TEXT NOT NULL DEFAULT ''")
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version < 8:
                # Preserve any responses saved by the intermediate prototype.
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_drafts'").fetchone():
                    conn.execute('''INSERT OR IGNORE INTO analysis_responses
                        (video_fk,model,prompt_version,raw_text,error,created_at)
                        SELECT video_fk,model,prompt_version,raw_text,error,created_at FROM analysis_drafts''')
                conn.execute("UPDATE analysis_job_items SET status='pending' WHERE status='needs_review'")
                conn.execute('PRAGMA user_version=8')

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def save_video(self, video: Video) -> int:
        with self.connect() as conn:
            return self._save_video(conn, video)

    def _save_video(self, conn, video: Video) -> int:
        data = video.model_dump()
        data['keywords'] = encode(data['keywords'])
        columns = ','.join(data)
        updates = ','.join(f'{k}=excluded.{k}' for k in data if k not in ('platform','video_id','source'))
        existing = conn.execute(
            'SELECT keywords, channel_id, thumbnail_url FROM videos WHERE platform=? AND video_id=? AND source=?',
            (video.platform, video.video_id, video.source),
        ).fetchone()
        if existing:
            data['keywords'] = encode(sorted(set(json.loads(existing['keywords']) + video.keywords)))
            for field in ('channel_id', 'thumbnail_url'):
                data[field] = data[field] or existing[field]
        conn.execute(f'INSERT INTO videos ({columns}) VALUES ({",".join("?" for _ in data)}) '
                     f'ON CONFLICT(platform,video_id,source) DO UPDATE SET {updates}', tuple(data.values()))
        return conn.execute('SELECT id FROM videos WHERE platform=? AND video_id=? AND source=?',
                            (video.platform, video.video_id, video.source)).fetchone()['id']

    def videos(self, source: str) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute('''SELECT v.*, a.result_json, a.content_type, a.model, a.prompt_version,
                i.import_file, i.imported_at,
                a.created_at AS analyzed_at FROM videos v LEFT JOIN analyses a ON a.id=(
                    SELECT id FROM analyses WHERE video_fk=v.id ORDER BY created_at DESC, id DESC LIMIT 1
                ) LEFT JOIN video_imports i ON i.video_fk=v.id
                WHERE v.source=? ORDER BY v.id DESC''', (source,)).fetchall()
            mappings = [dict(r) for r in conn.execute('SELECT * FROM channel_companies')]
            responses = {r['video_fk']:dict(r) for r in conn.execute('''SELECT d.* FROM analysis_responses d
                WHERE d.id=(SELECT d2.id FROM analysis_responses d2
                WHERE d2.video_fk=d.video_fk ORDER BY d2.created_at DESC,d2.id DESC LIMIT 1)''')}
        result = []
        for row in rows:
            item = dict(row)
            item['keywords'] = json.loads(item['keywords'])
            raw_analysis = item.pop('result_json')
            item['analysis'] = json.loads(raw_analysis) if raw_analysis else None
            response = responses.get(item['id'])
            if response and (not item['analyzed_at'] or response['created_at'] >= item['analyzed_at']):
                item['analysis'] = response_fields(response['raw_text'], item['duration_seconds'])
                item['raw_response'] = response['raw_text']
                item['field_notes'] = response['error']
                item.update(model=response['model'], prompt_version=response['prompt_version'],
                            analyzed_at=response['created_at'], content_type=item['analysis'].get('content_type'))
            from .csv_import import company_link
            item.update(company_link(item['channel_id'], mappings if source == 'youtube' else []))
            result.append(item)
        return result

    def channel_mappings(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM channel_companies ORDER BY channel_id, company_name')]

    def assign_channel_company(self, video_ids, company_name, *, expected_channels=None, expected_links=None):
        """Change channel mappings only; never rewrite video/analysis records."""
        from .csv_import import CHANNEL
        from .errors import AppError
        name = company_name.strip()
        if not name or len(name) > 200:
            raise AppError('기업명은 공백을 제외하고 1~200자로 입력해 주세요.')
        ids = set(video_ids)
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            videos = [dict(r) for r in conn.execute("SELECT id,channel_id FROM videos WHERE source='youtube'")]
            selected = {r['id']: r['channel_id'] for r in videos if r['id'] in ids}
            if not ids or set(selected) != ids:
                raise AppError('현재 저장된 실제 YouTube 영상을 선택해 주세요. 삭제된 영상이 있으면 목록을 새로고침하세요.')
            if expected_channels is not None and selected != expected_channels:
                raise AppError('선택 영상의 채널 정보가 변경되었습니다. 목록을 새로고침한 뒤 다시 확인해 주세요.')
            channels = set(selected.values())
            if any(not CHANNEL.fullmatch(cid) for cid in channels):
                raise AppError('채널 ID가 없거나 올바르지 않은 영상이 있습니다. 영상 분석 화면에서 영상 정보를 갱신한 뒤 연결하세요.')
            mappings = [dict(r) for r in conn.execute('SELECT * FROM channel_companies')]
            links = {cid: sorted(r['company_name'] for r in mappings if r['channel_id'] == cid) for cid in channels}
            if expected_links is not None and links != expected_links:
                raise AppError('기업 연결이 다른 화면에서 변경되었습니다. 목록을 새로고침한 뒤 다시 확인해 주세요.')
            changed = 0
            for cid in sorted(channels):
                if links[cid] == [name]:
                    continue
                # Keep the chosen company's existing classification when resolving
                # multiple mappings; don't transfer another company's classification.
                target = next((r for r in mappings if r['channel_id'] == cid and r['company_name'] == name), None)
                conn.execute('DELETE FROM channel_companies WHERE channel_id=?', (cid,))
                conn.execute('INSERT INTO channel_companies VALUES(?,?,?,?,?,?)',
                             (cid, name, target['competitor_scope'] if target else '',
                              '사용자 지정', '레퍼런스 관리에서 직접 연결', now()))
                changed += 1
            return {'channels':len(channels), 'changed':changed,
                    'videos':sum(r['channel_id'] in channels for r in videos)}

    def set_analysis_excluded(self, ids, source: str, excluded: bool) -> int:
        """Reversible local selection; metadata refresh/import never overwrites it."""
        changed = 0
        with self.connect() as conn:
            for video_fk in dict.fromkeys(ids):
                changed += conn.execute('''UPDATE videos SET analysis_excluded=?
                    WHERE id=? AND source=? AND analysis_excluded<>?''',
                    (int(excluded), video_fk, source, int(excluded))).rowcount
        return changed

    def import_dataset(self, videos, mappings, filename, mapping_filename):
        """Atomic import. Older snapshots never overwrite newer API metadata."""
        counts = {'added': 0, 'updated': 0, 'kept': 0}
        stamp = now()
        with self.connect() as conn:
            for cid in {r['channel_id'] for r in mappings}:
                conn.execute('DELETE FROM channel_companies WHERE channel_id=?', (cid,))
            for r in mappings:
                conn.execute('INSERT INTO channel_companies VALUES(?,?,?,?,?,?)',
                             (r['channel_id'], r['company_name'], r['competitor_scope'],
                              r['mapping_status'], mapping_filename, stamp))
            for video in videos:
                if video.source != 'youtube':
                    raise ValueError('CSV import requires YouTube source')
                old = conn.execute("SELECT * FROM videos WHERE platform='youtube' AND source='youtube' AND video_id=?",
                                   (video.video_id,)).fetchone()
                if old and old['channel_id'] and old['channel_id'] != video.channel_id:
                    raise ValueError('저장된 영상과 CSV의 channel_id가 다릅니다. 가져오기를 취소했습니다.')
                if old and datetime.fromisoformat(old['collected_at'].replace('Z', '+00:00')) >= datetime.fromisoformat(video.collected_at):
                    fk = old['id']
                    conn.execute("UPDATE videos SET channel_id=? WHERE id=? AND channel_id=''", (video.channel_id, fk))
                    counts['kept'] += 1
                else:
                    fk = self._save_video(conn, video)
                    counts['updated' if old else 'added'] += 1
                conn.execute('INSERT INTO video_imports VALUES(?,?,?) ON CONFLICT(video_fk) DO UPDATE SET import_file=excluded.import_file, imported_at=excluded.imported_at',
                             (fk, filename, stamp))
        return counts

    def cached_analysis(self, video_fk: int, model: str, version: str):
        with self.connect() as conn:
            row = conn.execute('SELECT result_json,created_at FROM analyses WHERE video_fk=? AND model=? AND prompt_version=?',
                               (video_fk, model, version)).fetchone()
            response = conn.execute('''SELECT r.*,v.duration_seconds FROM analysis_responses r
                JOIN videos v ON v.id=r.video_fk WHERE video_fk=? AND model=? AND prompt_version=?''',
                (video_fk, model, version)).fetchone()
        if response and (not row or response['created_at'] >= row['created_at']):
            return read_response(response['raw_text'], response['duration_seconds'])
        return Analysis.model_validate_json(row['result_json']) if row else None

    def save_analysis(self, video_fk: int, model: str, version: str, result: Analysis):
        with self.connect() as conn:
            conn.execute('''INSERT INTO analyses(video_fk,model,prompt_version,content_type,result_json,created_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(video_fk,model,prompt_version) DO UPDATE SET
                content_type=excluded.content_type,result_json=excluded.result_json,created_at=excluded.created_at''',
                         (video_fk, model, version, result.content_type, result.model_dump_json(), now()))

    def save_response(self, video_fk, model, version, raw_text, error=''):
        """Commit the final answer without requiring any structured fields."""
        with self.connect() as conn:
            conn.execute('''INSERT INTO analysis_responses(video_fk,model,prompt_version,raw_text,error,created_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(video_fk,model,prompt_version) DO UPDATE SET
                raw_text=excluded.raw_text,error=excluded.error,created_at=excluded.created_at''',
                (video_fk,model,version,raw_text,error,now()))

    def delete_video(self, video_fk: int):
        self.delete_videos([video_fk])

    def delete_videos(self, ids, source: str | None = None) -> int:
        """Delete the selected videos and dependent records in one transaction."""
        requested = set(ids)
        if not requested:
            return 0
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            rows = conn.execute('SELECT id FROM videos' if source is None else
                                'SELECT id FROM videos WHERE source=?', () if source is None else (source,))
            selected = requested & {r['id'] for r in rows}
            if not selected:
                return 0
            conn.executemany('DELETE FROM videos WHERE id=?', [(fk,) for fk in sorted(selected)])
            # Plans contain reference reasoning; remove dependent snapshots as well.
            for row in conn.execute('SELECT id,reference_ids FROM plans').fetchall():
                if selected.intersection(json.loads(row['reference_ids'])):
                    conn.execute('DELETE FROM plans WHERE id=?', (row['id'],))
        return len(selected)

    def purge_expired(self) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=29)).isoformat()
        with self.connect() as conn:
            ids = [r['id'] for r in conn.execute(
                "SELECT id FROM videos WHERE source='youtube' AND collected_at<?", (cutoff,))]
            conn.execute("DELETE FROM plans WHERE scope='youtube' AND created_at<?", (cutoff,))
        for video_fk in ids:
            self.delete_video(video_fk)
        return len(ids)

    def documents(self, scope: str) -> list[dict]:
        with self.connect() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM company_documents WHERE scope=? ORDER BY id', (scope,))]

    def save_document(self, scope: str, title: str, body: str):
        with self.connect() as conn:
            conn.execute('''INSERT INTO company_documents(scope,title,body,updated_at) VALUES(?,?,?,?)
                ON CONFLICT(scope,title) DO UPDATE SET body=excluded.body,updated_at=excluded.updated_at''',
                         (scope, title, body, now()))

    def delete_document(self, doc_id: int):
        with self.connect() as conn:
            conn.execute('DELETE FROM company_documents WHERE id=?', (doc_id,))

    def save_plan(self, scope, brief, plan, references, documents, model):
        with self.connect() as conn:
            conn.execute('''INSERT INTO plans(scope,brief_json,result_json,reference_ids,document_ids,model,created_at)
                VALUES(?,?,?,?,?,?,?)''', (scope, brief.model_dump_json(), plan.model_dump_json(),
                                         encode([r['id'] for r in references]), encode([d['id'] for d in documents]), model, now()))

    def plans(self, scope):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute('SELECT * FROM plans WHERE scope=? ORDER BY id DESC LIMIT 30', (scope,))]
