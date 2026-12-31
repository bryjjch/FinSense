# FinSense

FinSense is a financial news sentiment tool: a fine-tuned FinBERT classifier scores news about a given equity as negative, neutral, or positive, surfaced as a per-symbol heatmap dashboard.

<img width="1484" height="766" alt="Screenshot 2026-07-28 at 9 31 42 PM" src="https://github.com/user-attachments/assets/acedfbab-e783-4d37-8759-d9f0557554f2" />

A daily GitHub Actions job collects news for 275 large US-listed companies, scores it with the model on the runner, and publishes one JSON file that the site reads. The site has no backend.

```
GitHub Actions, daily 13:17 UTC            `data` branch              Vercel
┌────────────────────────────────┐      ┌────────────────┐      ┌─────────────┐
│ Google News ─► FinBERT ─► JSON │ ───► │ sentiment.json │ ◄─── │ React site  │
└───────────────▲────────────────┘      └────────────────┘      └─────────────┘
                │
     `model-v1` release (weights)
```

FinSense originally ran on AWS, with on-demand scoring for any ticker, LLM labeling of uncertain predictions, and a SageMaker retraining pipeline. That code and its Terraform are still here and documented [below](#original-aws-architecture), but the site does not use them and nothing deploys them.

## Repository layout

| Path | Purpose |
|------|---------|
| `scripts/score_daily.py` | The daily job: collect, score, write JSON |
| `src/` | All application and model code — see `src/README.md`. The daily job reuses the news collector, the serving handler and the score aggregation |
| `src/lambdas/` | The nine Lambda handlers and the `finsense_shared` code layer they share |
| `src/sagemaker/` | The training pipeline definition and the endpoint's serving handler |
| `src/training/` | The training package: data prep, MLM, classifier, evaluation, pseudo-labeling |
| `terraform/` | The original AWS stack, split into modules — see `terraform/README.md` |
| `terraform/modules/` | One module per slice of the stack (storage, queues, pipeline, api, sagemaker, ecr, github-oidc) |
| `terraform/env/` | `prod.tfvars`, the production values |
| `.github/workflows/` | `daily-scores.yml` scores and publishes; `test.yml` runs the tests |
| `scripts/` | The daily job, plus build helpers for the AWS Lambdas |
| `frontend/` | React + TypeScript + Vite dashboard (sentiment heatmap, ticker search) |
| `tests/` | Pytest suite covering the training package, the Lambda handlers, and the pipeline definition |
| `notebooks/` | Exploratory notebooks |
| `data/` | Local download location for Financial PhraseBank, used by the notebooks. Cloud training reads the copy in S3 instead |

## Environment setup

### Tools

| Tool | Needed for |
|------|-----------|
| Python ≥ 3.10 (CI uses 3.12) | The training package, the Lambda handlers, the pipeline build script |
| Node ≥ 20 | The frontend |
| Docker, Terraform ≥ 1.5, AWS CLI v2 | Only for redeploying the AWS stack |

### Python

The project has no base dependencies. Every environment is an extra in
`pyproject.toml`, so you install only what you need:

```bash
python -m venv .venv && source .venv/bin/activate

pip install -e ".[train,dev]"           # training, pseudo-labeling, and the test suite
pip install -e ".[train,dev,pipeline]"  # the above plus the SageMaker SDK — what CI runs
pip install -e ".[pipeline]"            # SDK only, no torch: builds/upserts the pipeline
pip install -e ".[serve]"               # inference-only stack
```

Run the suite with `pytest`. The pipeline-definition tests skip without the `pipeline`
extra, so use the CI combination if you are changing `src/sagemaker/pipeline/`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

It needs no configuration: the site reads the published `sentiment.json`. Vercel deploys
`frontend/` on every push to `main`.

### Daily scores

`daily-scores.yml` runs once a day, or on demand from the Actions tab. Each run replaces
the only commit on the `data` branch. If fewer than 80% of tickers return news, the run
fails and the previous scores stay up. GitHub may pause the schedule after 60 days without
repository activity; re-enable it from the Actions tab.

To run the same job locally:

```bash
gh release download model-v1 && mkdir -p model && tar xzf finsense-model.tar.gz -C model
pip install torch==2.13.0 transformers==5.5.3 numpy==2.1.3 boto3
python scripts/score_daily.py --model-dir model --out sentiment.json
```

To ship a new model, publish it as a new release and update `MODEL_TAG` and `MODEL_SHA256`
in the workflow. The released weights are licensed CC BY-NC-SA 3.0, following Financial
PhraseBank, so they are for non-commercial use.

## Original AWS architecture

> The site no longer uses this stack and no workflow deploys it. This section describes
> how it was built and run.

### AWS, one time per account

The state backend and a few pieces of data live outside Terraform. Do these
once, from a workstation with admin credentials.

1. **Create the state backend** — the S3 bucket and DynamoDB lock table named in
   `terraform/backend.hcl` (`finsense-terraform-state-bucket`,
   `finsense-terraform-states-table`). Terraform cannot create its own backend.

2. **Store the API keys** in Secrets Manager, each as JSON `{"api_key": "..."}`:
   a Google AI Studio key (required — `pipeline_label` cannot label without it), an
   OpenAI key (optional, alternative provider), and optionally Reddit credentials as
   `{"client_id": "...", "client_secret": "..."}` to enable the social source.

3. **Apply once locally** to create everything, including the GitHub OIDC provider and the
   CI roles. This takes three commands, because the Lambdas cannot be created before their
   images exist and the ECR repositories that hold those images are themselves Terraform
   resources:

   ```bash
   cd terraform
   cp terraform.tfvars.example terraform.tfvars   # put your secret ARNs here
   terraform init -backend-config=backend.hcl

   # 1. the registries only
   terraform apply -var-file=env/prod.tfvars -target=module.ecr \
     -var "image_tag=$(../scripts/image-tag.sh)"

   # 2. build and push the nine images (also writes image_tag.auto.tfvars)
   ../scripts/lambda-build-push.sh

   # 3. everything else
   terraform apply -var-file=env/prod.tfvars
   ```

   Only the first apply needs `-var image_tag=...`; after step 2 the tag is picked up
   automatically from the generated `image_tag.auto.tfvars`.

4. **Seed the Financial PhraseBank corpus.** The training pipeline reads it from S3, and
   it is licence-gated, so it is not in the repo and not a Terraform-managed object:

   ```bash
   aws s3 cp data/FinancialPhraseBank-v1.0/FinancialPhraseBank-v1.0/Sentences_75Agree.txt \
     "s3://$(terraform -chdir=terraform output -raw data_bucket_name)/reference/phrasebank/"
   ```

### Overview

```
                 EventBridge (daily cron)
                          │
                          ▼
                 ┌─────────────────┐
                 │pipeline_dispatch│  one collect task per ticker (SSM ticker list)
                 └────────┬────────┘
                     [collect queue]
                          ▼
                 ┌─────────────────┐      s3://data/raw/dt=…/symbol=…/
                 │ pipeline_collect│─────────────────────────────────►
                 └────────┬────────┘
                     [predict queue]
                          ▼
                 ┌─────────────────┐◄────► SageMaker Serverless endpoint
                 │ pipeline_predict│─────► s3://data/predictions/ + curated/ (high conf)
                 └───┬─────────┬───┘
      [cache-write queue]   [label queue]
                 │             ▼
                 │      ┌──────────────┐        LLM (Gemini / OpenAI)
                 │      │pipeline_label│◄──────►
                 │      └──────┬───────┘
                 │             └───────► s3://data/pseudo/ + curated/ (LLM labels)
                 ▼
          ┌─────────────┐
          │ cache_write │──────► DynamoDB sentiment_cache
          └─────────────┘
                 ▲
      [cache-write queue]
                 │
   ┌─────────────┴───────────────────────────────────┐
   │ API Gateway HTTP API                            │
   │   POST /sentiment/by-symbol   → api_sentiment ──┘ (live collect + score)
   │   GET  /sentiment/cache[/{symbol}] → api_cache_read  (reads DynamoDB)
   │   GET  /tickers/suggest       → api_ticker_suggest
   └─────────────────────────────────────────────────┘
```

#### Storage

Two S3 buckets and one DynamoDB table, all in `modules/storage`:

- **Models bucket** — model artifacts, written by SageMaker training jobs. Nothing is
  uploaded from a workstation.
- **Data bucket** — the pipeline's `raw/`, `predictions/`, `pseudo/` and `curated/`
  partitions, plus the seeded `reference/phrasebank/` corpus. Everything is written in
  Hive-style partitions (`dt=YYYY-MM-DD/symbol=AAPL/`) as JSON Lines, so the bucket can
  be registered as a single Athena table and queried by date, symbol, or label source. A
  lifecycle rule expires `raw/` and `predictions/` after `data_retention_days` (90);
  `pseudo/` and `curated/` are kept indefinitely because they are training data.
- **DynamoDB `sentiment_cache`** — one row per symbol with the latest score, label,
  article count and recent headlines. TTL cleanup runs off `expires_at`.

Both buckets are private, encrypted, versioned and TLS-only.

#### Daily ingestion pipeline

An EventBridge cron fires `pipeline_dispatch` once a day (13:00 UTC). Each stage is a
single-purpose Lambda consuming one SQS queue and producing onto the next; the four
queues each have a dead-letter queue, and visibility timeouts are 6× the consumer's
timeout. No stage imports another — they agree only on the key layout and task shapes in
`finsense_shared.pipeline`, and every stage is idempotent, so redelivery is safe.

`pipeline_predict` is where the loop closes. Predictions whose top-class probability
clears `low_conf_top_prob` (0.65) go straight to `curated/` as training data; the rest
are routed to `pipeline_label`, which asks an LLM for a label and writes that to
`pseudo/` and `curated/`. The per-symbol aggregate goes onto the cache-write queue.

#### HTTP API

An API Gateway HTTP API (v2) with CORS and stage-level throttling fronts three Lambdas.
Two access patterns coexist: `POST /sentiment/by-symbol` collects live text and invokes
the endpoint for a fresh score, while `GET /sentiment/cache/{symbol}` reads the
pre-computed DynamoDB row — which is what the UI heatmap uses, since it reads the same
symbols repeatedly.

Both paths reach DynamoDB through the same cache-write queue. `cache_write` is the only
function with write access to the table, and its put is conditional on `updated_at` not
regressing, so queue reordering can never overwrite a symbol with older data.

#### Inference and retraining

The model is served from a **SageMaker Serverless Inference** endpoint, which removes
idle cost for a workload with infrequent demand at the price of cold-start latency after
a quiet period. Terraform owns the endpoint's name, execution role and serverless sizing
— but not the endpoint itself.

Retraining runs entirely in the cloud, either on the `retrain_schedule` (disabled by
default) or started by hand from the SageMaker console. A run that clears the macro-F1
threshold registers a model package as `PendingManualApproval`; a run that misses it
registers nothing. Approving the package emits an EventBridge event that invokes
`model_promote`, which mints a model and endpoint config and updates the endpoint in
place, pruning all but the last `model_versions_to_keep` (3) generations. Rollback is the
same mechanism in reverse: re-approve an older package.
