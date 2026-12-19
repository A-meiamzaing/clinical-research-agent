# Clinical Research Agent

A Python and R workflow for observational research. It connects a study question to the analysis script, the tables it produces and the numbers an author reports.

**Can a reviewer find the exact source of a number in a draft?** I built this workflow to make that question easier to answer. The offline demo catches a transposed estimate in a synthetic results ledger, then shows what still requires scientific review.

[Run the demo](#run-the-demo) · [Architecture](#how-it-works) · [Repository guide](docs/README.md) · [Chinese project notes](README.zh-CN.md)

![Study brief, Python orchestration, R analysis, aggregate tables and two review stages](docs/architecture.svg)

## Run the demo

Use Python 3.10 or newer. The demo needs only the standard library. It uses temporary files and makes no network calls.

```bash
git clone https://github.com/lrh2007519519-byte/clinical-research-agent.git
cd clinical-research-agent
python -m examples.ledger_demo
```

The [demo](examples/ledger_demo.py) calls the same [ledger validator](src/agent/result_ledger.py) used by the project. It creates a fictional model output, introduces a deliberate error in the ledger and simulates an author correcting the entry.

```text
SOURCE   model.csv | term=x | hr=1.20 | synthetic data
BLOCKED  Ledger reports 1.02. The source cell says 1.20.
RECHECK  Corrected entry 1.20 | MECHANICALLY_VALID
REVIEW   Scientific interpretation: PENDING
```

The validator checks the file fingerprint, finds one row by its key and compares the declared value with the named column. A matching value still leaves the cohort definition, model assumptions and interpretation open to review.

## How it works

Consider a researcher asking whether a baseline measurement is associated with infection. A first hospital admission and survival after admission require different starting dates and different populations. The study brief makes those choices explicit before analysis.

| Stage | Responsibility | Source |
| --- | --- | --- |
| Scope the study | Define eligibility, exposure, outcomes and time zero. | [Study design](src/agent/research_design.py) |
| Coordinate execution | Check execution permissions and record the R script version. | [CLI](agent.py) and [lightweight workflow](src/agent/lite.py) |
| Analyze | R handles cohort operations and statistical computations in the configured workspace. | [R utilities](R/) |
| Check evidence | Match reported numbers to aggregate tables and check counts and intervals. | [Ledger](src/agent/result_ledger.py) and [numeric checks](src/agent/result_invariants.py) |
| Review and deliver | Review the interpretation, then check documents, figures and package contents. | [Review](src/agent/review_gate.py) and [assembly](src/agent/delivery_assembly.py) |

The controller can block a run when its script changes during execution. A reviewer can request revisions or stop a project before writing. The exact checks depend on the workflow version.

## Test the validator

```bash
python -m unittest discover -s tests -p "test_result_ledger.py"
```

The [test suite](tests/test_result_ledger.py) exercises synthetic aggregate files. To explore the failure path, change the corrected estimate in the demo to 1.25. The second check should now fail because the source still contains 1.20.

## Scope of this release

This is a source snapshot and a runnable validation example. The full research pipeline depends on local configuration, authorized datasets, study-specific R scripts, review records and document templates. Those private resources are excluded. Some source comments and workflow guides are in Chinese.

The public demo does not run a model, query UK Biobank or produce a clinical recommendation. All example values are synthetic. Keep individual records, credentials and unpublished study materials out of issues and pull requests.
