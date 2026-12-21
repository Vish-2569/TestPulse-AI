/** What scripts/seed_e2e.py creates; keep in sync with the seed. */
export const SEED = {
  // Test-only admin password of the E2E environment (backend/scripts/e2e_env.py).
  adminPassword: 'e2e-admin-password-for-tests-only',
  flakyTest: 'tests.test_inventory::test_inventory_sync_is_flaky',
  groups: {
    flaky: 'Failed: Timeout (>2.0s) from pytest-timeout.',
    babel: "ModuleNotFoundError: No module named 'babel'",
    xss: 'AssertionError: receipt preview contains unescaped HTML: <img src=x onerror=alert(1)> <script>alert(1)</script>',
    resolved: 'AssertionError: assert 4.5 == 6',
  },
  xss: { img: '<img src=x onerror=alert(1)>', script: '<script>alert(1)</script>' },
  runs: { knownFlakyOnly: 8, newFailure: 10, passing: 9 },
  githubRun: (runNumber: number, attempt = 1) =>
    `https://github.com/acme/shop-e2e/actions/runs/${980_000 + runNumber}${attempt > 1 ? `/attempts/${attempt}` : ''}`,
} as const
