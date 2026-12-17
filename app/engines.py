"""Shared bits for the AI video engines (Higgsfield, Google Flow/Veo)."""


class OutOfCredits(Exception):
    """An engine refused work because the account balance / quota is exhausted."""


class EngineError(Exception):
    pass


ASPECT = {"short": "9:16", "long": "16:9"}
