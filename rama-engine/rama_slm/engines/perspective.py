class PerspectiveEngine:
    """Select retrieved material related to requested tags."""
    def select(self, requested_tags: list[str], retrieved: list[dict]) -> list[dict]:
        selected = []
        names = {name.casefold() for name in requested_tags}
        for doc in retrieved:
            text = (doc.get("text", "") + " " + doc.get("tags", "") + " " + doc.get("topic", "")).casefold()
            if not names or any(name in text for name in names) or doc.get("tags"):
                selected.append(doc)
        return selected or retrieved
