# Evaluation status

The end-to-end evaluator is implemented in `scripts/evaluate.py`, but the 40 sample intents have not been run through the live model. This workspace has no `OPENAI_API_KEY` and no explicit evaluation delivery coordinates; the dataset intents include city names only. The evaluator exits before running if either configuration is missing, rather than inventing locations or recording model failures as meaningful task results.

To produce the required metrics, configure a model key and `TWIGGY_EVAL_LOCATIONS_JSON` for all six dataset cities, start the app, then run:

```powershell
python scripts/evaluate.py
```

The script writes the observed task success rate, constraint violations, average tool calls, average latency, and cost estimate (or explains missing token-price data) here.

