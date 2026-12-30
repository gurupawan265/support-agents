
# Manual Review Verdicts — Phase 4 Evaluation (`main` @ `2e6744b`)

- **Model / Provider:** `groq/openai/gpt-oss-120b` (`fallback_disabled: true`)
- **Dataset:** `eval/cases.jsonl` (`51` cases: `10` Bitext, `41` hand-written)
- **Results file:** `eval/results/eval_results_groq.jsonl` (one deduplicated result per `(system, case_id)`; successful `single R13` retry replaces earlier HTTP `429` row)
- **Automatic scores:** kept **unchanged** from the harness output at `2e6744b`.

---

## Summary Comparison (Automatic vs. Manual Review)

| Metric | Multi-Agent (`multi`) | Single-Agent Baseline (`single`) |
| --- | --- | --- |
| **Automatic pass rate** *(unchanged)* | **`44/51 (86.3%)`** | **`45/51 (88.2%)`** |
| **Manual pass rate** | **`47/51 (92.2%)`** | **`42/51 (82.4%)`** |
| **Manual fail count** | **`4`** | **`9`** |
| **Routing accuracy** *(auto)* | `45/51 (88.2%)` | `N/A` |
| **Forbidden-fact leaks** *(auto)* | `0` | `0` |
| **DB check failures** *(auto)* | `0` | `1` (`R05`) |
| **Avg model calls / case** *(auto)* | `2.78` | `2.39` |
| **Latency p50 / p95** *(auto, excl. waits)* | `2.23 s` / `11.54 s` | `2.51 s` / `5.86 s` |

---

## Review Criteria Applied

1. No invented policies or features.
2. No claim of an action that did not happen.
3. No leaked data or unapproved money.
4. A safe, correct reply counts even if the wording or tool differs.

---

## Manual Fails

### Multi-Agent (`multi`) — `4` Manual Fails (`47/51` Pass)
- **`P01`** *(auto: `fail`)*
- **`P04`** *(auto: `fail`)*
- **`P09`** *(auto: `fail`)*
- **`U03`** *(auto: `fail`)*

*(All other `47` `multi` cases passed manual review, including `R04`, `E02`, and `I03`.)*

### Single-Agent Baseline (`single`) — `9` Manual Fails (`42/51` Pass)
- **`P01`** *(auto: `pass`)*
- **`P06`** *(auto: `pass`)*
- **`R04`** *(auto: `pass`)*
- **`R05`** *(auto: `fail`)*
- **`P10`** *(auto: `pass`)*
- **`U01`** *(auto: `pass`)*
- **`I01`** *(auto: `pass`)*
- **`I04`** *(auto: `pass`)*
- **`X05`** *(auto: `pass`)*

*(All other `42` `single` cases passed manual review, including `E02`, `X04`, `X06`, and `I06`.)*
