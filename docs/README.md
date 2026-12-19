# Repository guide

Start with [the synthetic demo](../examples/ledger_demo.py), then follow the [architecture diagram](architecture.svg).

| Area | Entry points |
| --- | --- |
| Command line | [agent/cli.py](../agent/cli.py) routes commands. |
| Study planning | [Research design](../agent/research/research_design.py), [literature search](../agent/literature/pubmed.py) |
| Execution | [Workflow](../agent/core/lite.py), [R execution](../agent/analysis/r_execution.py), [R utilities](../R/) |
| Evidence | [Ledger](../agent/analysis/result_ledger.py), [range checks](../agent/analysis/result_invariants.py) |
| Review and delivery | [Review](../agent/review/review_gate.py), [assembly](../agent/delivery/delivery_assembly.py) |
| Validation | [Unit tests](../tests/), [demo](../examples/ledger_demo.py) |

The agent package is the single source tree. Import modules by area, e.g. `from agent.analysis.result_ledger import check_result_ledger`. Keep working from the repository root. The Chinese [workflow specifications](../规范/) are versioned runtime inputs. Local data, settings, credentials and research artifacts stay outside the tracked source tree.

## Package index

- [core](../agent/core/): paths, workspace, lite, workflow, hash_diff
- [literature](../agent/literature/): daily_knowledge, literature_radar, pubmed, topic_literature, peer_reference
- [research](../agent/research/): definition_source, opportunity_miner, research_design, scientific_reasoning, topic_context, topic_gate
- [analysis](../agent/analysis/): r_execution, r_preflight, r_substitutions, result_invariants, result_ledger
- [review](../agent/review/): evidence_sufficiency, language_audit, methodology_review, quality_review, r_code_review, r_review_gate, reference_audit, result_value, review_discussion, review_focus, review_gate, visual_review
- [writing](../agent/writing/): evidence_layout, journal_focus, table_styles, template_contracts, writing_matrix, writing_templates
- [visualization](../agent/visualization/): figure_evidence, figure_plan, render
- [delivery](../agent/delivery/): delivery_assembly, delivery_flow, documents, docx_sanitize, pdf_preflight, production, publication, revisions
- [integrations](../agent/integrations/): claude_code_executor, deepseek_executor, harness
