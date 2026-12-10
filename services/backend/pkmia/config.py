import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[3]


@dataclass
class Settings:
    database_url: str
    admin_url: str
    storage: Path
    base_url: str
    api_key: str
    chat_model: str
    embedding_model: str
    headers: dict
    dimensions: int = 1024
    output_tokens: int = 4096

    agent_mode: str = "agentic"
    enable_multi_agent: bool = True
    rerank_model: str = ""
    # Evaluation-only overrides; never loaded from user-facing request fields.
    eval_rag_top_k: int = 5
    eval_force_plan: bool = False
    eval_verify: bool = True
    eval_memories: bool = True
    eval_tool_budget: int = 0

    @classmethod
    def load(cls):
        load_dotenv(ROOT / '.env')
        base = os.getenv('PKMIA_MODEL_BASE_URL', '').rstrip('/')
        url = urlsplit(base)
        if base and (url.username or url.password or url.query or url.fragment or
                     (url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1')))):
            raise ValueError('Invalid PKMIA_MODEL_BASE_URL')
        headers = json.loads(os.getenv('PKMIA_MODEL_HEADERS_JSON', '{}'))
        if not isinstance(headers, dict) or any(not isinstance(k, str) or not isinstance(v, str) or
                k.lower() in ('authorization', 'host', 'content-length', 'content-type') or '\n' in k + v or '\r' in k + v
                for k, v in headers.items()):
            raise ValueError('Invalid PKMIA_MODEL_HEADERS_JSON')
        mode = os.getenv('PKMIA_AGENT_MODE', 'agentic')
        multi = os.getenv('PKMIA_ENABLE_MULTI_AGENT', 'true').lower()
        if mode not in ('agentic', 'react', 'rag') or multi not in ('true', 'false'):
            raise ValueError('Invalid agent mode configuration')
        return cls(os.getenv('PKMIA_DATABASE_URL', ''), os.getenv('PKMIA_ADMIN_DATABASE_URL', ''),
                   Path(os.getenv('PKMIA_STORAGE_DIR', str(ROOT / 'artifacts/files'))), base,
                   os.getenv('PKMIA_MODEL_API_KEY', ''), os.getenv('PKMIA_CHAT_MODEL', ''),
                   os.getenv('PKMIA_EMBEDDING_MODEL', ''), headers,
                   int(os.getenv('PKMIA_EMBEDDING_DIMENSIONS', '1024')),
                   agent_mode=mode, enable_multi_agent=multi == 'true',
                   rerank_model=os.getenv('PKMIA_RERANK_MODEL', '').strip())
