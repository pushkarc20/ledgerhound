## Categorization on held-out merchants: rules only vs rules + LLM fallback

| Model | Datasets | Rules only | Rules + LLM | Fragments sent / dataset | Median latency / dataset | Cost / 1,000 txns |
|---|---|---|---|---|---|---|
| claude-haiku-5-5 | 5 | 28.5% | **94.7%** | 19.0 | 2.5 s | $0.0014 |
| qwen3:4b-instruct | 3 | 27.2% | **89.3%** | 19.0 | 15.1 s | $0 |

- **claude-haiku-5-5** most common mistakes: KROGER FUEL CTR: Transport (expected Groceries) x46; WAL MART: Groceries (expected Shopping) x33
- **qwen3:4b-instruct** most common mistakes: SQ SWEETGREEN: Groceries (expected Dining) x36; KROGER FUEL CTR: Transport (expected Groceries) x31; WALMART COM: Housing (expected Shopping) x28
