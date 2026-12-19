# Repository guide

Start with [the synthetic demo](../examples/ledger_demo.py), then follow the [architecture diagram](architecture.svg).

| Area | Entry points |
| --- | --- |
| Command line | [agent.py](../agent.py) routes commands. |
| Study planning | [Research design](../src/agent/research_design.py), [literature search](../src/agent/pubmed.py) |
| Execution | [Workflow](../src/agent/lite.py), [R execution](../src/agent/r_execution.py), [R utilities](../R/) |
| Evidence | [Ledger](../src/agent/result_ledger.py), [range checks](../src/agent/result_invariants.py) |
| Review and delivery | [Review](../src/agent/review_gate.py), [assembly](../src/agent/delivery_assembly.py) |
| Validation | [Unit tests](../tests/), [demo](../examples/ledger_demo.py) |

The root agent package forwards existing imports to src/agent. Keep working from the repository root. The Chinese [workflow specifications](../规范/) are versioned runtime inputs. Local data, settings, credentials and research artifacts stay outside the tracked source tree.
