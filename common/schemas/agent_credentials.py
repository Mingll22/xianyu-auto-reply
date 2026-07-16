from __future__ import annotations
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field

class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    api_key: str = Field(min_length=1, max_length=4096, repr=False)
    enabled: bool = True
class CredentialUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    api_key: str | None = Field(default=None, max_length=4096, repr=False)
    enabled: bool | None = None
class CredentialListItem(BaseModel):
    id:int; name:str; masked_key:str; enabled:bool; active:bool; credential_version:int
    last_test_status:str|None; last_test_at:datetime|None; last_success_at:datetime|None
class CredentialDetail(CredentialListItem):
    """Credential detail deliberately has no plaintext API key field."""
