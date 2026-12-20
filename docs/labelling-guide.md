# Labelling guide: failure categories

This guide is for labelling `backend/tests/fixtures/eval/failures_v1.json`, the evaluation set
for failure categorisation. Each item gets one primary category, plus a second acceptable category
when the evidence genuinely supports two.

## Categories

The definitions use the same wording as the triage prompt (`PROMPT_VERSION` v2).

| Category | Definition |
|---|---|
| `test_assertion` | A test expected a different result from the observed behaviour. |
| `dependency` | A required package or library is missing or incompatible. |
| `build_or_compile` | Building, compiling or linking the code failed. |
| `timeout` | An operation or test exceeded its time limit. |
| `infrastructure` | The runner, network or an external service failed. |
| `configuration` | A setting, environment variable or permission is missing or incorrect. |
| `suspected_flaky` | Use only if the failure looks intermittent or the context says the test is flaky. |
| `unknown` | The evidence does not establish a cause. |

## How to label

1. **Use only the evidence in the item.** That means the excerpt, `error_message`, `test_name` and
   `flaky_state`. Pick the category a senior engineer would conclude from this excerpt and context
   alone. Don't use knowledge of the repository, other runs or what was fixed later.
2. **Label first, independently.** Never look at what the rules categoriser or the AI prompt returns
   for an item, and never change a label to match a classifier. Labels are the reference those
   classifiers are measured against.
3. **Label the cause, not the first error.** Read the whole excerpt. Some lines are not causes:
   - warnings;
   - errors that were retried and then succeeded;
   - wrapper messages such as `ImportError while importing test module`, `Process completed with exit
     code 1` or `make: *** Error 2`.

   Wrapper messages only report that something below them failed.
4. **The visible root cause beats the wrapper exception.** If the excerpt shows *why* an exception
   happened, label that. For example, a collection `ImportError` raised by
   `KeyError: 'PAYMENTS_API_KEY'` from `os.environ` is `configuration`, not `dependency`.
5. **Words are not causes.** A message containing "timeout", "error" or "flaky" does not decide the
   label; what happened does. An assertion that checks a timeout setting is `test_assertion`.
6. **Time limits.** If a limit was exceeded (pytest-timeout, Jest's test timeout, the job's maximum
   execution time, a client read timeout), label `timeout`. Keep `timeout` when the excerpt suggests
   a code bug behind the slowness, such as an infinite loop, because no other category describes it
   better.
7. **External versus own code.** Failures of the runner, DNS, the network, package registries or
   third-party services (5xx, connection reset by a remote host) are `infrastructure`. If the
   application under test returns a wrong status to its own test, that is `test_assertion`.
8. **Flaky history.** `flaky_state: "flaky"` is recorded statistical evidence that the test is
   intermittent, so `suspected_flaky` is the primary label. Add a second acceptable category only
   when the excerpt by itself also establishes a specific non-test cause, such as a timeout or a
   network failure.

   Without `flaky_state`, use `suspected_flaky` only when the excerpt itself shows intermittency:
   randomness, a race, reruns with different outcomes, or an explicitly flaky test.
9. **`unknown` is a real answer.** Use it when the excerpt does not establish a cause, for example
   when only an exit code or a bare crash is shown. Don't guess from job or test names.

## Ambiguous items

If two categories are genuinely defensible from the evidence:

- set `"ambiguous": true`;
- list both in `"acceptable"`, primary first. `expected_category` must equal `acceptable[0]`;
- explain the trade-off in `note`.

Otherwise set `"ambiguous": false` and make `acceptable` exactly `[expected_category]`. Don't mark an
item ambiguous just because a keyword points elsewhere (see rule 5).

## Item format

| Field | Meaning |
|---|---|
| `id` | Unique, stable, kebab-case. Real items start with `real-`, curated items with `cur-`. |
| `origin` | `real` if taken from a real CI run (database group, log fixture or real-run clustering item); otherwise `curated`. |
| `excerpt_source` | `junit` for a JUnit failure text, `log` for a CI job log excerpt. |
| `test_name` | `classname::name`, or `null` for job-level log failures. |
| `error_message` | The headline error line, as the group would show it. |
| `excerpt` | A list of strings. Lines are numbered from 1 by position. |
| `flaky_state` | `null`, or `"flaky"` when recorded history says the test is flaky. |
| `expected_category` | The primary label. |
| `acceptable` | The categories counted as correct, primary first. |
| `ambiguous` | `true` only when `acceptable` holds two categories. |
| `note` | One line: why this label. |

## Data hygiene

- Curated items are realistic GitHub Actions, pytest, npm, tsc or docker output of 5–30 lines.
  Real items keep their stored excerpt unchanged.
- No real secrets or personal data. Use `example.test` hosts and generic names. Any token-like string
  must be obviously fake (for example `FAKE-TOKEN-FOR-TESTS`).
- Run `python -m scripts.eval_dataset_report` after editing. It validates the file and prints the
  review table.
