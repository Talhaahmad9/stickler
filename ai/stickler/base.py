from collections.abc import Mapping
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, StringConstraints

# Text that is not blank. It is kept exactly as written, never trimmed.
Text = Annotated[str, StringConstraints(pattern=r"\S")]


class Record(BaseModel):
    """A value that cannot change and has no unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    def model_copy(
        self, *, update: Mapping[str, Any] | None = None, deep: bool = False
    ) -> Self:
        # Pydantic's own copy skips the checks when it changes fields.
        if not update:
            return super().model_copy(deep=deep)
        return self.model_validate({**dict(self), **update})
