"""Evaluation-only request counters; never record headers, endpoints or credentials."""
from .model import Model


class MeteredModel(Model):
    def __init__(self, settings, metrics, transport=None):
        super().__init__(settings, transport)
        self.metrics = metrics
        metrics.update(chat_requests=0, structured_requests=0, embedding_requests=0,
                       usage_responses=0, missing_usage_responses=0,
                       prompt_tokens=0, completion_tokens=0, total_tokens=0)

    def usage(self, value):
        if value is None:
            self.metrics['missing_usage_responses'] += 1
        else:
            self.metrics['usage_responses'] += 1
            for key in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
                self.metrics[key] += value.get(key, 0)

    async def embed(self, texts):
        self.metrics['embedding_requests'] += 1
        return await super().embed(texts)

    async def structured(self, *args):
        self.metrics['structured_requests'] += 1
        usage = None
        try:
            result, usage = await super().structured(*args)
            return result, usage
        finally:
            self.usage(usage or getattr(self,'last_structured_usage',None))

    async def stream(self, *args, **kwargs):
        self.metrics['chat_requests'] += 1
        usage = None
        try:
            async for chunk in super().stream(*args, **kwargs):
                usage = chunk.get('usage') or usage
                yield chunk
        finally:
            self.usage(usage)
