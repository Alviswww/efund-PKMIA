from io import BytesIO
from pypdf import PdfReader
from docx import Document
from .db import DomainError

PARSER_VERSION = 'library-v1'
MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_BLOCK_CHARS = 2400


def parse(data: bytes, suffix: str):
    if len(data) > MAX_BYTES: raise DomainError('FILE_TOO_LARGE', 413)
    blocks = []

    def add(text, kind, locator):
        text = text.strip()
        for start in range(0, len(text), MAX_BLOCK_CHARS):
            blocks.append({'text': text[start:start + MAX_BLOCK_CHARS], 'block_type': kind,
                           'locator': {**locator, 'charStart': start, 'charEnd': min(start + MAX_BLOCK_CHARS, len(text))}})
            if sum(len(b['text']) for b in blocks) > MAX_TEXT: raise DomainError('TEXT_LIMIT')
    try:
        if suffix == '.pdf':
            if not data.startswith(b'%PDF-'): raise ValueError()
            pdf = PdfReader(BytesIO(data))
            if pdf.is_encrypted or len(pdf.pages) > 500: raise DomainError('PDF_LIMIT_OR_ENCRYPTED')
            empty_pages = []
            for i, page in enumerate(pdf.pages, 1):
                text = page.extract_text(extraction_mode='layout') or ''
                if not text.strip(): empty_pages.append(i)
                add(text, 'page', {'page': i})
            if empty_pages: raise DomainError('OCR_REQUIRED')
        elif suffix == '.docx':
            import zipfile
            with zipfile.ZipFile(BytesIO(data)) as archive:
                if sum(x.file_size for x in archive.infolist()) > 50 * 1024 * 1024: raise DomainError('DOCX_LIMIT')
            doc = Document(BytesIO(data))
            for i, item in enumerate(doc.iter_inner_content(), 1):
                if hasattr(item, 'rows'):
                    add('\n'.join('\t'.join(cell.text for cell in row.cells) for row in item.rows),
                        'table', {'element': i, 'table': True})
                else: add(item.text, 'paragraph', {'element': i})
        elif suffix == '.txt':
            text = data.decode('utf-8-sig')
            for i, line in enumerate(text.splitlines(), 1): add(line, 'line', {'lineStart': i, 'lineEnd': i})
        else: raise DomainError('UNSUPPORTED_FORMAT', 415)
    except DomainError: raise
    except Exception: raise DomainError('PARSE_FAILED') from None
    if not blocks: raise DomainError('EMPTY_TEXT')
    return blocks


def chunks(blocks, name, metadata):
    # One bounded source block per chunk keeps exact provenance; prefix is not original text.
    prefix = '\n'.join([f'文档：{name}'] + [f'{k}：{metadata[k]}' for k in
                       ('fund_code', 'share_class', 'report_period') if metadata.get(k)])
    return [{'ordinal': i, 'start_block': i, 'end_block': i, 'text': b['text'],
             'retrieval_text': prefix + '\n位置：' + str(b['locator']) + '\n' + b['text']}
            for i, b in enumerate(blocks)]
