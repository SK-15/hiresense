# Run summary (offline (rules + deterministic policy, 0 LLM calls))

## B1_clear
- final status: **saved**; shortlist: ['P0258', 'P0261', 'P0251']; provisional: ['P0059', 'P0189', 'P0257', 'P0035', 'P0256']
- searches: ['search[initial]', 'search[widen]', 'search[reorder_rarest_first]', 'search[initial]', 'search[widen]']; stop: no new candidates in last loop; LLM calls: 0; wall time 2.28s; trace rows 30
- feedback: before ['P0252', 'P0261', 'P0251', 'P0258'] -> after ['P0258', 'P0261', 'P0251']; notes ['excluded P0252 (needs_more_depth)', 'weight project_depth +5 (renormalised)', 'pinned P0258']

## B2_vague
- final status: **saved**; shortlist: ['P0223', 'P0162', 'P0004', 'P0035', 'P0230']; provisional: ['P0059', 'P0068', 'P0109', 'P0189', 'P0135']
- searches: ['search[initial]']; stop: >= 5 candidates above threshold; LLM calls: 0; wall time 0.22s; trace rows 17
- clarification asked: clarify; answers given; parsed requirements: ['Java or Python', '>= 3 years', 'Bengaluru']

## B3_complex
- final status: **saved**; shortlist: ['P0133', 'P0263', 'P0265', 'P0264']; provisional: ['P0269', 'P0270']
- searches: ['search[initial]', 'search[widen]', 'search[reorder_rarest_first]']; stop: loop limit 3 reached; LLM calls: 0; wall time 0.77s; trace rows 19

## B4_hard
- final status: **saved**; shortlist: ['P0274', 'P0276']; provisional: ['P0275']
- searches: ['search[initial]', 'search[widen]', 'search[reorder_rarest_first]', 'search[initial]', 'search[widen]', 'search[reorder_rarest_first]']; stop: loop limit 3 reached; LLM calls: 0; wall time 6.68s; trace rows 36
- adaptation: [(1, 'widen'), (2, 'reorder_rarest_first'), (3, 'stop'), (1, 'widen'), (2, 'reorder_rarest_first'), (3, 'stop')]
- scenarios: strict qualified=1 vs relaxed qualified=2 (pulsar + ['kafka', 'rabbitmq']); adoption required explicit approval (['start', 'human:plan_approval', 'human:review', 'human:requirement_change', 'human:review'])

## B5_transferable
- final status: **saved**; shortlist: ['P0278', 'P0285', 'P0277', 'P0279']; provisional: ['P0281', 'P0282']
- searches: ['search[initial]', 'search[reorder_rarest_first]', 'search[widen]']; stop: loop limit 3 reached; LLM calls: 0; wall time 1.31s; trace rows 23
- assumptions surfaced in plan: ["'kafka or similar' interpreted as any of: kafka, pulsar, rabbitmq, kinesis, pubsub"]

## Failure recovery
```json
{
 "transient_tool_failure": {
  "failed_calls": 2,
  "recovered": 1,
  "final_status": "saved",
  "shortlist": [
   "P0252",
   "P0261",
   "P0251",
   "P0258"
  ]
 },
 "search_tool_down": {
  "final_status": "approved_nothing_to_save",
  "shortlist": [],
  "notes": [
   "search tool unavailable in loop 1: continuing with candidates found so far",
   "search tool unavailable in loop 2: continuing with candidates found so far"
  ]
 },
 "malformed_llm_output": {
  "llm_calls_attempted": 6,
  "final_status": "saved",
  "parse_source": "rules",
  "shortlist": [
   "P0252",
   "P0261",
   "P0251",
   "P0258"
  ]
 },
 "duplicate_requests": {
  "same_session_on_duplicate_start": true,
  "duplicate_resume_flagged": true,
  "graph_not_rerun": true,
  "shortlists_saved": 1
 }
}
```
