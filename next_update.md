# TaskPilot AI roadmap

**Next up — 08 · AI evaluation and observability**

Start with 08, then work through 01-07, 09, and 10. Extend evaluation coverage as each workflow ships. Check each task as it passes review. Check the final **Verified** box only after running the scenario through the app and recording the date, commit, test results, and any remaining limitations in the verification log. Reopen the box if a regression breaks the scenario.

## 08 · AI evaluation and observability

Start with the existing Quick Capture, assistant routing, and application email workflows. Use this baseline to measure changes from later features.

- [ ] Add LangSmith or Langfuse tracing for graph nodes, retrieval, model calls, retries, and provider fallbacks. Redact sensitive data.
- [ ] Build labeled regression datasets for task extraction, intent routing, and application email grounding.
- [ ] Measure extraction precision and recall, intent accuracy, and unsupported claim rate in application emails.
- [ ] Dashboard p50/p95 latency, tokens per request, cost per workflow, approval rate, and provider failure rate.
- [ ] Establish baselines and regression thresholds. Record the dataset, model, and prompt versions for each run.
- [ ] **Verified** — Run the same dataset twice, inspect a failed trace, and confirm that a deliberately introduced regression triggers the expected check.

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
