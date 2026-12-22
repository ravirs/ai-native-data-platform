# AI-Native Enterprise Data Platform

People and AI agents get numbers from the same governed metrics. Every answer uses an approved definition, respects the
asker's access rights and leaves an audit record. The AI never writes SQL: it picks from defined metrics, and a question
outside them is declined.

[Demo page](https://ravirs.github.io/ai-native-data-platform/) with recorded answers.

This is a reference build on synthetic retail data. All names and email addresses in it are invented.

## Set up

Needs Python 3.11 to 3.13.

```
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
gdp build      # creates sample data, builds and checks every table, then publishes
gdp tokens     # prints an access token for each sample user, once
gdp ask "Net revenue by store region in 2026" --user ana
gdp web        # question page, catalog and audit log at http://127.0.0.1:8501
```

| User | Role | Sees |
| --- | --- | --- |
| ana | analyst | All regions; no costs, profit or personal data |
| farid | finance | All regions, with costs and profit; no personal data |
| rosa, sven | regional manager | North or South only, with profit and customer names |
| dara | data steward | Everything, plus the audit log and description approval |

## Reading questions with an AI model

With no key, a keyword matcher reads the questions. It handles plain wording and declines most of what it cannot explain,
but it can still misread a question, so check the metric and dates shown with each answer.

To use Claude, run `ant auth login` or set `ANTHROPIC_API_KEY`, then set `GDP_PLANNER=claude`
([ant CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)). `GDP_MODEL` picks the model.
The model receives the question and the names of the metrics, breakdowns and filter values that person may use. It never
receives query results. The request also turns on the API's fallback model, which retries a question the first model's
safety check declines.

## Connecting an agent

`gdp mcp` serves MCP at `http://127.0.0.1:8765/mcp`. Send a token as `Authorization: Bearer <token>`. For a client that
starts servers itself, use `gdp mcp --stdio` with the token in `GDP_TOKEN`. The tools are `list_metrics`,
`describe_metric` and `query_metrics`; none accepts SQL. Agents do receive the rows they query.

## Tests

```
pytest            # builds its own small data set in a temporary folder
gdp test-set      # scores the 60 fixed questions in tests/questions.yml
```

Expected answers are written by hand as SQL against the raw files, so a mistake in the models cannot hide itself.

The keyword matcher scores 40 of 40 answerable questions, 10 of 10 out-of-scope ones and no exposed data. It was tuned on
this set after scoring 33 of 40 on the first try, so expect less on new wording. The AI model has not been scored yet.

`python scripts/record_demo.py` records the answers shown on the demo page in `docs/`.

## Where things are

| Path | What it holds |
| --- | --- |
| `warehouse/` | dbt models, tests and the 12 metric definitions |
| `policies/access.yml` | Every access rule and the sample users |
| `platform_app/service.py` | The query service that every request goes through |
| `platform_app/policy.py` | Applies the access rules to the compiled SQL |
| `data/` | Raw files, published releases, audit log and tokens; not in Git |

To add a metric, define it in `warehouse/models/marts/_marts.yml` with an owner and unit, add hand-written SQL for it to
`tests/test_access.py`, and run `gdp build`.

## Limits

- Access tokens stand in for single sign-on and do not expire. The servers listen on this machine only; keep it that way.
- Small groups are not suppressed. Someone who may see a breakdown can see a group of one.
- The audit log rejects edits and deletes made through SQLite, but someone with access to the file could replace it.
- Changes to `policies/access.yml` take effect after `gdp build` and a restart.
