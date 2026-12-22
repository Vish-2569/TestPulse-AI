# Run browser tests against an isolated database

**Context.** The browser suite changes triage status and checks exact dashboard values. Development data changes every time a repository syncs.

**Decision.** Playwright starts fresh API and Vite processes. A seed script checks the database name, rebuilds its schema and loads a fixed scenario. A PostgreSQL advisory lock prevents simultaneous runs against the same database. Stored examples exercise AI panels without calling an external model.

**Alternatives considered.** Mocking every API response is faster but misses integration errors. Reusing the developer database risks changing real data and makes assertions depend on sync timing.

**Consequences.** Tests cover routing, database queries, cookies and browser behaviour together. They need PostgreSQL and take longer than component tests. They do not prove live GitHub or Gemini availability.

[Scenario and tests](../e2e-testing.md) · [Playwright configuration](../../frontend/playwright.config.ts)
