#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PYTHON="${PYTHON:-$PROJECT_ROOT/.venv/bin/python}"
BASE_MODEL="$PROJECT_ROOT/Qwen_Qwen2.5-0.5B"
DATA_DIR="$PROJECT_ROOT/data/qwen2.5_0.5b_combined_90_10/sft"
RUN_ID="$(date '+%Y%m%d_%H%M%S')"
OUTPUT_DIR="${OUTPUT_DIR:-$PROJECT_ROOT/checkpoints/qwen2.5_0.5b_rama_chunked_$RUN_ID}"
LOG_FILE="${LOG_FILE:-$PROJECT_ROOT/experiments/training_logs/qwen2.5_rama_$RUN_ID.log}"
EPOCHS="${EPOCHS:-3}"
RESUME_FROM_CHECKPOINT="${RESUME_FROM_CHECKPOINT:-}"

cd "$PROJECT_ROOT"

if [[ ! -x "$PYTHON" ]]; then
    printf 'Python environment not found or not executable: %s\n' "$PYTHON" >&2
    printf 'Create it with: python3 -m venv .venv\n' >&2
    exit 1
fi

for path in \
    "$BASE_MODEL/config.json" \
    "$DATA_DIR/train.jsonl" \
    "$DATA_DIR/validation.jsonl"; do
    if [[ ! -f "$path" ]]; then
        printf 'Required training input is missing: %s\n' "$path" >&2
        exit 1
    fi
done

if [[ -n "$RESUME_FROM_CHECKPOINT" ]]; then
    if [[ ! -d "$OUTPUT_DIR" ]]; then
        printf 'Resume output directory does not exist: %s\n' "$OUTPUT_DIR" >&2
        exit 1
    fi
    if [[ ! -d "$RESUME_FROM_CHECKPOINT" ]]; then
        printf 'Resume checkpoint does not exist: %s\n' "$RESUME_FROM_CHECKPOINT" >&2
        exit 1
    fi
elif [[ -e "$OUTPUT_DIR" ]]; then
    printf 'Refusing to overwrite an existing run: %s\n' "$OUTPUT_DIR" >&2
    printf 'Set OUTPUT_DIR to a new path to start another run.\n' >&2
    exit 1
fi

"$PYTHON" - <<'PY'
import torch
import transformers
import peft
import accelerate

if not torch.backends.mps.is_available():
    raise SystemExit("Apple MPS is unavailable; this launcher requires an MPS-enabled PyTorch.")

probe = torch.ones((2, 2), device="mps", dtype=torch.bfloat16, requires_grad=True)
(probe @ probe).float().sum().backward()
torch.mps.synchronize()

print(
    "Environment ready:",
    f"torch={torch.__version__}",
    f"transformers={transformers.__version__}",
    f"peft={peft.__version__}",
    f"accelerate={accelerate.__version__}",
    "MPS BF16 forward/backward=ok",
)
PY

mkdir -p "$(dirname "$LOG_FILE")"
printf 'Checkpoint output: %s\nTraining log: %s\n' "$OUTPUT_DIR" "$LOG_FILE"

run_training() {
    "$PYTHON" "$PROJECT_ROOT/scripts/finetune_qwen25_rama.py" \
        --base-model "$BASE_MODEL" \
        --train-data "$DATA_DIR/train.jsonl" \
        --validation-data "$DATA_DIR/validation.jsonl" \
        --output-dir "$OUTPUT_DIR" \
        --device mps \
        --precision bf16 \
        --epochs "$EPOCHS" \
        --batch-size 1 \
        --gradient-accumulation-steps 8 \
        --max-seq-length 512 \
        --chunk-long-examples \
        --chunk-overlap 32 \
        --save-steps 20 \
        --eval-steps 20 \
        "$@" \
        2>&1 | tee "$LOG_FILE"
}

if [[ -n "$RESUME_FROM_CHECKPOINT" ]]; then
    run_training --resume-from-checkpoint "$RESUME_FROM_CHECKPOINT"
else
    run_training
fi
