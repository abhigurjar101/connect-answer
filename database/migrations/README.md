Alembic revisions. Run commands from `backend/`, where `alembic.ini` lives.

A revision that has been applied stays as it was. Add a new revision for the next change. `scripts/compliance/check-migrations-immutable.sh` checks that files already on `origin/main` were not edited.
