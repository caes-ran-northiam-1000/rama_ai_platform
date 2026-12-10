# Upgrading to Atlas 9

1. Atlas 9 reads all existing `atlas.*` storage keys unchanged — no migration needed.
2. New state lives under `atlas.a9` and is created with defaults on first run.
3. To carry data between browsers, use **Admin → Data → Export workspace JSON**, then import in the target browser.
4. Nothing is deleted during upgrade.
