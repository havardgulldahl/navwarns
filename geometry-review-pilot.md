# Pilot plan: a review queue for navigational warning geometries

**Status:** Proposed. The pilot runs offline. Model suggestions are never published directly to the map.

## What we want to learn

Can a model help a reviewer find and correct warnings where the coordinates are readable but their meaning is unclear? Start with two decisions: **line versus area**, and **one area versus several**. Keep [the existing parser](scripts/parser.py) as the baseline and as the authority for converting coordinates. Rig lists, lighthouse issues, place-name geocoding, and guessing missing coordinates are out of scope.

For example, a warning says “AREA ONE” followed by four positions, then “AREA TWO” followed by four more. The map shows a single line through all eight. A useful suggestion is “two polygons: positions 1–4 and 5–8,” citing the two headings. By contrast, “cable laid from A via B to C” supports keeping the line. A coastline boundary that cannot be reconstructed from the text calls for **insufficient evidence**, not a straight closing edge.

## Implementation sequence

1. **Freeze a baseline and make a benchmark.** Snapshot the workbook export and record the parser revision. Inspect lines inside geometry collections as well as top-level lines. Sample a few hundred warnings, including correct routes, single polygons, separate sites, multi-area warnings, and correctly unmapped notices. Have reviewers label the intended geometry, vertex groups, and supporting text *before* showing them a model suggestion. Keep duplicates and reissues in the same split; reserve a later period for the final test. Have a second reviewer check disputed cases rather than forcing a label.
2. **Generate proposals offline.** Start with an existing model, without fine-tuning. Give it the English warning, the current interpretation, and numbered coordinate candidates tied to spans in the original text. Ask it to return `keep`, `change`, or `abstain`; for a change, require a geometry type, ordered groups of candidate IDs, and a verbatim evidence span. Never ask it to generate latitude or longitude. Use an approved environment for the source text.
3. **Validate and queue.** Build proposed shapes deterministically from the cited candidates. Reject unknown IDs, unsupported types, unusable rings, or evidence that is not in the source. Flag omitted positions for reviewer attention. Do not silently repair a bad proposal. Show likely corrections first, but retain abstentions and sample unflagged warnings so missed errors can be measured.
4. **Review side by side.** Show the original English text with numbered positions, the current map shape, the proposed shape, and the evidence. Let the reviewer **accept**, **edit**, **keep the original**, or mark **unclear from the text**. Save the final groups and reason separately from the model suggestion. An acceptance records a decision; publishing an approved correction is a separate, explicit action. Do not modify the source warning.

### Minimum record per queue item

| Record | Contents |
|---|---|
| Source and baseline | Stable source/row reference, text hash, parser revision, original geometry, numbered coordinate spans |
| Proposal | Model and prompt versions, decision, proposed types and vertex groups, quoted evidence, validation result |
| Human decision | Review outcome, final types and groups if known, reason, review date |

## Decide whether to continue

On the held-out warnings, compare **parser alone** with **parser plus review queue**. Count extra correct mappings, false areas, and incorrect joins between separate areas. Measure the share of flagged items that yield a real correction, missed errors in the unflagged sample, and reviewer minutes per accepted correction. Report counts alongside rates; do not treat fewer null geometries as success.

Agree on an acceptable false-area rate and review budget **before opening the held-out results**. Keep the queue if it finds useful corrections within that budget without increasing false areas. If reviewers repeatedly accept a simple, deterministic pattern, prefer a tested parser rule. Consider fine-tuning only for recurring semantic distinctions that reviewers can label consistently. Any future automatic publication needs a separate decision and evidence for the **specific case** to be automated; a successful review pilot does not enable it.
