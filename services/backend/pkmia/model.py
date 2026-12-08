import json
import math
import httpx
from .db import DomainError


class Model:
    def __init__(self, settings, transport=None):
        self.s = settings
        self.client = httpx.AsyncClient(timeout=30, transport=transport,
            headers={**settings.headers, 'Authorization': f'Bearer {settings.api_key}'})

    async def close(self):
        await self.client.aclose()

    async def embed(self, texts):
        try:
            response = await self.client.post(self.s.base_url + '/embeddings',
                json={'model': self.s.embedding_model, 'input': texts})
            response.raise_for_status()
            data = response.json()
            rows = sorted(data['data'], key=lambda x: x['index'])
            if len(rows) != len(texts) or [r['index'] for r in rows] != list(range(len(texts))):
                raise ValueError()
            vectors = [r['embedding'] for r in rows]
            if any(len(v) != self.s.dimensions or not all(isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x) for x in v)
                   or not any(v) for v in vectors):
                raise ValueError()
            return vectors
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise DomainError('EMBEDDING_FAILED', 502) from None

    async def stream(self, messages, tools):
        try:
            async with self.client.stream('POST', self.s.base_url + '/chat/completions', json={
                    'model': self.s.chat_model, 'messages': messages, 'tools': tools,
                    'stream': True, 'stream_options': {'include_usage': True},
                    'max_tokens': self.s.output_tokens}) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line.startswith('data:'): continue
                    raw = line[5:].strip()
                    if raw == '[DONE]': return
                    if raw: yield json.loads(raw)
        except httpx.HTTPStatusError as e:
            raise DomainError('MODEL_RATE_LIMIT' if e.response.status_code == 429 else 'MODEL_FAILED', 502) from None
        except (httpx.HTTPError, ValueError):
            raise DomainError('MODEL_FAILED', 502) from None
