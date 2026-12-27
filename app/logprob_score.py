"""First-token digit probabilities of a chat model as a numeric score.

The same "read, don't generate" idea as the System One decision models, but
applied to plain chat models: the prompt asks the model to answer with a label
index, the request generates one token, and the probability-weighted label
index is the score. No reply text to parse, no decision fine-tune required,
and any model already warm on a backend can serve it (model-router's
warm-scorer alias exists for exactly this).
"""


def digit_score(token: str) -> int | None:
    """Map a stripped first token to a digit 0-9, or None if not a digit.

    ASCII only: a lone unicode digit passes str.isdigit() but not int().
    """
    token = token.strip()
    if len(token) == 1 and token in "0123456789":
        return int(token)
    return None
