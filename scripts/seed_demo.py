import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shortform.config import settings
from shortform.db import Repository
from shortform.services import analyze, seed_demo

if __name__ == '__main__':
    repo = Repository(settings().db_path)
    added = seed_demo(repo)
    for row in repo.videos('demo'):
        analyze(repo, row, 'demo')
    print(f'가상 영상 {added}개 추가. 샘플 4개의 분석 준비 완료.')
