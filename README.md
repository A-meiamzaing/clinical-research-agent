# Clinical Research Agent

A Python and R workflow for observational research. It connects a study question to the analysis script, the tables it produces and the numbers an author reports.

**Can a reviewer find the exact source of a number in a draft?** I built this workflow to make that question easier to answer. The offline demo catches a transposed estimate in a synthetic results ledger, then shows what still requires scientific review.

[Run the demo](#run-the-demo) · [Architecture](#how-it-works) · [Repository guide](docs/README.md)

![Study brief, Python orchestration, R analysis, aggregate tables and two review stages](docs/architecture.svg)

## Run the demo

Use Python 3.10 or newer. The demo needs only the standard library. It uses temporary files and makes no network calls.

```bash
git clone https://github.com/A-meiamzaing/clinical-research-agent.git
cd clinical-research-agent
python -m examples.ledger_demo
python -m agent --help
```

The [demo](examples/ledger_demo.py) calls the same [ledger validator](agent/analysis/result_ledger.py) used by the project. It creates a fictional model output, introduces a deliberate error in the ledger and simulates an author correcting the entry.

```text
SOURCE   model.csv | term=x | hr=1.20 | synthetic data
BLOCKED  Ledger reports 1.02. The source cell says 1.20.
RECHECK  Corrected entry 1.20 | MECHANICALLY_VALID
REVIEW   Scientific interpretation: PENDING
```

The validator checks the file fingerprint, finds one row by its key and compares the declared value with the named column. A matching value still leaves the cohort definition, model assumptions and interpretation open to review.

## Project layout

| Package | Responsibility |
| --- | --- |
| [agent/core](agent/core/) | Task coordination, paths and workspace state |
| [agent/literature](agent/literature/) | Search, retrieval and literature tracking |
| [agent/research](agent/research/) | Study design and feasibility |
| [agent/analysis](agent/analysis/) | R execution and aggregate result checks |
| [agent/review](agent/review/) | Methodology, evidence and independent review |
| [agent/writing](agent/writing/) | Writing plans, tables and templates |
| [agent/visualization](agent/visualization/) | Figure planning and rendering |
| [agent/delivery](agent/delivery/) | Document assembly, revisions and release |
| [agent/integrations](agent/integrations/) | Model executors and validation harness |

## How it works

Consider a researcher asking whether a baseline measurement is associated with infection. A first hospital admission and survival after admission require different starting dates and different populations. The study brief makes those choices explicit before analysis.

| Stage | Responsibility | Source |
| --- | --- | --- |
| Scope the study | Define eligibility, exposure, outcomes and time zero. | [Study design](agent/research/research_design.py) |
| Coordinate execution | Check execution permissions and record the R script version. | [CLI](agent/cli.py) and [lightweight workflow](agent/core/lite.py) |
| Analyze | R handles cohort operations and statistical computations in the configured workspace. | [R utilities](R/) |
| Check evidence | Match reported numbers to aggregate tables and check counts and intervals. | [Ledger](agent/analysis/result_ledger.py) and [numeric checks](agent/analysis/result_invariants.py) |
| Review and deliver | Review the interpretation, then check documents, figures and package contents. | [Review](agent/review/review_gate.py) and [assembly](agent/delivery/delivery_assembly.py) |

The controller can block a run when its script changes during execution. A reviewer can request revisions or stop a project before writing. The exact checks depend on the workflow version.

## Test the validator

```bash
python -m unittest discover -s tests -p "test_result_ledger.py"
```

The [test suite](tests/test_result_ledger.py) exercises synthetic aggregate files. To explore the failure path, change the corrected estimate in the demo to 1.25. The second check should now fail because the source still contains 1.20.

## Scope of this release

This is a source snapshot and a runnable validation example. The full research pipeline depends on local configuration, authorized datasets, study-specific R scripts, review records and document templates. Those private resources are excluded. Some source comments and workflow guides are in Chinese.

The public demo does not run a model, query UK Biobank or produce a clinical recommendation. All example values are synthetic. Keep individual records, credentials and unpublished study materials out of issues and pull requests.

## 中文快速入门

在仓库根目录运行 `python -m examples.ledger_demo`，使用合成数据核对结果。运行 `python -m agent --help` 查看命令。完整科研流程依赖本地配置、授权数据和模板。

分析后用 `review-results` 审阅结果。决定为 WRITE 时进入写作，STOP 时停止。交付前用 `review-delivery` 审阅，再验证和打包。修订时用 `revision-start` 登记范围，完成后运行 `revision-check`。详见[运行流程](规范/运行流程.md)。
