"""Hierarchical memory management: working-context compaction + version-invalidated long-term memory.

Design guarantees:
- Strict user isolation (every query filters by owner_id).
- Strict KB scope enforcement on read (verified_fact memories are only injected when their source
  document is in the current run's authorized knowledge_base_ids, still ready, and at the exact
  same current_version_id).
- Automatic invalidation on document deletion or version update (status='stale', never silently
  re-injected as truth).
"""
import hashlib
import json
import re
from uuid import UUID, uuid4
from .db import DomainError

MAX_ACTIVE_MEMORIES = 30
MAX_CONTENT_CHARS = 400
PREF_TRIGGER_RE = re.compile(r'(?:以后都|默认|请记住|记住我|偏好|每次都)([^\n。；！!？?]{4,120})')


def extract_preference(question: str) -> str | None:
    """Deterministically extract explicit user preference directives from a query."""
    m = PREF_TRIGGER_RE.search(question.strip())
    if not m:
        return None
    text = m.group(0).strip(' ，,。；;：:')
    return text[:MAX_CONTENT_CHARS] if len(text) >= 6 else None


def compact_working_context(context: list[dict], soft_limit: int = 46000) -> bool:
    """Compact older tool-result payloads when working context nears CONTEXT_LIMIT.

    Preserves system prompt, user/assistant turns, latest 2 tool messages, and all citationId/locator
    anchors while trimming verbose raw text from older tool responses.
    """
    if sum(len(json.dumps(m, ensure_ascii=False)) for m in context) <= soft_limit:
        return False
    tool_indices = [i for i, m in enumerate(context) if m.get('role') == 'tool']
    if len(tool_indices) <= 2:
        return False
    changed = False
    for idx in tool_indices[:-2]:
        raw = context[idx].get('content', '')
        if len(raw) <= 600:
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            context[idx]['content'] = raw[:500] + '…[工作记忆已压缩]'
            changed = True
            continue
        if isinstance(payload, dict) and 'chunks' in payload and isinstance(payload['chunks'], list):
            for ch in payload['chunks']:
                if isinstance(ch, dict) and isinstance(ch.get('text'), str) and len(ch['text']) > 180:
                    ch['text'] = ch['text'][:180] + '…[已压缩，citationId保留]'
            payload['compacted'] = True
            context[idx]['content'] = json.dumps(payload, ensure_ascii=False)
            changed = True
        elif isinstance(payload, dict) and 'blocks' in payload and isinstance(payload['blocks'], list):
            for b in payload['blocks']:
                if isinstance(b, dict) and isinstance(b.get('text'), str) and len(b['text']) > 180:
                    b['text'] = b['text'][:180] + '…[已压缩，citationId保留]'
            payload['compacted'] = True
            context[idx]['content'] = json.dumps(payload, ensure_ascii=False)
            changed = True
        if sum(len(json.dumps(m, ensure_ascii=False)) for m in context) <= soft_limit:
            break
    return changed


def list_memories(db, user_id: UUID) -> list[dict]:
    with db.tx() as c:
        return c.execute("""
            SELECT m.id, m.kind, m.content, m.status, m.stale_reason,
                   m.source_document_id, m.source_version_id, m.created_at, m.updated_at,
                   d.name AS source_document_name
            FROM user_memories m
            LEFT JOIN documents d ON d.id = m.source_document_id
            WHERE m.owner_id = %s
            ORDER BY (m.status = 'active') DESC, m.updated_at DESC, m.id
            LIMIT 60
        """, (user_id,)).fetchall()


def create_preference(db, user_id: UUID, content: str, session_id: UUID | None = None) -> dict:
    clean = ' '.join(content.strip().split())[:MAX_CONTENT_CHARS]
    if not clean:
        raise DomainError('EMPTY_MEMORY', 422)
    key = 'pref:' + hashlib.sha256(clean.encode('utf-8')).hexdigest()[:24]
    ident = uuid4()
    with db.tx() as c:
        row = c.execute("""
            INSERT INTO user_memories (id, owner_id, kind, memory_key, content, source_session_id, status, stale_reason)
            VALUES (%s, %s, 'preference', %s, %s, %s, 'active', NULL)
            ON CONFLICT (owner_id, memory_key) DO UPDATE
            SET content = EXCLUDED.content, status = 'active', stale_reason = NULL, updated_at = now()
            RETURNING id, kind, content, status, stale_reason, source_document_id, source_version_id, created_at, updated_at
        """, (ident, user_id, key, clean, session_id)).fetchone()
        _prune_excess(c, user_id)
    return {**row, 'source_document_name': None}


def upsert_verified_fact(
    db,
    user_id: UUID,
    question: str,
    answer: str,
    evidence: dict,
    session_id: UUID | None = None,
) -> dict | None:
    """Persist a concise version-pinned verified fact from a completed, cited answer."""
    cited_ids = re.findall(r'\[cite:([^\]]+)\]', answer)
    primary = next((evidence[cid] for cid in cited_ids if cid in evidence and evidence[cid].get('documentId') and evidence[cid].get('versionId')), None)
    if not primary:
        return None
    # Strip cite tokens and collapse whitespace for compact long-term recall
    plain = re.sub(r'\[cite:[^\]]+\]', '', answer)
    plain = ' '.join(plain.split())
    if len(plain) < 3:
        return None
    q_short = ' '.join(question.strip().split())[:80]
    summary = f"关于《{primary.get('name', '资料')}》({q_short})：{plain[:220]}"[:MAX_CONTENT_CHARS]
    key = 'fact:' + str(primary['documentId']) + ':' + hashlib.sha256(q_short.encode('utf-8')).hexdigest()[:16]
    ident = uuid4()
    with db.tx() as c:
        # Verify document is still ready and owned by user before saving
        ok = c.execute("""
            SELECT 1 FROM documents d JOIN knowledge_bases k ON k.id = d.knowledge_base_id
            WHERE d.id = %s AND k.owner_id = %s AND d.deleted_at IS NULL AND d.status = 'ready'
              AND d.current_version_id = %s
        """, (primary['documentId'], user_id, primary['versionId'])).fetchone()
        if not ok:
            return None
        row = c.execute("""
            INSERT INTO user_memories
                (id, owner_id, kind, memory_key, content, source_document_id, source_version_id, source_session_id, status, stale_reason)
            VALUES (%s, %s, 'verified_fact', %s, %s, %s, %s, %s, 'active', NULL)
            ON CONFLICT (owner_id, memory_key) DO UPDATE
            SET content = EXCLUDED.content,
                source_version_id = EXCLUDED.source_version_id,
                source_session_id = EXCLUDED.source_session_id,
                status = 'active',
                stale_reason = NULL,
                updated_at = now()
            RETURNING id, kind, content, status, stale_reason, source_document_id, source_version_id, created_at, updated_at
        """, (ident, user_id, key, summary, primary['documentId'], primary['versionId'], session_id)).fetchone()
        _prune_excess(c, user_id)
        return row


def delete_memory(db, user_id: UUID, ident: UUID) -> dict:
    with db.tx() as c:
        row = c.execute(
            'DELETE FROM user_memories WHERE id = %s AND owner_id = %s RETURNING id',
            (ident, user_id),
        ).fetchone()
        if not row:
            raise DomainError('NOT_FOUND', 404)
    return {'id': str(ident), 'status': 'deleted'}


def invalidate_for_document(c, document_id, reason: str, keep_version_id=None) -> int:
    """Mark linked verified_fact memories stale when a document is deleted or updated."""
    if keep_version_id is None:
        cur = c.execute("""
            UPDATE user_memories
            SET status = 'stale', stale_reason = %s, updated_at = now()
            WHERE source_document_id = %s AND status = 'active'
        """, (reason, document_id))
    else:
        cur = c.execute("""
            UPDATE user_memories
            SET status = 'stale', stale_reason = %s, updated_at = now()
            WHERE source_document_id = %s AND status = 'active'
              AND source_version_id IS DISTINCT FROM %s
        """, (reason, document_id, keep_version_id))
    return cur.rowcount or 0


def load_scoped_active_memories(db, user_id: UUID, knowledge_base_ids: tuple | list, limit: int = 8) -> list[dict]:
    """Load active user preferences + KB-authorized, version-fresh verified facts for prompt injection."""
    with db.tx() as c:
        prefs = c.execute("""
            SELECT id, kind, content, NULL::text AS source_document_name
            FROM user_memories
            WHERE owner_id = %s AND kind = 'preference' AND status = 'active'
            ORDER BY updated_at DESC, id
            LIMIT %s
        """, (user_id, max(1, limit // 2))).fetchall()
        facts = c.execute("""
            SELECT m.id, m.kind, m.content, d.name AS source_document_name
            FROM user_memories m
            JOIN documents d ON d.id = m.source_document_id
            JOIN knowledge_bases k ON k.id = d.knowledge_base_id
            WHERE m.owner_id = %s AND m.kind = 'verified_fact' AND m.status = 'active'
              AND k.owner_id = %s AND k.id = ANY(%s::uuid[])
              AND d.deleted_at IS NULL AND d.status = 'ready'
              AND d.current_version_id = m.source_version_id
            ORDER BY m.updated_at DESC, m.id
            LIMIT %s
        """, (user_id, user_id, list(knowledge_base_ids), max(1, limit - len(prefs)))).fetchall()
    return list(prefs) + list(facts)


def _prune_excess(c, user_id: UUID) -> None:
    c.execute("""
        DELETE FROM user_memories
        WHERE id IN (
            SELECT id FROM user_memories
            WHERE owner_id = %s AND status = 'active'
            ORDER BY updated_at DESC, id
            OFFSET %s
        )
    """, (user_id, MAX_ACTIVE_MEMORIES))
