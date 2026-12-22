"""Persistent sequential analysis queue, one worker per local database."""
import threading
import json

from .db import now
from .demo import DEMO_MODEL
from .errors import AppError
from .gemini import GeminiClient, model_order
from .models import PROMPT_VERSION
from .services import analyze

_lock = threading.RLock()
_workers = {}


def jobs(repo, scope):
    with repo.connect() as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM analysis_jobs WHERE scope=? ORDER BY id DESC', (scope,))]


def items(repo, job_id):
    with repo.connect() as conn:
        return [dict(r) for r in conn.execute('''SELECT i.*, v.title, v.video_id, v.channel FROM analysis_job_items i
            LEFT JOIN videos v ON v.id=i.video_fk WHERE job_fk=? ORDER BY i.id''', (job_id,))]


def create_job(repo, scope, ids, model, timeout=120, interval=10, fallback_models=()):
    ids = list(dict.fromkeys(ids))
    allowed = {r['id'] for r in repo.videos(scope)}
    if not ids or not set(ids) <= allowed:
        raise AppError('현재 모드에 저장된 영상을 선택해 주세요.')
    if not 30 <= timeout <= 300 or not 1 <= interval <= 60:
        raise AppError('대기 제한은 30~300초, 요청 간격은 1~60초로 설정해 주세요.')
    with repo.connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        eligible = {r['id'] for r in conn.execute(
            'SELECT id FROM videos WHERE source=? AND analysis_excluded=0', (scope,))}
        if not set(ids) <= eligible:
            raise AppError('분석 대상에서 제외되었거나 삭제된 영상이 있습니다. 목록을 새로고침하거나 레퍼런스 관리에서 복원해 주세요.')
        fallbacks = () if scope == 'demo' else model_order(model, fallback_models)[1:]
        cur = conn.execute('''INSERT INTO analysis_jobs(scope,model,prompt_version,timeout_seconds,interval_seconds,created_at,fallback_models)
            VALUES(?,?,?,?,?,?,?)''', (scope, DEMO_MODEL if scope == 'demo' else model, PROMPT_VERSION, timeout, interval, now(), json.dumps(fallbacks)))
        job_id = cur.lastrowid
        conn.executemany('INSERT INTO analysis_job_items(job_fk,video_fk) VALUES(?,?)', [(job_id, i) for i in ids])
    return job_id


def _key(repo):
    return str(repo.path.resolve())


def active(repo):
    with _lock:
        worker = _workers.get(_key(repo))
        return worker if worker and worker[1].is_alive() else None


def recover(repo):
    """A restarted app never silently restarts paid work."""
    with _lock:
        if active(repo):
            return
        with repo.connect() as conn:
            conn.execute("UPDATE analysis_job_items SET status='pending' WHERE status='running'")
            conn.execute("UPDATE analysis_jobs SET status='paused', message='실행이 중단되었습니다. 이어하기로 남은 영상을 처리하세요.' WHERE status='running'")


def pause(repo):
    with _lock:
        worker = active(repo)
        if worker:
            worker[2].set()


def delete_references(repo, scope, ids):
    """Prevent a queue from starting while its references are being deleted."""
    with _lock:
        if active(repo):
            raise AppError('여러 영상 분석이 실행 중입니다. 일시정지가 완료된 뒤 삭제해 주세요.')
        return repo.delete_videos(ids, scope)


def run_job(repo, job, client, stop):
    job_id = job['id']
    try:
        for item in items(repo, job_id):
            if stop.is_set():
                break
            if item['status'] != 'pending':
                continue
            row = next((r for r in repo.videos(job['scope']) if r['id'] == item['video_fk']), None)
            if row is None or not 0 < row['duration_seconds'] <= 600:
                with repo.connect() as conn:
                    conn.execute("UPDATE analysis_job_items SET status='skipped', error='삭제·만료되었거나 지원 길이(1~600초) 밖입니다.' WHERE id=?", (item['id'],))
                continue
            if stop.is_set():
                break
            with repo.connect() as conn:
                # Serialize the final eligibility check with exclude/restore.
                # Once claimed as running, the current video is allowed to finish.
                conn.execute('BEGIN IMMEDIATE')
                current = conn.execute('SELECT analysis_excluded FROM videos WHERE id=?', (item['video_fk'],)).fetchone()
                if current is None or current['analysis_excluded']:
                    reason = '레퍼런스 관리에서 분석 대상 제외로 설정한 영상입니다.' if current else '삭제·만료된 영상입니다.'
                    conn.execute("UPDATE analysis_job_items SET status='skipped', error=? WHERE id=?", (reason, item['id']))
                    continue
                conn.execute("UPDATE analysis_job_items SET status='running', error='' WHERE id=?", (item['id'],))
            try:
                _, cached = analyze(repo, row, 'demo' if job['scope'] == 'demo' else 'live', client)
                with repo.connect() as conn:
                    conn.execute('UPDATE analysis_job_items SET status=?, model_used=? WHERE id=?',
                                 ('cached' if cached else 'succeeded', DEMO_MODEL if job['scope'] == 'demo' else (client.last_model or client.model), item['id']))
            except AppError as exc:
                with repo.connect() as conn:
                    conn.execute("UPDATE analysis_job_items SET status='failed', error=? WHERE id=?", (str(exc), item['id']))
                    conn.execute("UPDATE analysis_jobs SET message='오류로 일시정지했습니다. 원인 확인 후 실패 항목 재시도 또는 나머지 이어하기를 선택하세요.' WHERE id=?", (job_id,))
                break
            if not cached and job['scope'] != 'demo':
                with repo.connect() as conn:
                    pending = conn.execute("SELECT count(*) FROM analysis_job_items WHERE job_fk=? AND status='pending'", (job_id,)).fetchone()[0]
                if pending:
                    stop.wait(job['interval_seconds'])
        with repo.connect() as conn:
            remaining = conn.execute("SELECT count(*) FROM analysis_job_items WHERE job_fk=? AND status IN ('pending','running','failed')", (job_id,)).fetchone()[0]
            conn.execute('UPDATE analysis_jobs SET status=? WHERE id=?', ('paused' if remaining else 'completed', job_id))
    except Exception:
        # Never expose raw transport, credentials, or DB errors from background work.
        with repo.connect() as conn:
            conn.execute("UPDATE analysis_job_items SET status='pending' WHERE job_fk=? AND status='running'", (job_id,))
            conn.execute("UPDATE analysis_jobs SET status='paused', message='작업이 중단되었습니다. 저장소를 확인한 뒤 이어하기를 실행하세요.' WHERE id=?", (job_id,))


def start(repo, job_id, api_key, retry_failed=False):
    with _lock:
        if active(repo):
            raise AppError('이 저장소에서 실행 중인 작업이 있습니다. 완료하거나 일시정지한 뒤 실행하세요.')
        recover(repo)
        with repo.connect() as conn:
            row = conn.execute('SELECT * FROM analysis_jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise AppError('작업을 찾을 수 없습니다.')
            job = dict(row)
            if job['prompt_version'] != PROMPT_VERSION:
                raise AppError('분석 기준 버전이 변경되었습니다. 새 작업을 만들어 주세요.')
            if job['scope'] == 'youtube' and not api_key:
                raise AppError('.env에 GEMINI_API_KEY를 등록해 주세요.')
            if retry_failed:
                conn.execute("UPDATE analysis_job_items SET status='pending', error='' WHERE job_fk=? AND status='failed'", (job_id,))
            conn.execute("UPDATE analysis_jobs SET status='running', message='' WHERE id=?", (job_id,))
        stop = threading.Event()
        client = GeminiClient(api_key, job['model'], timeout_seconds=job['timeout_seconds'],
                              fallback_models=json.loads(job['fallback_models']))
        thread = threading.Thread(target=run_job, args=(repo, job, client, stop), daemon=True)
        _workers[_key(repo)] = (job_id, thread, stop)
        thread.start()
