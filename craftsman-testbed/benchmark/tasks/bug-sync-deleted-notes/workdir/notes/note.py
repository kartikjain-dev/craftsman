from dataclasses import dataclass


@dataclass(frozen=True)
class Note:
    id: str
    text: str
    updated_at: int
    revision: int = 0  # of the store that holds this copy, when it last changed there
