import json
import re
from typing import Protocol


class Retriever(Protocol):
    def retrieve(self, query: str, scope: str, limit: int = 5) -> tuple[list[dict], list[dict]]: ...


class KeywordRetriever:
    """Replace this boundary with a vector retriever later; no embedding service needed."""
    def __init__(self, repo):
        self.repo = repo

    def retrieve(self, query: str, scope: str, limit: int = 5):
        tokens = set(re.findall(r'[\w가-힣]+', query.casefold()))
        ranked = []
        for row in self.repo.videos(scope):
            if not row['analysis']:
                continue
            text = json.dumps([row['title'], row['keywords'], row['analysis']], ensure_ascii=False).casefold()
            score = sum(token in text for token in tokens)
            if score:
                ranked.append((score, row))
        ranked.sort(key=lambda pair: (-pair[0], -pair[1]['id']))
        # Include registered brand rules even when lexical overlap is absent.
        documents = self.repo.documents(scope)
        return [r for _, r in ranked[:limit]], documents
