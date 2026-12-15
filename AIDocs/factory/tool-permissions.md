# Tool permissions

Developer agents may read the repository, run the test and lint commands, and edit application code.

They do not:

- print or commit secrets
- weaken row-level security to make a test pass
- enable `CONNECT_AUTH_DEV_BYPASS` outside `CONNECT_ENV=local`
- call production Entra, payment, telephony, or storage endpoints

Product tools for AI employees are registered in `backend/src/connect/ai/tools` and start with no executable side effects.
