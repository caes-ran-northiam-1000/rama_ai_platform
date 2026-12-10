"""Record loader for various file formats."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Dict
import json

try:
    import pandas as pd
except ImportError:
    pd = None


class RecordLoader:
    """Load and save records from various file formats."""

    SUPPORTED_FORMATS = {
        ".csv": "CSV",
        ".tsv": "TSV",
        ".jsonl": "JSONL",
        ".json": "JSON",
        ".parquet": "Parquet",
        ".xlsx": "Excel",
        ".xls": "Excel (legacy)",
    }

    @classmethod
    def load(cls, path: Path | str) -> List[Dict[str, Any]]:
        """Load records from a file."""
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")

        suffix = path.suffix.lower()

        if suffix == ".csv":
            return cls._load_csv(path)
        elif suffix == ".tsv":
            return cls._load_tsv(path)
        elif suffix == ".jsonl":
            return cls._load_jsonl(path)
        elif suffix == ".json":
            return cls._load_json(path)
        elif suffix == ".parquet":
            return cls._load_parquet(path)
        elif suffix in (".xlsx", ".xls"):
            return cls._load_excel(path)
        else:
            raise ValueError(f"Unsupported file format: {suffix}")

    @classmethod
    def _load_csv(cls, path: Path) -> List[Dict[str, Any]]:
        if pd is None:
            raise ImportError("pandas is required for CSV files")
        df = pd.read_csv(path)
        return df.to_dict(orient="records")

    @classmethod
    def _load_tsv(cls, path: Path) -> List[Dict[str, Any]]:
        if pd is None:
            raise ImportError("pandas is required for TSV files")
        df = pd.read_csv(path, sep="\t")
        return df.to_dict(orient="records")

    @classmethod
    def _load_jsonl(cls, path: Path) -> List[Dict[str, Any]]:
        records = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
        return records

    @classmethod
    def _load_json(cls, path: Path) -> List[Dict[str, Any]]:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        elif isinstance(data, dict):
            return [data]
        else:
            raise ValueError("JSON file must contain a list or dict")

    @classmethod
    def _load_parquet(cls, path: Path) -> List[Dict[str, Any]]:
        if pd is None:
            raise ImportError("pandas and pyarrow are required for Parquet files")
        df = pd.read_parquet(path)
        return df.to_dict(orient="records")

    @classmethod
    def _load_excel(cls, path: Path) -> List[Dict[str, Any]]:
        if pd is None:
            raise ImportError("pandas and openpyxl are required for Excel files")
        df = pd.read_excel(path)
        return df.to_dict(orient="records")

    @classmethod
    def save(cls, path: Path | str, records: List[Dict[str, Any]]) -> None:
        """Save records to a file."""
        path = Path(path)
        suffix = path.suffix.lower()

        if suffix == ".csv":
            cls._save_csv(path, records)
        elif suffix == ".tsv":
            cls._save_tsv(path, records)
        elif suffix == ".jsonl":
            cls._save_jsonl(path, records)
        elif suffix == ".json":
            cls._save_json(path, records)
        elif suffix == ".parquet":
            cls._save_parquet(path, records)
        elif suffix in (".xlsx", ".xls"):
            cls._save_excel(path, records)
        else:
            raise ValueError(f"Unsupported file format: {suffix}")

    @classmethod
    def _save_csv(cls, path: Path, records: List[Dict[str, Any]]) -> None:
        if pd is None:
            raise ImportError("pandas is required for CSV files")
        df = pd.DataFrame(records)
        df.to_csv(path, index=False)

    @classmethod
    def _save_tsv(cls, path: Path, records: List[Dict[str, Any]]) -> None:
        if pd is None:
            raise ImportError("pandas is required for TSV files")
        df = pd.DataFrame(records)
        df.to_csv(path, sep="\t", index=False)

    @classmethod
    def _save_jsonl(cls, path: Path, records: List[Dict[str, Any]]) -> None:
        with open(path, "w", encoding="utf-8") as f:
            for record in records:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    @classmethod
    def _save_json(cls, path: Path, records: List[Dict[str, Any]]) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, ensure_ascii=False, indent=2)

    @classmethod
    def _save_parquet(cls, path: Path, records: List[Dict[str, Any]]) -> None:
        if pd is None:
            raise ImportError("pandas and pyarrow are required for Parquet files")
        df = pd.DataFrame(records)
        df.to_parquet(path, index=False)

    @classmethod
    def _save_excel(cls, path: Path, records: List[Dict[str, Any]]) -> None:
        if pd is None:
            raise ImportError("pandas and openpyxl are required for Excel files")
        df = pd.DataFrame(records)
        df.to_excel(path, index=False)
