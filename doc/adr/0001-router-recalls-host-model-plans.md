---
status: accepted
---

# The router recalls and ranks; the Host model plans

The router returns a Recall: eligible Versions ranked by relevance, each with its Effect and a calibrated confidence. It no longer selects skills, orders Steps or interprets constraints such as "report only" or "skip the PDF". The Host model reads the user's own words, writes the Plan and registers it through MCP; revisions name Step ids explicitly. We removed every hard-coded language rule (bilingual cue tables, action regexes, read-only and negation vocabularies, topic phrases, the `qa`/`qa-only` special case, phrase-position ordering) and chose not to add a local LLM, because those rules only covered a fixed vocabulary and accounted for most generalization failures, while the Host model already understands negation and order.

## Considered Options

- Keep local hard exclusion with the vocabularies moved to editable data files: safe but kept the same misses.
- Detect constraints with a local NLI model or a local LLM: generalizes, but adds a model, an install step and latency to every prompt.

## Consequences

- The router no longer guarantees locally that a Modifying Version is withheld from a read-only task. It labels the Effect and relies on the Host model to comply, which is measured by periodic live host checks rather than by the offline gate.
- Lexical matching loses the automatic Chinese aliases that topic phrases provided; cross-lingual recall depends on multilingual embeddings, and Chinese, Japanese and Korean text is indexed as overlapping two-character segments.
- Jev remains only as an optional External rerank; its `minimal` privacy level, which depended on the fixed vocabulary, is removed.
