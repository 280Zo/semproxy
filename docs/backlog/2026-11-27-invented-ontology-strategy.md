# Backlog: invented ontology as a second disguise strategy

Status: proposed, not scheduled. Recorded 2026-11-27.

## The idea

semproxy currently disguises a problem as an isomorphic problem in another real domain (the analogy strategy). The frontier model reasons about the target domain and never sees the source.

The second strategy has the local model build an original system of meaning instead. It coins words, and each word gets a concept of its own, described in English but not equivalent to any single English word. English describes the concepts; it does not decide where their boundaries fall. A one-to-one invented vocabulary would be a substitution cipher, which a frontier model would likely break, so the lexicon has to divide reality differently. For example, in place of "time" the lexicon might hold *aeth*: time as experienced through change. That concept overlaps "time" without matching it.

Concepts come in families with defined relations to one another. The strategy can go deeper in stages: start with invented concepts defined in English, and if the frontier model still recognizes the source, re-divide concepts further or define new words in terms of earlier invented words rather than English.

The strategy should be selectable per domain and comparable against the analogy strategy in the benchmarks.

## Why it is worth testing

- The analogy strategy brings the target domain's priors with it. Those priors can help (the frontier model knows how hydraulics behaves) or bias the answer (it reasons by hydraulics habit where the source differs). An invented ontology removes domain priors, so the model has to reason from the stated definitions and relations. Which of the two gives better answers is an open question, and it is the question this item would answer.
- Some source domains may have no good real-world analogue. An invented ontology can be built for any structure.
- The leak guard keeps working unchanged: source terms must still never appear, including in the English definitions.

## What would make it fail

- **Structure gives the source away.** Coined words hide vocabulary, not shape. If the family of concepts and their relations has the shape of a known domain, a frontier model can recognize the shape through any vocabulary. Re-dividing concepts so they do not line up one-to-one with source concepts is the main defense, and that is where most of the design effort goes.
- **Decoding gets harder.** The analogy map is term-to-term, so answers translate back mechanically. Concepts that split or merge source concepts need a many-to-many projection back to source terms, and the verifier needs that projection as well. This is the one real change to the map format. The proxy agent, the plugin, the loopback service and the turn flow stay as they are.
- **Reasoning quality may drop.** Frontier models reason best on familiar concepts. Reasoning from a glossary alone resembles working in a formal axiom system: perhaps less biased, perhaps less accurate. Deeper levels of obscurity likely trade accuracy for disguise, and that trade-off curve is what the experiment has to measure.
- **The local model may not manage it.** Inventing a coherent ontology with consistent definitions is hard for a 16 GB-class model. Generating the lexicon at curation time (as maps are curated now), with user review, keeps that work out of the per-turn path. The curator already sees both sides (an accepted limit in the main spec), so the confidentiality trade-off is the same as for maps.
- **Cost grows.** The frontier model needs the relevant part of the lexicon in context every turn. Definitions built from other invented words compound both token use and the chance of misreading.

## How it would fit the current design

- A domain gets a `strategy` field, `analogy` (default) or `ontology`, chosen at curation and changeable by the user.
- An ontology is stored like a map: versioned, append-only, curated with `/semproxy-curate` and reviewed with `/semproxy-review`. Each entry holds the coined word, its English description, its family and relations, and its projection onto source terms (a weighted many-to-many link instead of a single target term).
- The encoder writes target prose from the ontology instead of the target domain, and the reasoning prompt includes the glossary entries the turn uses. The decoder and verifier use the projection to map answers back.
- Depth is a setting: level 1 uses invented concepts with English definitions; level 2 re-divides concepts so none maps one-to-one; level 3 defines words with earlier invented words. Moving up a level is a user decision, made when re-identification tests show the current level leaks.

## Experiment

Run it as part of Benchmark v1, over the same fidelity cases, with both strategies on each case:

1. **Answer quality:** verdict accuracy against the known-correct expectations, as for the analogy strategy.
2. **Re-identification:** a separate frontier instance, given only what the reasoning model saw, is asked to name the source domain and its key terms. Score how often it succeeds. The analogy strategy needs this metric too, so it belongs in the benchmark harness either way.
3. **Cost:** tokens and latency per turn, lexicon size, and local-model errors (incoherent or contradictory definitions, failed projections).

Plot accuracy against re-identification rate for each strategy and depth level.

## Suggested order

1. Build the re-identification metric into the Benchmark v1 harness.
2. Write a small ontology by hand for two or three fidelity cases and run both strategies on them. This shows whether the frontier model sees through level 1 before any automation is built.
3. Only if that result is promising: map-format support for projections, curation-time generation, the `strategy` setting and depth levels.

Depends on: the OpenCode proxy agent (in progress) and the Benchmark v1 harness (todo e8bfda8b).
