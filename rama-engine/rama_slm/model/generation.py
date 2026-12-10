from __future__ import annotations

from .tokenizer import BOS_ID, EOS_ID


def generate(
    model,
    tokenizer,
    prompt: str,
    max_new_tokens: int = 160,
    temperature: float = 0.8,
    top_k: int = 40,
    device: str = "cpu",
    *,
    do_sample: bool = True,
    top_p: float = 1.0,
    repetition_penalty: float = 1.0,
) -> str:
    import torch
    if temperature <= 0:
        raise ValueError("temperature must be greater than zero.")
    if top_k < 0:
        raise ValueError("top_k must be zero or greater.")
    if not 0 < top_p <= 1:
        raise ValueError("top_p must be greater than zero and at most one.")
    if repetition_penalty <= 0:
        raise ValueError("repetition_penalty must be greater than zero.")
    ids = tokenizer.encode(prompt, add_bos=True)
    if not ids:
        ids = [BOS_ID]
    model.eval()
    generated_ids = []
    with torch.no_grad():
        for _ in range(max_new_tokens):
            context = torch.tensor([ids[-model.config["block_size"]:]], dtype=torch.long, device=device)
            logits = model(context)[:, -1, :]
            if do_sample:
                logits = logits / temperature
            if repetition_penalty != 1.0:
                seen_tokens = torch.tensor(sorted(set(ids)), dtype=torch.long, device=device)
                seen_logits = logits.index_select(1, seen_tokens)
                penalized_logits = torch.where(
                    seen_logits < 0,
                    seen_logits * repetition_penalty,
                    seen_logits / repetition_penalty,
                )
                logits = logits.scatter(1, seen_tokens.unsqueeze(0), penalized_logits)
            if top_k > 0:
                values, _ = torch.topk(logits, min(top_k, logits.shape[-1]))
                logits[logits < values[:, [-1]]] = float("-inf")
            if do_sample and top_p < 1.0:
                sorted_logits, sorted_indices = torch.sort(logits, descending=True)
                cumulative_probabilities = torch.softmax(sorted_logits, dim=-1).cumsum(dim=-1)
                remove_tokens = cumulative_probabilities > top_p
                remove_tokens[..., 1:] = remove_tokens[..., :-1].clone()
                remove_tokens[..., 0] = False
                sorted_logits[remove_tokens] = float("-inf")
                logits = torch.full_like(logits, float("-inf")).scatter(
                    1, sorted_indices, sorted_logits,
                )
            probabilities = torch.softmax(logits, dim=-1)
            next_id = (
                int(torch.multinomial(probabilities, num_samples=1).item())
                if do_sample else int(torch.argmax(logits, dim=-1).item())
            )
            if next_id == EOS_ID:
                break
            ids.append(next_id)
            generated_ids.append(next_id)
    return tokenizer.decode(generated_ids)
