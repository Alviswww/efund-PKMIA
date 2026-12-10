import json
import math
import httpx
from .db import DomainError


def supports_thinking(model_name):
    return model_name in ('glm-5.1', 'glm-5', 'glm-4.7', 'glm-4.6')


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

    def generation_options(self, thinking_enabled=False):
        # These GLM versions support disabling thinking. Their reasoning tokens
        # otherwise consume the bounded JSON/output budget before content appears.
        # Do not send provider-specific fields to arbitrary compatible models.
        if supports_thinking(self.s.chat_model):
            return {'thinking': {'type': 'enabled' if thinking_enabled else 'disabled'}}
        if thinking_enabled: raise DomainError('THINKING_UNSUPPORTED', 422)
        return {}

    async def stream(self, messages, tools, *, thinking_enabled=False):
        try:
            async with self.client.stream('POST', self.s.base_url + '/chat/completions', json={
                    'model': self.s.chat_model, **self.generation_options(thinking_enabled), 'messages': messages, **({'tools': tools} if tools else {}),
                    'stream': True, 'stream_options': {'include_usage': True},
                    'max_tokens': self.s.output_tokens * (2 if thinking_enabled else 1)}) as response:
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

    async def structured(self, purpose, instruction, data):
        self.last_structured_usage = None
        try:
            response = await self.client.post(self.s.base_url + '/chat/completions', json={
                'model': self.s.chat_model, **self.generation_options(), 'messages': [
                    {'role': 'system', 'content': purpose + '\n' + instruction},
                    {'role': 'user', 'content': json.dumps(data, ensure_ascii=False, default=str)}],
                'response_format': {'type': 'json_object'}, 'max_tokens': 1200 if purpose == 'planner' else 900})
            response.raise_for_status()
            payload = response.json()
            self.last_structured_usage = payload.get('usage')
            if payload['choices'][0]['finish_reason'] != 'stop': raise ValueError()
            return json.loads(payload['choices'][0]['message']['content']), payload.get('usage')
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise DomainError('STRUCTURED_MODEL_FAILED', 502) from None
