"""Small dependency-free byte BPE tokenizer trained from scratch."""
from __future__ import annotations

import json
import heapq
import re
from collections import Counter
from pathlib import Path

PAD_ID, BOS_ID, EOS_ID, UNK_ID = 256, 257, 258, 259
BASE_VOCAB_SIZE = 260

class ByteBPETokenizer:
    def __init__(self, merges: list[tuple[int, int]] | None = None):
        self.merges = list(merges or [])
        self.merge_ranks = {pair: rank for rank, pair in enumerate(self.merges)}
        self.token_bytes: list[bytes | None] = [bytes([i]) for i in range(256)] + [None] * 4
        for left, right in self.merges:
            if left >= len(self.token_bytes) or right >= len(self.token_bytes) or self.token_bytes[left] is None or self.token_bytes[right] is None:
                raise ValueError("Invalid BPE merge table: merge refers to an unavailable token.")
            self.token_bytes.append(self.token_bytes[left] + self.token_bytes[right])

    @property
    def vocab_size(self) -> int:
        return len(self.token_bytes)

    @classmethod
    def train(cls, texts, vocab_size: int = 1024, min_frequency: int = 2, max_chars: int = 1_000_000):
        if vocab_size < BASE_VOCAB_SIZE:
            raise ValueError(f"vocab_size must be at least {BASE_VOCAB_SIZE}.")
        if min_frequency < 1 or max_chars < 1:
            raise ValueError("min_frequency and max_chars must be positive.")
        # Train over byte-level pre-tokenized pieces. This retains arbitrary UTF-8
        # coverage while making pair counting practical on laptop-sized corpora.
        pieces = Counter()
        byte_count = 0
        for text in texts:
            for piece in re.findall(r"\s+|[^\s]+", str(text)):
                encoded = piece.encode("utf-8", errors="replace")
                if byte_count + len(encoded) > max_chars:
                    encoded = encoded[:max_chars - byte_count]
                if encoded:
                    pieces[tuple(encoded)] += 1
                    byte_count += len(encoded)
                if byte_count >= max_chars:
                    break
            if byte_count >= max_chars:
                break
        if not pieces:
            raise ValueError("Cannot train tokenizer on an empty corpus.")
        sequences = pieces
        merges: list[tuple[int, int]] = []
        next_id = BASE_VOCAB_SIZE
        while next_id < vocab_size:
            counts = Counter()
            for sequence, frequency in sequences.items():
                for pair in zip(sequence, sequence[1:]):
                    counts[pair] += frequency
            if not counts:
                break
            pair, frequency = max(counts.items(), key=lambda item: (item[1], -item[0][0], -item[0][1]))
            if frequency < min_frequency:
                break
            merges.append(pair)
            updated = Counter()
            for sequence, frequency in sequences.items():
                merged = []
                index = 0
                while index < len(sequence):
                    if index + 1 < len(sequence) and (sequence[index], sequence[index + 1]) == pair:
                        merged.append(next_id)
                        index += 2
                    else:
                        merged.append(sequence[index])
                        index += 1
                updated[tuple(merged)] += frequency
            sequences = updated
            next_id += 1
        return cls(merges)

    def encode(self, text: str, add_bos: bool = False, add_eos: bool = False) -> list[int]:
        sequence = list(str(text).encode("utf-8", errors="replace"))
        if len(sequence) > 1 and self.merges:
            # Keep a linked list of live token positions and process candidate
            # merges in the same (rank, leftmost position) order as the simple
            # implementation. This avoids rescanning the full byte sequence
            # after every merge, which made long-corpus preparation quadratic.
            size = len(sequence)
            previous = [index - 1 for index in range(size)]
            following = [index + 1 for index in range(size)]
            following[-1] = -1
            alive = bytearray(b"\x01") * size
            candidates: list[tuple[int, int, int, int]] = []

            def add_candidate(left_index: int):
                right_index = following[left_index]
                if right_index < 0:
                    return
                left_token, right_token = sequence[left_index], sequence[right_index]
                rank = self.merge_ranks.get((left_token, right_token))
                if rank is not None:
                    heapq.heappush(candidates, (rank, left_index, left_token, right_token))

            for index in range(size - 1):
                add_candidate(index)

            while candidates:
                rank, left_index, old_left, old_right = heapq.heappop(candidates)
                right_index = following[left_index]
                if (not alive[left_index] or right_index < 0 or not alive[right_index]
                        or sequence[left_index] != old_left or sequence[right_index] != old_right):
                    continue
                sequence[left_index] = BASE_VOCAB_SIZE + rank
                alive[right_index] = 0
                next_index = following[right_index]
                following[left_index] = next_index
                if next_index >= 0:
                    previous[next_index] = left_index
                left_neighbor = previous[left_index]
                if left_neighbor >= 0:
                    add_candidate(left_neighbor)
                add_candidate(left_index)

            merged_sequence = []
            index = 0
            while index >= 0:
                if alive[index]:
                    merged_sequence.append(sequence[index])
                index = following[index]
            sequence = merged_sequence
        if add_bos:
            sequence.insert(0, BOS_ID)
        if add_eos:
            sequence.append(EOS_ID)
        return sequence

    def decode(self, ids, skip_special_tokens: bool = True) -> str:
        output = bytearray()
        for token_id in ids:
            token_id = int(token_id)
            if token_id in (PAD_ID, BOS_ID, EOS_ID, UNK_ID):
                if not skip_special_tokens:
                    labels = {PAD_ID: "<pad>", BOS_ID: "<bos>", EOS_ID: "<eos>", UNK_ID: "<unk>"}
                    output.extend(labels[token_id].encode())
                continue
            if token_id < 0 or token_id >= self.vocab_size or self.token_bytes[token_id] is None:
                if not skip_special_tokens:
                    output.extend(b"<unk>")
                continue
            output.extend(self.token_bytes[token_id])
        return output.decode("utf-8", errors="replace")

    def save(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")

    def to_dict(self):
        return {"format": "rama-byte-bpe-v1", "base_vocab_size": BASE_VOCAB_SIZE,
                "special_tokens": {"pad": PAD_ID, "bos": BOS_ID, "eos": EOS_ID, "unk": UNK_ID},
                "merges": self.merges, "vocab_size": self.vocab_size}

    @classmethod
    def load(cls, path: str | Path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data):
        if data.get("format") != "rama-byte-bpe-v1":
            raise ValueError("Unsupported tokenizer format.")
        tokenizer = cls([tuple(map(int, pair)) for pair in data["merges"]])
        if tokenizer.vocab_size != data.get("vocab_size"):
            raise ValueError("Tokenizer vocabulary size does not match its merge table.")
        return tokenizer
