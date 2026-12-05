from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Repository = Literal['Android-framework', 'iOS-framework', 'EspressoFramework']

class Execution(BaseModel):
    model_config = ConfigDict(extra='forbid')
    repository: Repository
    run_id: str = Field(pattern=r'^\d{1,20}$')
    environment: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,60}$')
    artifact_id: str = Field(pattern=r'^\d{1,20}$')
    passed: int = Field(ge=0, le=1000000)
    failed: int = Field(ge=0, le=1000000)
    skipped: int = Field(ge=0, le=1000000)
    total: int = Field(ge=1, le=1000000)
    report_files: int = Field(ge=1, le=10000)

    @model_validator(mode='after')
    def check_total(self):
        if self.total != self.passed + self.failed + self.skipped:
            raise ValueError('Counts must sum to total')
        return self
