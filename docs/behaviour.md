# Behaviour evidence

`extract_behaviour()` returns a `GroupResult` for the scoring combiner. It adds
small, explainable priors for registration, device attestation, account age,
past decisions, account/device/IP bursts, and near-duplicate report text.
These are scoring inputs, not rejection rules: independent corroborating
location and place evidence can still make an anonymous report credible.

The starter values and burst/duplicate thresholds are in
`config/behaviour.yaml`; treat them as uncalibrated priors and validate them
against labelled data before operational use. The `behaviour` scoring weight
is versioned in `config/scoring.yaml`.

Call `extract_behaviour(report, connection=..., redis_client=..., ip_address=...,
signal_id=..., account_id=..., device_id=...)` during scoring. The SQLAlchemy
connection loads account, device, and decision history; the Redis client can
be supplied directly or created from `REDIS_URL`. Account/device identifiers,
registration level, and IP address must come from trusted request or account
metadata, not from report fields.

The behaviour migration adds `accounts`, extends `api_devices` with account
and attestation metadata, adds `decisions`, and adds a 384-dimensional pgvector
embedding column and cosine HNSW index to `signals`. Recognized decision
outcomes are listed in the behavior configuration. Other outcomes do not
affect the prior.

## ONNX text embeddings

For near-duplicate detection, provide a local ONNX export of
`intfloat/multilingual-e5-small` and its matching `tokenizer.json`. The model
must produce 384-dimensional embeddings. Set `BEHAVIOUR_ONNX_MODEL_PATH` and
`BEHAVIOUR_TOKENIZER_PATH` to those files; in Compose, place them below
`models/multilingual-e5-small-onnx/` so the read-only `/app/models` mount can
see them. Text is prefixed with `query:` for lookup and `passage:` for storage,
mean-pooled when the ONNX output is token-level, and L2-normalized before
pgvector cosine comparison. Similarity is checked against the previous 24
hours; missing model files or inference failures skip only this feature.

Redis burst keys use HMAC digests rather than raw account, device, or IP values.
Set `BEHAVIOUR_HASH_SECRET` to the same secret on all API instances; when
omitted, the Redis URL is used as the HMAC key. Redis sorted sets retain only
the configured sliding-window interval.
