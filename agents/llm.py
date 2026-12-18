import os
from typing import Optional, Type

from dotenv import load_dotenv
from pydantic import BaseModel

load_dotenv()

_llm = None


def get_llm():
    """Shared chat model (Groq · GPT-OSS 120B by default)."""
    global _llm
    if _llm is None:
        from langchain_groq import ChatGroq

        _llm = ChatGroq(model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"), temperature=0.2)
    return _llm


def set_llm(llm) -> None:
    """Swap the model (used by tests and by the evaluation script)."""
    global _llm
    _llm = llm


def structured(schema: Type[BaseModel], llm: Optional[object] = None):
    """LLM that must answer with `schema` (validated by Pydantic), retried on parse errors."""
    model = llm or get_llm()
    return model.with_structured_output(schema).with_retry(stop_after_attempt=3)
