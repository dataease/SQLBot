
from typing import Optional
from pydantic import BaseModel
from enum import Enum

class LocalLoginSchema(BaseModel):
    account: str
    password: str
    
class CacheNamespace(Enum):
    AUTH_INFO = "sqlbot:auth"
    EMBEDDED_INFO = "sqlbot:embedded"
    def __str__(self):
        return self.value
class CacheName(Enum):
    USER_INFO = "user:info:v2"
    ASSISTANT_INFO = "assistant:info"
    ASSISTANT_DS = "assistant:ds"
    ASK_INFO = "ask:info"
    DS_ID_LIST = "ds:id:list"
    def __str__(self):
        return self.value
    
