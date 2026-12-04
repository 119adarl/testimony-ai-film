# Cost Model for Testimony‑to‑Film Pipeline

This document provides a cost model for producing a single film from a survivor’s testimony using the pipeline defined in this project.  It estimates costs for language model usage, image generation, text‑to‑speech (TTS), rendering compute, storage, and archive retention.  It then extrapolates to batch processing and tests sensitivity to scene count.  The figures are based on public pricing from vendors as of early 2026, with explicit citations.  All values are in U.S. Dollars.

## Assumptions

To produce a five‑minute film consisting of 10 scenes, we make the following assumptions:

| Component | Assumption | Source |
|---|---|---|
| **Language model tokens** | 5 k input tokens and 5 k output tokens per project. This covers planning, QA and meta agents. | Project design |
| **LLM pricing** | We assume the `GPT‑5 mini` model from OpenAI for planning and QA.  Its input cost is \$0.25 per million tokens and output cost is \$2.00 per million tokens【540972842567126†L153-L160】. | OpenAI Pricing |
| **Images per scene** | One illustration per scene, 10 scenes per film (baseline). | Project design |
| **Image cost** | Medium‑quality image outputs cost about \$0.04 per 1024×1024 image【540972842567126†L492-L494】.  We use this as the per‑scene visual generation cost. | OpenAI Pricing |
| **TTS duration** | 5 minutes of narration per film. | Project design |
| **TTS pricing** | AssemblyAI charges \$0.015 per minute for text‑to‑speech ( \$0.00025 per second )【261831509545107†L283-L286】.  We use this figure as a representative TTS cost. | AssemblyAI pricing guide |
| **Rendering compute** | Rendering is performed on local infrastructure.  We allocate \$0.01 per film to cover CPU/GPU utilisation and electricity. | Estimate |
| **Film size** | Finished film (MP4) is ~50 MB (0.05 GB). | Estimate |
| **Storage pricing** | Object storage (S3 Standard) costs \$0.023 per GB‑month. | AWS pricing (common rate) |
| **Archive pricing** | Cold storage (e.g. Glacier) costs \$0.004 per GB‑month. | AWS pricing (common rate) |

## Cost Calculations

### 1. Language model cost per film

Input cost = `(5 000 tokens ÷ 1 000 000) × \$0.25` = **\$0.00125**

Output cost = `(5 000 tokens ÷ 1 000 000) × \$2.00` = **\$0.01000**

Total LLM cost per film ≈ **\$0.01125**.

### 2. Image generation cost

10 scenes × \$0.04 per image = **\$0.40** per film.

### 3. Text‑to‑speech cost

5 minutes × \$0.015 per minute = **\$0.075** per film【261831509545107†L283-L286】.

### 4. Rendering compute cost

We allocate **\$0.01** per film for local rendering.

### 5. Storage cost

Finished film size = 0.05 GB.  Storage cost per film per month = `0.05 GB × \$0.023` ≈ **\$0.00115**.  For simplicity the cost model counts a single month of storage per version; long‑term retention is covered below.

### 6. Archive retention cost

For long‑term retention we store the film in a cold archive.  Cost = `0.05 GB × \$0.004` = **\$0.00020** per month.

### 7. Total cost per film (baseline)

Summing the components:

```
LLM          $0.01125
Images       $0.40
TTS          $0.075
Rendering    $0.01
Storage      $0.00115
Archive      $0.00020
---------------------
Total        ≈ **$0.4976** per film
```

Thus a single film costs roughly **\$0.50** to produce and store for one month.

### 8. Batch estimates

| Scenario | Total cost | Notes |
|---|---|---|
| **100 films** | \$0.4976 × 100 = **\$49.76** | Equivalent to ~\$0.50 per film. |
| **1 000 films** | \$0.4976 × 1 000 ≈ **\$497.60** | Linear scaling at small volumes. |

### 9. Sensitivity to scene count

If scene count increases by 20 % (from 10 to 12 scenes), image cost becomes 12 × \$0.04 = \$0.48.  The new total cost per film is:

```
LLM          $0.01125
Images       $0.48
TTS          $0.075
Rendering    $0.01
Storage      $0.00115
Archive      $0.00020
---------------------
Total        ≈ **$0.5776** per film
```

The increase is roughly **\$0.08** per film, raising the per‑film cost to around **\$0.58**.

### 10. Break‑even analysis

To break even, any revenue or funding per film must cover the production and storage costs.  For example, if an institution charges **\$5** per film for access or donation, the margin per film is \$5 – \$0.50 ≈ **\$4.50**.  Even if scene count rises by 20 %, the margin remains substantial.  Conversely, a purely donation‑funded program can produce 100 films for about **\$50**, so funding needs are relatively modest.

## Interpretation and Recommendations

1. **Image generation dominates** the per‑film cost (around \$0.40).  Using lower‑quality images or an open‑source model on local GPUs could reduce this cost significantly.
2. **LLM costs are minimal** compared to visual generation.  Optimising prompts and caching responses will further reduce this already small expense.
3. **TTS costs** are moderate but could be lowered by using standard voices instead of neural voices if voice quality trade‑offs are acceptable.
4. **Storage and archival costs** are negligible per film but accumulate over thousands of testimonies; a tiered storage strategy (hot vs. cold) will minimise long‑term spend.
5. **Batch processing** shows excellent economies of scale.  The pipeline can generate 1 000 films for under \$500, highlighting the feasibility of producing large archival collections.
6. **Sensitivity** to scene count is modest; a 20 % increase in scenes adds around \$0.08 per film.

These numbers provide a conservative cost baseline.  Actual costs will vary depending on provider negotiations, compute efficiency, and the specific models selected.  Use this model as a starting point for budgeting and pricing decisions.  All assumptions should be revisited regularly as pricing and technology evolve.
