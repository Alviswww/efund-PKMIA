from contextlib import contextmanager
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class Database:
    def __init__(self, url):
        self.pool = ConnectionPool(url, min_size=1, max_size=8,
                                   kwargs={'row_factory': dict_row, 'autocommit': True}, open=False)

    def open(self):
        self.pool.open(wait=True, timeout=15)

    def close(self):
        self.pool.close()

    @contextmanager
    def tx(self):
        with self.pool.connection() as conn, conn.transaction():
            conn.execute("SET LOCAL statement_timeout = '10s'")
            yield conn


class DomainError(Exception):
    def __init__(self, code, status=400):
        self.code, self.status = code, status
        super().__init__(code)
