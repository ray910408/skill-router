# Skill Router

Skill Router recalls and ranks the skill versions a coding agent may read for a task. The agent's own model decides which to use and in what order. It works beside, or in place of, the host agent's own skill discovery.

## Roles

**Role**:
How the router relates to the host's native discovery for a project and agent. Either Assist or Replace.
_Avoid_: mode, profile

**Assist**:
The Role in which the host keeps its native catalog visible and the router adds only a small, high-confidence Shortlist with resolved Versions and their Effects.
_Avoid_: hint mode, native mode

**Replace**:
The Role in which the host's native catalog is hidden from the model and the router's Shortlist is the model's only view of available skills.
_Avoid_: compact, takeover

**Native discovery**:
The host agent's own selection of skills from the names and descriptions it places in the model's context.
_Avoid_: native catalog (when meaning the selection behavior)

## Skills

**Version**:
One copy of a skill from one source. Several Versions can share a name and differ in instructions or permissions.
_Avoid_: copy, variant, duplicate

**Effect**:
Whether a Version can change the user's project: Read-only or Modifying. It is reviewed like a category, and an author's explicit declaration takes precedence.
_Avoid_: permission, side effect, policy

## Recall and plans

**Recall**:
The eligible Versions for a task, ranked by relevance, each with its Effect and a confidence. A Recall implies no order of execution.
_Avoid_: route, routing result, plan

**Shortlist**:
The part of a Recall shown to the Host model. Its size depends on the Role and on confidence.
_Avoid_: candidates, top-k, handoff

**Host model**:
The language model running the user's current Session in the host agent.
_Avoid_: host LLM, agent model

**Plan**:
An ordered list of Steps that the Host model writes from a Recall and registers with the router.
_Avoid_: route, schedule

**Step**:
One Version in a Plan, read only when the Host model starts that part of the task.
_Avoid_: stage, task

## Readiness

**Session**:
One conversation in a host agent, identified by the host's own session id.
_Avoid_: thread, chat, conversation

**Idle window**:
How long the router stays ready after the last activity of every Session it serves. It is set independently of any host's prompt cache lifetime.
_Avoid_: TTL, cache TTL

## Ranking

**External rerank**:
Optional scoring of a Recall by an external model, authorized per request. It changes the ranking only and never selects Versions.
_Avoid_: decision mode, hybrid, Jev routing
