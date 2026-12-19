# Verification-Gate - Agent Instructions

## Graph-First Workflow (Graphify Integration)

This project has a persistent knowledge graph at `graphify-out/`. **Always check the graph before exploring the repository.**

### Rule A — Graph First, Broad Repository Reading Second
Before performing broad repository exploration:
1. Check whether `graphify-out/graph.json` exists.
2. Check whether the graph is reasonably current (compare `git rev-parse HEAD` with the commit in `GRAPH_REPORT.md`).
3. Use the graph to identify relevant components and files.
4. Read only the source files necessary for the current task.

**Do not** immediately use unrestricted `find`, `grep`, `rg`, or recursive file-reading commands when a useful graph already exists.

### Rule B — Use Scoped Graph Queries
Prefer targeted graph queries over reading entire reports:
```bash
graphify query "How are verification stages connected?" --budget 1200
graphify explain "VerificationEngine"
graphify path "VerificationEngine" "EvidenceStore"
graphify god-nodes --top 10
graphify def "VerificationEngine"
graphify callers "EvidenceStore" --depth 2
```

Use actual concepts and paths relevant to the task. Keep graph-query budgets small and targeted. Increase only when returned context is insufficient.

**Do not** dump the entire graph JSON into context. **Do not** repeatedly read the entire architecture report when a targeted graph query can answer the question.

### Rule C — Read Source Files Selectively
After querying the graph:
- Identify the likely relevant files.
- Open only those files.
- Inspect the necessary sections.
- Verify important assumptions against the actual source.
- Read related tests only when useful.
- Expand exploration only when evidence shows the initial graph context was insufficient.

The graph is an architectural map, not the final authority. Source code, tests, and actual runtime behaviour remain the source of truth.

### Rule D — Avoid Redundant Exploration by Multiple Agents
When using subagents:
- The main agent should understand the task and obtain the initial architectural context.
- Assign each subagent a clearly defined component or subsystem.
- Include relevant graph-query results and file paths in its assignment.
- Have each subagent query its own specific area rather than reading the whole architecture report again.
- Do not let multiple agents independently scan the entire repository.
- Do not let agents perform the same broad discovery work.
- Share verified discoveries and relevant file references across the agent team.

### Rule E — Handle Missing or Stale Graphs Intelligently
If the graph is absent:
- Initialize it once using the local code-only workflow:
  ```bash
  GRAPHIFY_BACKEND=none graphify extract . --code-only
  GRAPHIFY_BACKEND=none graphify cluster-only . --no-viz --no-label
  ```

If the graph is outdated:
- Run the incremental update:
  ```bash
  graphify update .
  ```
- Avoid a full rebuild unless necessary.
- Do not discard a working graph because of a minor modification.

If a query produces incomplete results:
- Narrow the question.
- Query the affected component or path.
- Inspect the corresponding source files.

Do not assume that a missing relationship proves that no relationship exists.

### Rule F — Prevent Unnecessary Context Consumption
Do not:
- Read hundreds of files to rediscover information already available in the graph.
- Give every subagent the entire GRAPH_REPORT.md.
- Copy the entire graph JSON into prompts.
- Repeat the same architectural discovery after context compaction.
- Re-run full extraction after each small code change.
- Generate unnecessary summaries of every source file.

Prefer compact, task-specific architectural context.

## Incremental Graph Maintenance
After substantial implementation work, merging significant changes, or pulling upstream changes:
```bash
graphify update .
```

Wait until the implementation wave has finished, then update once. Do not run an update while several agents are actively writing to the same project.

## Key Architectural Entry Points (from Graph)
- **VerificationEngine** (src/verification_gate/engine.py) - Core validation engine, 59 edges
- **Env** (src/verification_gate/env.py) - Environment configuration, 82 edges
- **EvidenceStore** (src/verification_gate/store.py) - Evidence storage, 72 edges
- **TaskStore** (src/verification_gate/store.py) - Task management, 34 edges
- **Validators** (src/verification_gate/validators/) - Release, Git, HTTP, File validators
- **Probe** (bin/verification-gate-hook) - CLI entry point

## Quick Commands
```bash
# Check graph status
ls -la graphify-out/

# Update graph after changes
graphify update .

# Query graph
graphify query "your architectural question" --budget 1200

# Find definition
graphify def "TypeOrFunction"

# Find callers
graphify callers "TypeOrFunction" --depth 2

# Shortest path between components
graphify path "FromComponent" "ToComponent"

# Explain a component
graphify explain "ComponentName"

# God nodes (architectural hubs)
graphify god-nodes --top 15
```
