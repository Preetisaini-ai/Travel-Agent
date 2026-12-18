"""Offline fake LLM so the graph can be tested without API keys."""
from langchain_core.messages import AIMessage


class _Structured:
    def __init__(self, parent, schema):
        self.parent, self.schema = parent, schema

    def with_retry(self, **_):
        return self

    def invoke(self, _messages):
        queue = self.parent.responses[self.schema.__name__]
        return queue.pop(0) if len(queue) > 1 else queue[0]


class FakeLLM:
    def __init__(self, responses: dict):
        self.responses = responses  # {schema_name: [obj, obj, ...]}
        self.text_calls = 0

    def with_structured_output(self, schema):
        return _Structured(self, schema)

    def invoke(self, _prompt):
        self.text_calls += 1
        return AIMessage(content="A lovely trip overview.")
