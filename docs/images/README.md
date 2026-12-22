# Dashboard screenshots

Capture the application only, signed out. Use the same desktop viewport and theme throughout. Wait for the data to load. Keep the repository name and relevant evidence visible. Exclude browser chrome, account details and developer tools.

| Save here | Page and state |
| --- | --- |
| `overview.png` | [Overview](https://testpulse-vishruthi.duckdns.org/repos/1?days=14) for `Vish-2569/testpulse-demo`. Select **14 days**. Show the summary, trend and top failure groups. |
| `failure-group-ai.png` | **Local seeded example**, not the public demo. Open the receipt-preview assertion group as described below. Include **Analysis**, **Evidence checked**, **AI and rules agree** and the JUnit lines. |
| `flaky-tests.png` | [Flaky tests](https://testpulse-vishruthi.duckdns.org/repos/1/flaky). Select **Flaky**, clear search and sort by **Flakiness**. Include the inventory sync test and its score. |
| `run-detail.png` | [Demo CI run #26](https://testpulse-vishruthi.duckdns.org/repos/1/runs/3). Show the rerun suggestion, **Known flaky** label and failing test link. If the demo is reseeded, use a run with that same verdict and update the links. |

## Capture the seeded AI example

The public dashboard showed rules-only results when checked. No production setting needs to change. Follow the [local E2E prerequisites](../e2e-testing.md#run-locally). From the frontend directory run:

```sh
npx playwright test e2e/triage.spec.ts --ui
```

Run **a new failure on a branch run gets a red verdict and leads to its analysis**. Select the final assertion in Playwright's timeline. Open the page snapshot in a separate tab. It shows the failure group reached from **Runs → #10 CI → receipt preview** in the seeded repository. Capture only the dashboard. This is a stored test response, not a live model call. The [browser spec](../../frontend/e2e/triage.spec.ts) checks those labels and citations.

## Publish

Save all captures next to this guide. Remove just the HTML comment markers around the image block in the [root README](../../README.md#screenshots-and-dashboard-tour). Keep the seeded example labelled. Preview on GitHub and confirm that each image loads before merging.
