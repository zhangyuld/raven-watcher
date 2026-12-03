"""Question-specific corrections shared by diagnostics and conversation recall."""


def mark_rank(action: str | None) -> int:
    """Order eligible results by preference, normal rank, then demotion."""
    return 0 if action == 'prefer' else 2 if action == 'demote' else 1


def retrieval_marks(storage, domain: str, owner: str, question: str) -> dict[str, str]:
    """Read corrections for one persona and exact trimmed question."""
    items = storage.document(f'{domain}_retrieval_marks', {}).get('items', [])
    return {item['item_id']: item['action'] for item in items if item['persona_id'] == owner and item['question'] == question.strip()}
