---
name: exocortex
description: Search and retrieve durable engineering knowledge, past architectures, repeated patterns, commands, debugging history, and proven workflows from the Exocortex long-term memory system via MCP.
---

# Exocortex Engineering Memory

Use the configured Exocortex MCP server as a durable, grounded neocortex for engineering workflows, past decisions, architecture context, and debugging patterns.

## Available MCP Tools (17)

### Retrieval & Workflows
- `brain_search(query, space_id, project_id, repository_id, limit, answer_mode, include_candidates, user_id)`: Hybrid graph, full-text, and vector search returning source-grounded results (`answer_mode`: `"conservative"` or `"exploration"`, `limit`: 1–50).
- `brain_get(note_id, user_id)`: Retrieve a full canonical Markdown note with claims and evidence spans (enforces `space_id` isolation).
- `brain_list_by_date(start_on, end_on, space_id, limit, offset, user_id)`: Chronological timeline using `YYYY-MM-DD` bounds over `source_reference.occurred_on` (`limit`: 1–250).
- `brain_list_by_label(labels, space_id, match_all, limit, offset, user_id)`: Query notes linked by canonical taxonomy labels (e.g., `["topic:gcp", "technology:python"]`, `limit`: 1–100, paginated).
- `brain_recommend_workflow(task, space_id, limit, user_id)`: Recommend active verified procedures relevant to a task (`limit`: 1–25). Note: updates usage count.
- `brain_get_workflow(workflow_id, user_id)`: Retrieve full steps, validation gates, and evidence notes for an active workflow.

### Memory Capture, Ingestion & Feedback
- `brain_remember(content, title, space_id, user_id)`: Explicitly capture and sanitize a durable fact, pattern, or decision (max 200,000 chars).
- `brain_ingest_session(transcript_jsonl, conversation_id, space_id, user_id)`: Ingest session JSONL over MCP without filesystem mounts (max 2 MB).
- `brain_record_feedback(workflow_id, outcome, notes)`: Update workflow confidence (`outcome`: `approved`, `rejected`, `executed_success`, `failed`).
- `brain_record_search_feedback(query, note_ids, relevance, reason, space_id, tags)`: Record search relevance feedback (`relevance`: `relevant`, `partially_relevant`, `irrelevant`).

### Spaces, Intents & Operations
- `brain_list_spaces(user_id)`: List knowledge spaces accessible to the user.
- `brain_create_space(name, owner, space_type, description)`: Create a new knowledge space (refuses overwriting existing spaces).
- `brain_register_intent(title, goal_description, target_event_timestamp, decision_horizon_hours, eval_tool_target, eval_params, space_id, user_id)`: Register a proactive conditional intent.
- `brain_get_intent(intent_id, user_id)`: Retrieve a proactive intent respecting `space_id` isolation.
- `brain_update_intent_status(intent_id, status, context_data, user_id)`: Update a proactive intent status respecting `space_id` isolation.
- `brain_learning_status()`: Return non-sensitive learning cycle progress and active workflow count.
- `brain_health()`: Return non-sensitive health for Vault, LLM gateway, embedding gateway, and Neo4j.

## Usage Guidelines

1. **Before Repeating Complex Tasks**: Call `brain_recommend_workflow(task=...)` first. Follow workflows with confidence ≥ 0.80 automatically; propose 0.50–0.79 for confirmation.
2. **When Answering Architecture / Prior Work Questions**: Call `brain_search(query=...)` in default `conservative` mode; treat `context_only` results as context rather than proof of execution.
3. **Explicit Memory Capture**: Only call `brain_remember` for durable knowledge explicitly requested by the user.
4. **Citation**: Always cite note paths/IDs and evidence references returned by Exocortex.
