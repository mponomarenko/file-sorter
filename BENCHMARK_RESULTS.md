# Classifier Speed Benchmark Results

**Date**: 2026-12-27  
**Router**: model-router at 10.0.0.20:8090  
**Test**: 7 acceptance cases, single-threaded, warm models

## Summary: Speed by Model (Logprob Mode)

| Model | Avg/file | Total (7 cases) | Accuracy | Speedup vs Chat |
|-------|----------|-----------------|----------|-----------------|
| qwen3-coder-30b-a3b | 0.09s | 0.66s | 7/7 (100%) | 7.2x faster |
| fast | 0.27s | 1.90s | 7/7 (100%) | 2.4x faster |
| gemma3n:e4b | 0.25s | 1.77s | 7/7 (100%) | 2.6x faster |
| muse-glimmer-30b | 5.72s | 40.06s | 0/7 (0%) | 0.1x (slower) |

**Baseline**: Chat mode (OpenAI-compatible) averages 0.65s/file with 43-57% accuracy.

## Key Findings

### Speed
1. **qwen3-coder-30b-a3b is fastest**: 0.09s/file (7.2x faster than chat)
2. **fast and gemma3n:e4b are good**: 0.25-0.27s/file (2.4-2.6x faster than chat)
3. **muse-glimmer-30b is unusable**: 5.72s/file, likely not optimized for classification

### Accuracy
1. **Logprob mode: 100% accuracy** on all 7 test cases across fast models
2. **Chat mode: 43-57% accuracy** - often picks wrong subcategories or Unknown
3. **Model quality matters less than mode** - logprob always beats chat

### System One (Decision Models)
- kev-4b backend was unresponsive during benchmark
- Raw HTTP showed 15-16s cold start, 0.5s warm
- Classifier integration experienced connection failures
- Needs investigation before production use

## Recommendations

### For Production Use
1. **Use logprob mode** - faster and more accurate than chat
2. **Model selection**:
   - **Best**: qwen3-coder-30b-a3b (0.09s/file, 7.2x speedup)
   - **Good alternatives**: fast, gemma3n:e4b (0.25-0.27s/file)
   - **Avoid**: muse-glimmer-30b (too slow, poor accuracy)
3. **Skip chat mode** for classification - use logprob instead

### For Large Workloads
- At 0.09s/file, 10,000 files = 15 minutes (single-threaded)
- With concurrency=4, 10,000 files = ~4 minutes
- Chat mode would take: 10,000 files × 0.65s = 108 minutes

## Test Details

### Test Cases (7 total)
1. invoice_pdf → Documents/Finance
2. vacation_photo_jpg → Media/Photos
3. song_mp3 → Media/Music
4. python_source → Software/Source_Code
5. installer_exe → Software/Installers
6. movie_mp4 → Media/Videos
7. research_paper → Documents/Other (acceptable: Media/Books/Research)

### Per-Case Latency (qwen3-coder-30b-a3b)
```
invoice_pdf:          0.10s
vacation_photo_jpg:   0.10s
song_mp3:             0.08s
python_source:        0.09s
installer_exe:        0.09s
movie_mp4:            0.09s
research_paper:       0.10s
```

### Chat Mode Failures (fast model)
```
invoice_pdf:    WRONG → Documents/Taxes/Receipts (expected: Documents/Finance)
song_mp3:       WRONG → Unknown (expected: Media/Music)
movie_mp4:      WRONG → Media/Videos/Shows (too specific)
research_paper: WRONG → Documents/Legal (expected: Documents/Other)
```

## Command to Reproduce

```bash
cd /home/mikep/file-sorter
CLASSIFIER=manual .venv/bin/python -c "
import asyncio, time
from app.classifiers.logprob import LogprobClassifier
from tests.integration.acceptance_cases import ACCEPTANCE_CASES, case_outcome

async def test():
    clf = LogprobClassifier('http://10.0.0.20:8090', 'qwen3-coder-30b-a3b', 'bench')
    times = []
    pass_count = 0
    for case in ACCEPTANCE_CASES:
        t0 = time.perf_counter()
        resp = await clf.classify(case.filename, f'D/{case.filename}', case.mime, case.sample, {})
        elapsed = time.perf_counter() - t0
        times.append(elapsed)
        outcome = case_outcome(case, str(resp.path))
        if outcome == 'pass':
            pass_count += 1
        print(f'{case.name}: {resp.path} ({elapsed:.2f}s) [{outcome}]')
    print(f'Avg: {sum(times)/len(times):.2f}s')
    print(f'Accuracy: {pass_count}/{len(ACCEPTANCE_CASES)}')
    await clf.close()

asyncio.run(test())
"
```

**Note**: Prior System One benchmarks (3.2x speedup) were affected by prompt-cache artifacts; see SYSTEMONE_MODELS.md for historical context.
