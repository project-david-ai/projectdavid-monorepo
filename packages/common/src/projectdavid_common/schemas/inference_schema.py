from pydantic import BaseModel, ConfigDict


class ProcessOutput(BaseModel):
    store_name: str
    status: str
    chunks_processed: int

    model_config = ConfigDict(from_attributes=True)
