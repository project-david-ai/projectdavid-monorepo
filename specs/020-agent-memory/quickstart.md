# Quickstart: Memory across sessions

## The proofs (seconds; no model, no network)

```bash
cd tests/invariants
python -m pytest test_memory.py                       # 39 passed
python mutation/run_kill_list.py --context memory     # 38 mutants
```

## Using it from the SDK

```python
from projectdavid import Entity, MemoryStatusEvent

client = Entity(api_key="...", base_url="...")

agent = client.assistants.create_assistant(
    name="helper",
    model="...",
    instructions="Help the user.",
    tools=[{"type": "memory"}],          # {"type": "memory", "scope": "account"} for your own agent
)

# One Thread for each conversation, naming the user of your app that it serves.
thread = client.threads.create_thread(end_user="customer-42")

# ...create a message and a Run as usual; the stream yields MemoryStatusEvent("saved", ...).

page = client.memories.list_memories(end_user="customer-42")
client.memories.delete_memory(page.data[0].id)
client.memories.delete_memories(end_user="customer-42")   # or delete_all=True
```
