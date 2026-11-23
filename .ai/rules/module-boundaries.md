# Module boundaries

Domain code stays free of FastAPI, SQLAlchemy, and Pydantic. Application code stays free of FastAPI and SQLAlchemy. Modules import `connect.integrations.ports` and do not import vendor packages.

`backend` tests run `lint-imports` against the contracts in the root `pyproject.toml`.
