Unit tests cover domain rules. Integration, migration, and isolation tests use PostgreSQL. Frontend unit tests use Vitest. Playwright covers the web app.

Guides:

- `accounts-and-admin-test-script.md`: accounts and the staff portal, by hand.
- `classic-ui-localhost.md`: the Classic UI on localhost, with a local sign-in stand-in (`tools/classic-local`).
- `ai-evaluation-cases/`: golden conversations and other evaluation cases for the product AI.
- Import release: `import-release-design.md` (approved boundary), `import-preproduction-prompt.md`
  (test script), `import-release-status.md` (current GO/NO-GO evidence), and
  `import-preproduction-audit.pdf` (one-page twin). Status docs record missing approvals; they
  are not a signed release.
