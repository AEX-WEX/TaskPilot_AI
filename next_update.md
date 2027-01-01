# TaskPilot AI roadmap

**Next up — 08 · AI evaluation and observability**

Start with 08, then work through 01-07, 09, and 10. Extend evaluation coverage as each workflow ships. Check each task as it passes review. Check the final **Verified** box only after running the scenario through the app and recording the date, commit, test results, and any remaining limitations in the verification log. Reopen the box if a regression breaks the scenario.

## 08 · AI evaluation and observability

Start with the existing Quick Capture, assistant routing, and application email workflows. Use this baseline to measure changes from later features.

- [x] Add LangSmith or Langfuse tracing for graph nodes, retrieval, model calls, retries, and provider fallbacks. Redact sensitive data.
- [x] Build labeled regression datasets for task extraction, intent routing, and application email grounding.
- [x] Measure extraction precision and recall, intent accuracy, and unsupported numeric claim rate in application emails.
- [ ] Evaluate nonnumeric claims and whether quantities belong to the correct projects.
- [x] Verify generation, token and cost fields, observation scores and opt-in previews in Langfuse Cloud.
- [ ] Confirm the configured NVIDIA prototype estimate against the account billing plan.
- [x] Dashboard p50/p95 latency, tokens per request, cost per workflow, approval rate, and provider failure rate.
- [x] Establish baselines and regression thresholds. Record the dataset, model, and prompt versions for each run.
- [ ] **Verified** — Run the same dataset twice, inspect a failed trace, and confirm that a deliberately introduced regression triggers the expected check.

Run from the backend directory with `python evaluate_ai.py --nvidia`. The benchmark uses the single enabled NVIDIA configuration with cloud consent and synthetic data. Routing and validation are deterministic. Run without flags for the offline baseline or with `--simulate-regression` to exercise the failure check. The gate requires exact task titles, correct intents, matching numeric evidence after validation, and correct support checks. Raw model errors are reported separately.

Settings shows estimated API spend by workflow type using `AI_TOKEN_PRICES` in backend/.env. Unpriced calls are flagged. Approval rate covers recorded assistant decisions. Configure LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY, and LANGFUSE_SECRET_KEY for remote export.

On 2027-01-02 the live NVIDIA synthetic check returned 27 input and 21 output tokens, a zero prototype estimate and a model_success score of 1. A separate mock generation verified USD 0.00002 for 10 input and 5 output tokens at test rates of USD 1 and 2 per million.

In Tracing, clear the observation filter and open model.call. Preview shows future messages when LANGFUSE_CAPTURE_CONTENT=true in backend/.env after restart. This applies to all users and providers including local models. Common credentials and contact details are masked on a best-effort basis. Personal documents may still be exposed. Leave it false for metadata only. Disabling capture does not delete previously exported data.

Scores measure model_success per attempt, intent_confidence from routing rules, human_approved on resume, actions_completed_fraction and application_email_supported before fallback. These signals do not measure overall answer accuracy. Open the resumed human_approval observation to see the approval decision.

## 01 · Resume Intelligence Engine

- [ ] Extend the evaluation suite with resume fact preservation checks.

- [ ] Let the user choose a master resume and a job post from the document library and application workspace.
- [ ] Extract required and preferred qualifications. Match each to resume evidence and flag gaps.
- [ ] Use LangGraph to propose tailored bullets, verify claims and metrics against the source, and flag unresolved claims for human review. Limit revision attempts.
- [ ] Show original and proposed versions side by side. Allow individual edits, approvals, and rejections.
- [ ] Preserve headings, bullets, dates, links, margins, and spacing. Preview page breaks and flag layouts that require manual review.
- [ ] Save a new DOCX or PDF, generate a matching cover letter and email, and record which versions were sent for each role.
- [ ] **Verified** — Tailor a two-page resume to two different roles. Compare both exports visually with the original, check every number, and confirm the approved attachments in a mock Gmail send. Verify the master file is intact.

## 02 · Personal knowledge base and advanced RAG

- [ ] Add labeled retrieval queries and measure Recall@K before and after reranking.

- [ ] Import resumes, letters, project documents, papers, certificates, interview notes, technical notes, and GitHub documentation.
- [ ] Store searchable chunks with owner, source, version, and page or section references. Support updates and removal.
- [ ] Combine BM25 and dense retrieval with pgvector and reciprocal rank fusion. Evaluate cross-encoder reranking.
- [ ] Answer career and interview questions with source citations. Identify missing evidence explicitly.
- [ ] **Verified** — Ask which projects demonstrate latency optimization. Open the cited passages, remove a source, and repeat. Test an unsupported question and a second account for isolation.

## 03 · Gmail Intelligence Agent

- [ ] Request separate consent for reading Gmail. Allow users to scope, pause, and disconnect inbox processing.
- [ ] Match threads to applications. Recognize acknowledgements, interview invitations, rejections, recruiter enquiries, assignments, and offers.
- [ ] Suggest stage changes, preparation tasks, replies, and deadlines. Extract offer compensation and joining details for review.
- [ ] Suggest a follow-up after seven days without a reply. Suppress duplicates and cancel suggestions when a reply arrives.
- [ ] Require approval before changing records or sending messages.
- [ ] **Verified** — Replay sample threads twice, including an ambiguous company match. Confirm correct suggestions, no duplicates, and no changes or sends after rejection.

## 04 · Multi-agent orchestration

- [ ] Extend the existing LangGraph workflow with a supervisor and specialists for planning, careers, research, email, calendars, and knowledge retrieval.
- [ ] Define shared state, tool permissions, delegation rules, stopping conditions, and retry limits.
- [ ] Combine results into one reviewable plan. Checkpoint progress and resume approved actions safely.
- [ ] **Verified** — Request preparation for an interview next Friday. Confirm the plan uses the submitted resume and job description, identifies gaps, schedules study sessions, and generates mock questions. Interrupt and resume without duplicating tasks.

## 05 · Long-term AI memory

- [ ] Capture approved preferences for roles, companies, compensation, working hours, strengths, career goals, and email style.
- [ ] Let users opt into learning from task completion patterns. Record the source and date of each memory.
- [ ] Provide controls to inspect, edit, delete, and disable memories. Keep each user's memories isolated.
- [ ] **Verified** — Save a writing preference, draft an email in a new conversation, change the preference, then delete it. Confirm subsequent drafts follow the current settings.

## 06 · AI interview simulator

- [ ] Generate resume-based, role-specific, behavioral, system design, and FDE customer scenarios.
- [ ] Support text and voice sessions with adaptive follow-up questions.
- [ ] Score answers against a visible rubric with evidence from the response and concrete improvements.
- [ ] Track recurring weaknesses and generate a personalized revision plan.
- [ ] **Verified** — Complete a text session and a voice session for one role. Check that feedback cites actual answers and that a later session revisits a recorded weakness.

## 07 · Intelligent calendar and scheduling

- [ ] Connect Google Calendar with user consent and sync availability, meetings, and interview reminders.
- [ ] Extract scheduling preferences and task constraints. Use a constraint solver such as OR-Tools for time blocks, dependencies, deadlines, deep work, and workload limits.
- [ ] Preview conflicts, explain infeasible schedules, and propose rescheduling when meetings or deadlines change.
- [ ] Require approval for calendar writes and handle retries without duplicate events.
- [ ] **Verified** — Schedule a week containing overlapping meetings, a fixed interview, and an impossible deadline. Check time zones, working hours, conflict reporting, and the approved calendar changes.

## 09 · Model Context Protocol integrations

- [ ] Add an MCP client with server configuration, tool discovery, authentication, and per-tool permissions.
- [ ] Connect GitHub, Google Drive, Google Calendar, Notion, Slack, approved local folders, and Jira. Track each connector's test results in the log.
- [ ] Preview proposed external actions and require approval. Handle revoked credentials, unavailable tools, and repeated requests.
- [ ] **Verified** — Turn GitHub issues into a proposed priority list, approve selected tasks, and retry. Confirm each connector passes an authorized read and a denied-access check.

## 10 · Career analytics dashboard

- [ ] Track applications, recruiter responses, interviews, offers, rejections, and stage timestamps.
- [ ] Define conversion denominators and reporting periods. Show response rates, interview and offer conversion, and average response time.
- [ ] Compare application sources and resume versions. Surface requested skills and patterns in recorded rejection feedback.
- [ ] Show sample sizes and missing data. Use sufficient history to suggest where to focus effort and explain the evidence.
- [ ] **Verified** — Compare dashboard figures against a hand-calculated sample with pending applications, multiple interviews, and missing dates. Confirm filters and empty states work.

## Verification log

Add a row for each verification attempt. Record failed checks and the next fix alongside successful runs.

| Feature | Date | Commit | Scenario or test command | Result | Limitations or next fix |
| --- | --- | --- | --- | --- | --- |
| 08 · Offline baseline | 2027-01-02 | Local work after eb27664 | Run `python evaluate_ai.py` twice from backend, then with `--simulate-regression` | Both runs passed 23 cases. Injected error dropped intent accuracy to 90% and returned exit code 1. | Rules only. Three numeric claims checked. See NVIDIA and tracing runs below. |
| 08 NVIDIA | 2027-01-02 | Local work after eb27664 | python evaluate_ai.py --nvidia | Nemotron 3 Ultra matched 8/8 titles. One of four drafts required fallback, 0/3 final numeric claims unsupported. | Synthetic dataset 2d40633942c1, prompt 2682a6c895e9. |
| 08 Traces | 2027-01-02 | Local work after eb27664 | Local OTLP collector and router retry test | Inspected nested failure spans, retry and fallback flags, and exception redaction. | Remote credentials unavailable. |
