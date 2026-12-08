"""Read-only local MCP adapter. stdout belongs exclusively to stdio JSON-RPC."""
import asyncio
import json
import logging
import os
import sys
from uuid import UUID
from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from .auth import authenticate
from .config import Settings
from .db import Database, DomainError
from .model import Model
from .service import Service
from .tools import SCHEMAS, DESCRIPTIONS, Scope, execute


ERROR_CODES = {'UNAUTHORIZED', 'INVALID_SCOPE', 'INVALID_ARGUMENTS', 'NOT_FOUND',
               'NOT_READY', 'OUTPUT_LIMIT', 'EMBEDDING_FAILED', 'UNKNOWN_TOOL', 'TOOL_FAILED'}


def create_server(service):
    server = Server('pkmia')

    def scope():
        token = os.environ.get('PKMIA_MCP_TOKEN', '')
        if not token: raise DomainError('UNAUTHORIZED')
        user = authenticate(service.db, token)
        with service.db.tx() as c:
            rows = c.execute('SELECT id,name FROM knowledge_bases WHERE owner_id=%s ORDER BY id', (user,)).fetchall()
        allowed = {str(r['id']) for r in rows}
        raw = os.environ.get('PKMIA_MCP_KB_IDS')
        if raw is not None:
            try:
                ids = {str(UUID(part.strip())) for part in raw.split(',')}
            except ValueError:
                raise DomainError('INVALID_SCOPE') from None
            if not ids <= allowed: raise DomainError('INVALID_SCOPE')
            rows = [r for r in rows if str(r['id']) in ids]
        return Scope(str(user), '', tuple(str(r['id']) for r in rows)), rows

    @server.list_tools()
    async def list_tools():
        schemas = {'list_knowledge_bases': {'type': 'object', 'properties': {}, 'additionalProperties': False},
                   **{name: schema.model_json_schema() for name, schema in SCHEMAS.items()}}
        return [types.Tool(name=name, description=DESCRIPTIONS.get(name, '发现当前身份可访问的知识库；每次实时鉴权。'),
                           inputSchema=schema, annotations=types.ToolAnnotations(readOnlyHint=True,
                           destructiveHint=False, idempotentHint=True, openWorldHint=False))
                for name, schema in schemas.items()]

    # Use the shared strict Pydantic validation, avoiding SDK messages echoing inputs.
    @server.call_tool(validate_input=False)
    async def call_tool(name, arguments):
        current = None
        try:
            current, rows = scope()
            if name == 'list_knowledge_bases':
                result = {'error': {'code': 'INVALID_ARGUMENTS'}} if arguments else {'knowledgeBases': rows}
            else:
                result = await execute(service, current, name, arguments)
            if 'error' in result:
                code = result['error'].get('code')
                result = {'error': {'code': code if code in ERROR_CODES else 'TOOL_FAILED'}}
        except DomainError as e:
            result = {'error': {'code': e.code if e.code in ERROR_CODES else 'TOOL_FAILED'}}
        except Exception:
            result = {'error': {'code': 'TOOL_FAILED'}}
        try:
            # Only fixed tool names and outcome codes; no query, body, credentials or input IDs.
            tool = name if name in SCHEMAS or name == 'list_knowledge_bases' else 'unknown'
            outcome = result.get('error', {}).get('code', 'ok')
            with service.db.tx() as c:
                service.audit(c, current.user if current else None, f'mcp:{tool}:{outcome}', None)
        except Exception:
            result = {'error': {'code': 'TOOL_FAILED'}}
        payload = json.loads(json.dumps(result, default=str, ensure_ascii=False))
        return types.CallToolResult(content=[types.TextContent(type='text', text=json.dumps(payload, ensure_ascii=False))],
                                    structuredContent=payload, isError='error' in payload)

    return server


async def main():
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    # Third-party HTTP/DB debug logging must never disclose connection URLs or headers.
    for name in ('httpx', 'httpcore', 'psycopg', 'psycopg.pool'):
        logging.getLogger(name).disabled = True
    db = None
    model = None
    try:
        settings = Settings.load()
        db = Database(settings.database_url); db.open()
        model = Model(settings)
        server = create_server(Service(db, settings, model))
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())
    except Exception:
        print('PKMIA MCP startup/transport failed', file=sys.stderr)
        raise SystemExit(1) from None
    finally:
        if model: await model.close()
        if db: db.close()


if __name__ == '__main__': asyncio.run(main())
