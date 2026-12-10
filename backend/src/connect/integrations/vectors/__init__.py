"""Vector search: embeddings and an index.

pgvector is not installed on the development database (checked 3 December 2026), so the
index here is kept in memory per process and rebuilt from the records when asked. A
pgvector adapter goes beside it when the extension is available on the servers.
"""
