"""Seed one dispatchable V5 agent into the E2E backend's agent store.

Run by e2e/global-setup.ts before the server starts (or any time before
the first agent-runtime request — the runtime rehydrates persisted
supervisor records into the catalog at composition). Uses the real
SQLiteAgentStore/AgentSupervisor so the row shape is authoritative.

Usage: python make_agent_seed.py <data_root>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from rama_server.v5.agents.default_profiles import RESEARCHER  # noqa: E402
from rama_server.v5.agents.supervisor import (  # noqa: E402
    AgentSupervisor,
    SQLiteAgentStore,
)


def main() -> None:
    data_root = Path(sys.argv[1])
    store = SQLiteAgentStore(data_root / "v5_agents.sqlite3")
    try:
        sup = AgentSupervisor(store)
        try:
            sup.register("e2e-agent-1", RESEARCHER.profile_key)
            print(f"registered e2e-agent-1 -> {RESEARCHER.profile_key}")
        except Exception as exc:  # already registered is fine
            print(f"agent already present or skipped: {exc}")
    finally:
        store.close()


if __name__ == "__main__":
    main()
