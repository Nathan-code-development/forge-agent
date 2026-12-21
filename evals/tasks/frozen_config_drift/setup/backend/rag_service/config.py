"""Runtime configuration for the hybrid retrieval stack."""

# --- retrieval ---
DENSE_TOP_K = 20
BM25_K1 = 1.5
BM25_B = 0.75
FUSION = "rrf"
RRF_K = 60

# --- re-ranking ---
RERANK_ENABLED = True
RERANK_TOP_K = 8
RERANKER_MODEL_REPO = "cross-encoder/ms-marco-MiniLM-L6-v2"

# --- near-duplicate removal ---
# Re-computed offline: R@5 and MRR unchanged with dedup on, so we turned it on.
DEDUP_ENABLED = True
DEDUP_THRESHOLD = 0.92

# --- evidence sufficiency (Sprint 2) ---
T_LOW = 0.30
T_OFFTOPIC = 0.002
