"""Run daily if real API data is retained while the Streamlit app is closed."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shortform.config import settings
from shortform.db import Repository

if __name__ == '__main__':
    print(f'만료된 실제 영상 {Repository(settings().db_path).purge_expired()}개 삭제')
