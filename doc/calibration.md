# Calibrate confidence for your catalog

The built-in confidence parameters were fitted on [200 synthetic requests](../skill_router/data/synthetic.json) that a model wrote from the built-in skills, following the prompt in step 1. Calibration fits them on your catalog instead, so the Shortlist bars of 0.7 (Assist) and 0.3 (Replace) mean more for your skills. The bundled `confidence.json` holds separate entries for Versions without example requests (`minilm`, `e5`, `lexical`) and with them (`minilm+examples`, `e5+examples`). A calibration from this command has no `+examples` entries, so its model entry applies to every Version.

The Host model writes the training requests. The router never logs or uses real user requests.

## Steps

1. Print the prompt. It lists your eligible skills by name and description.

   ```console
   skill-router calibrate --prompt --count 80
   ```

2. Give the prompt to the Host model. It replies with a JSON array of labeled synthetic requests. Save it as `cases.json`.

   ```json
   [
     {"query": "Run a load test on the staging site", "required": ["load-test"]},
     {"query": "Summarize this paragraph", "required": []}
   ]
   ```

   Each `required` entry is a skill name. Supply 20 to 500 requests with unique queries.

3. Fit and check.

   ```console
   skill-router calibrate cases.json
   ```

   The router fits on 80% of the requests and scores the other 20%. The same request always lands on the same side, so a rerun reports the same held-out set. The output shows:

   - `ece` and `brier`: how close confidence is to the real outcome, on held-out requests. Lower is better.
   - `shortlist_recall`: the share of required skills that each Role's Shortlist would show.
   - `empty_on_none`: the share of no-skill requests where the Assist Shortlist stays empty.
   - `preview`: a settings change that stores the fitted `calibration`.

4. Save it. The fit is not stored until you apply the preview. Replace `OP` with the operation ID in `preview`.

   ```console
   skill-router review apply OP
   ```

Calibration is per model. If you change `model`, run it again. A held-out set of 20% of 80 requests is small, so treat the numbers as a rough check. See [benchmark results](benchmark.md) for measured numbers on the built-in cases.
