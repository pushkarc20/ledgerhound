## Routing by task, derived from the evals

Rule: a model qualifies if it meets the task's quality bar; prefer a qualifying local model (stays on this machine, $0), else the cheapest qualifying cloud model.

### Categorize unknown merchants (bar: 85% accuracy (held-out))

| Model | Where | Accuracy (held-out) | Cost / dataset | Median latency | Meets bar |
|---|---|---|---|---|---|
| qwen3:4b-instruct **chosen** | local | 89.3% | $0 | 15.1 s | yes |
| claude-haiku-5-5 | cloud | 94.7% | $0.0004 | 2.5 s | yes |

Chosen: **qwen3:4b-instruct**: local model meets the 85% bar (89.3%): stays on this machine, $0.

### Multi-step reasoning (agent loop) (bar: 95% task pass rate)

| Model | Where | Task pass rate | Cost / task | Median latency | Meets bar |
|---|---|---|---|---|---|
| qwen3:4b-instruct | local | 66.7% | $0 | 12.0 s | no |
| claude-haiku-5-5 **chosen** | cloud | 100.0% | $0.0008 | 4.0 s | yes |
| claude-sonnet-5-5 | cloud | 100.0% | $0.0199 | 4.3 s | yes |
| claude-opus-5-5 | cloud | 100.0% | $0.0424 | 5.6 s | yes |

Chosen: **claude-haiku-5-5**: no local model meets the 95% bar; best local scored 66.7%; cheapest cloud model that does (100.0%).

### The three modes, end to end (one held-out dataset categorized, then one agent task)

| Mode | Categorization accuracy | Agent pass rate | Est. cost | Latency | Merchant fragments leave the machine | Question and tool results leave |
|---|---|---|---|---|---|---|
| local | 89.3% | 67% | $0 | 27.1 s | no | no |
| cloud | 94.7% | 100% | $0.0013 | 6.5 s | **yes** | yes |
| routed (local + Haiku) | 89.3% | 100% | $0.0008 | 19.1 s | no | yes |

Routing categorization locally saves $0.0004 per dataset, so the reason to route is privacy, not cost: merchant fragments stay on the machine, for 5.3 points of accuracy and 12.6 s of latency. Reasoning stays in the cloud because the local model passes 67% of agent tasks against the 95% bar.
