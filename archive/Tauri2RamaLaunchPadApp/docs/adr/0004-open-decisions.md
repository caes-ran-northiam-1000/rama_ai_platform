# ADR 0004: Resolved open decisions (design plan §22)

| # | Question | Decision |
|---|---|---|
| 1 | Port vs sidecar | Full Rust port (ADR 0001). |
| 2 | Minimum OS | macOS first. Linux (systemd) in Phase 4, Windows in Phase 5. |
| 3 | Registry source | Rama apps bundled in `apps.toml`. User overlay (`apps.json`) supported from day one. |
| 4 | Quit default | `leave_running` (matches 3.x). |
| 5 | Telemetry | None. The `telemetry` setting exists, is off, and is not wired to anything. |
| 6 | Distribution | Direct download (signed, notarized DMG from GitHub Releases) first. Homebrew cask later. |
| 7 | Brand | "Rama Launchpad" for the Tauri app. Bundle id `com.rama.launchpad`. |

The license is not chosen. `LICENSE` is a placeholder and must be replaced before publishing.
