# Architectural Design: GenAI Agentic Job-Search Assistant

This document outlines the architectural design and implementation plan for a multi-agent job-searching tool built using **Google Vertex AI Agent Builder** (formerly GenAI App Builder) and Google Cloud Platform (GCP). The tool is designed to run asynchronously, maintain shared stateful memory, and deliver personalized resumes and cover letters directly to you and your partner's respective Google Drives.

---

## System Architecture

The system consists of **Vertex AI Agents** (using Playbooks and Tools), a **Firestore** database representing the shared stateful memory, **Cloud Functions** acting as OpenAPI tools, and a simple **React Web Portal** (run on Cloud Run) for user review and configuration.

```mermaid
graph TD
    %% Users and Portal
    User["User (You & Partner)"] <--> Portal["React Web Portal (Cloud Run)"]
    Portal <--> Firestore[("Firestore Memory Store")]

    %% Orchestrator & Cron
    Cron["Cloud Scheduler (Cron)"] --> Orchestrator["Async Orchestrator (Cloud Run / Functions)"]
    Orchestrator --> AgentAPI["Vertex AI Agent API"]

    %% Vertex Agent Builder Box
    subgraph Vertex AI Agent Builder
        Interviewer["Interviewer Agent (Playbook)"]
        Searcher["Searcher Agent (Playbook)"]
        Eval["Eval Agent (Playbook)"]
        Writer["Writer Agent (Playbook)"]
    end

    %% State and Tooling Connections
    Interviewer <--> OpenAPI["OpenAPI Tools (Cloud Functions)"]
    Searcher <--> OpenAPI
    Eval <--> OpenAPI
    Writer <--> OpenAPI

    %% Tools to Services
    OpenAPI <--> Firestore
    OpenAPI --> GoogleSearch["Google Search Tool (Grounding)"]
    OpenAPI --> DriveAPI["Google Drive & Docs APIs"]

    %% Document Delivery
    DriveAPI --> RespectiveDrive["Respective Google Drive (You / Partner)"]

    style Vertex AI Agent Builder fill:#f9f,stroke:#333,stroke-width:2px
    style Firestore fill:#bbf,stroke:#333,stroke-width:2px
    style RespectiveDrive fill:#bfb,stroke:#333,stroke-width:2px
```

---

## 1. Stateful Memory Design (Firestore Schema)

To avoid naive prompts and keep state across agents and user sessions, we use a single Cloud Firestore database. It tracks two root collections: `applicants` (for user profiles) and `jobs` (for scraped, evaluated, and drafted jobs).

### `applicants` Collection

Each document holds the applicant's current state. This profile is built exclusively through conversation with the **Interviewer Agent** (no hallucinated initial fields).

```json
{
  "applicantId": "user_id_1", // e.g., google-uid or email
  "email": "user@example.com",
  "name": "Applicant Name",
  "industry": "Software Engineering", // or partner's industry
  "status": "interviewing_profile", // interviewing_profile | ready_for_search | idle
  "profile": {
    "interests": ["distributed systems", "developer tooling"],
    "skills": ["Python", "GCP", "Kubernetes"],
    "qualifications": ["B.S. Computer Science"],
    "workHistory": [
      {
        "role": "Software Engineer",
        "company": "Company A",
        "duration": "2023 - Present",
        "highlights": ["Designed microservices scaling to 10k QPS"]
      }
    ],
    "jobSearchGoals": "Seeking Senior IC roles with high autonomy",
    "locationCriteria": "Remote (US) or Hybrid San Francisco",
    "logistics": {
      "salaryExpectation": "$180,000 - $220,000",
      "visaSponsorshipRequired": false
    }
  },
  "rawTranscriptSummary": "Iterative summary of conversation details...",
  "updatedAt": "2026-06-05T20:20:12Z"
}
```

### `jobs` Collection

Tracks scraped jobs, their evaluation scores, user review actions, and links to generated documents.

```json
{
  "jobId": "unique_hash_of_url_or_id",
  "applicantId": "user_id_1",
  "url": "https://careers.example.com/jobs/123",
  "title": "Senior Systems Engineer",
  "company": "Example Tech",
  "location": "Remote",
  "description": "Full scraped job posting details...",
  "scrapedAt": "2026-06-05T20:20:12Z",
  "status": "pending_eval", // pending_eval | pending_user_review | approved | rejected | draft_created
  "evaluation": {
    "score": 85, // 0 - 100 rating
    "suitabilityReason": "Matches background in Kubernetes and GCP, aligns with remote expectations.",
    "concerns": "Salary not specified; company is early-stage.",
    "nutshellPitch": "A great opportunity to lead cloud infrastructure in a fast-growing series-A startup."
  },
  "deliverables": {
    "resumeDocUrl": "https://docs.google.com/document/d/...",
    "coverLetterDocUrl": "https://docs.google.com/document/d/..."
  },
  "userFeedback": {
    "commentary": "I like this, but I want to emphasize my Golang experience more in the resume.",
    "reviewedAt": "2026-06-06T09:00:00Z"
  }
}
```

---

## 2. Vertex AI Agent Builder & Playbook Design

In Vertex AI Agent Builder, you build agents using **Playbooks**. A playbook has a natural language instruction set, examples, and tools it can call.

### Agent 1: The Interviewer

* **Goal**: Converse with the user to build a structured profile.
* **Settings**: Grounded only in Firestore (no starting profile assumptions).
* **Tools**:
  * `GetApplicantProfile(applicantId)`
  * `UpdateApplicantProfile(applicantId, profileUpdates)`
* **Playbook Instruction Snippet**:
  > You are the Job Search Interviewer Agent. Your objective is to conversationally build a highly accurate profile of the applicant.
  > 1. Check if the user has an existing profile using `GetApplicantProfile`.
  > 2. If the profile is empty, do NOT assume or hallucinate any skills, jobs, or interests. Instead, introduce yourself and ask open-ended questions about their career goals, recent projects, and skills.
  > 3. Proceed iteratively. Ask 1-2 questions at a time. Do not overwhelm the user.
  > 4. When the user provides new information, invoke `UpdateApplicantProfile` to write it to state.
  > 5. Confirm to the user what you have saved.

### Agent 2: The Searcher

* **Goal**: Periodically runs to discover relevant roles using Google Search.
* **Settings**: Grounding with Google Search enabled.
* **Tools**:
  * `GetApplicantProfile(applicantId)`
  * `SaveFoundJob(applicantId, url, company, title, description)`
* **Playbook Instruction Snippet**:
  > You are the Job Searcher Agent. Your task is to find prospective job postings.
  > 1. Retrieve the applicant's profile using `GetApplicantProfile`.
  > 2. Formulate 3-5 distinct, targeted Google Search queries using key terms, industries, and locations from their profile.
  > 3. For each query, browse results, identify matching jobs, and scrape/extract the Job Title, Company, Description, and URL.
  > 4. Call `SaveFoundJob` for each prospective match. Do not duplicate URLs.

### Agent 3: The Eval Agent

* **Goal**: Review matches and write a "nutshell pitch".
* **Tools**:
  * `GetApplicantProfile(applicantId)`
  * `GetJobsForEvaluation(applicantId)`
  * `UpdateJobEvaluation(jobId, score, pitch, concerns)`
* **Playbook Instruction Snippet**:
  > You are the Job Evaluation Agent. 
  > 1. Fetch the applicant profile and the list of jobs with status `pending_eval` using `GetJobsForEvaluation`.
  > 2. For each job, evaluate it against the applicant's qualifications, preferred locations, and career goals.
  > 3. Calculate a suitability score (0-100).
  > 4. Write a concise, 3-sentence "nutshell pitch" explaining why the job is worth applying for or why it was skipped.
  > 5. Call `UpdateJobEvaluation` to record the rating, pitch, and change status to `pending_user_review`.

### Agent 4: The Writer

* **Goal**: Generate bespoke resumes and cover letters for approved jobs.
* **Tools**:
  * `GetApplicantProfile(applicantId)`
  * `GetJobDetails(jobId)`
  * `CreateGoogleDoc(applicantId, documentType, filename, contentHtml)`
  * `UpdateJobStatus(jobId, status)`
* **Playbook Instruction Snippet**:
  > You are the Professional Resume and Cover Letter Writer.
  > 1. Fetch the details of the approved job and the applicant's profile.
  > 2. Draft a tailored resume emphasizing experience relevant to the job description, strictly avoiding hallucinating credentials not in the applicant's profile.
  > 3. Draft a tailored cover letter explaining why the applicant is a great fit, referencing the "nutshell pitch" points.
  > 4. Call `CreateGoogleDoc` twice: once for the Resume and once for the Cover Letter.
  > 5. Set the job status to `draft_created` using `UpdateJobStatus`.

---

## 3. OpenAPI Tool Bridge (Cloud Functions / Cloud Run)

Vertex AI Agent Builder agents communicate with external APIs via **OpenAPI Tools**. You specify a schema (YAML or JSON) representing endpoints, and the agent calls them automatically when it needs to.

We will write a single REST API hosted on Google Cloud Functions or Cloud Run. The API exposes endpoints that interact with:

1. **Firestore** (Saving profiles, listing jobs).
2. **Google Drive & Docs APIs** (Writing document drafts).

### OpenAPI Specification (Fragment)

```yaml
openapi: 3.0.0
info:
  title: Job Seeker Assistant API
  version: 1.0.0
paths:
  /applicants/{applicantId}:
    get:
      summary: Retrieve applicant profile
      operationId: getApplicantProfile
      parameters:
        - name: applicantId
          in: path
          required: true
          schema:
            type: string
      responses:
        '200':
          description: Successful retrieval
  /jobs/save:
    post:
      summary: Save a discovered job
      operationId: saveFoundJob
      requestBody:
        required: true
        content:
          application/json:
            schema:
              type: object
              properties:
                applicantId: {type: string}
                url: {type: string}
                company: {type: string}
                title: {type: string}
                description: {type: string}
```

---

## 4. Google Drive & Docs API Integration

To write files to your respective Google Drives:

1. **OAuth Consent**: Since you are the entire user base (you and your partner), you can run a one-time OAuth authentication flow for both of your accounts to generate **Refresh Tokens** stored securely in Google Cloud Secret Manager (e.g., `USER_A_REFRESH_TOKEN`, `USER_B_REFRESH_TOKEN`).
2. **Document Creation**: The Cloud Function tool uses the Google Drive/Docs API:
   * It authenticates using the respective user's refresh token.
   * It creates a Google Doc in the user's Google Drive.
   * It converts the HTML/Markdown payload generated by the Writer Agent into rich text in the Google Doc.
   * It returns the clickable URL to the agent to present to the user.

---

## 5. Async Orchestration (Scheduler & Dispatch)

Since searching, evaluating, and writing are ongoing async operations, we use a serverless dispatch cycle:

```text
+------------------+         +-----------------------+         +------------------------+
| Cloud Scheduler  | ------> | Cloud Run Orchestrator | ------> | Vertex AI Agent API    |
| (Runs e.g. daily)|         | (Node.js/Python Script)|         | (Triggers Search/Eval) |
+------------------+         +-----------------------+         +------------------------+
```

1. **Trigger**: A Cloud Scheduler cron triggers daily or weekly.
2. **Invocation**: It triggers a lightweight Cloud Run or Cloud Function service.
3. **Execution**: The service:
   * Reads active applicants from Firestore.
   * For each applicant, invokes the **Searcher Agent** programmatically via Vertex AI Agent SDK (`detectIntent`).
   * Once searching completes, it invokes the **Eval Agent** to score the new items.
   * Sends a notification (e.g., email via SendGrid, or Slack/Discord hook) to you and your partner letting you know new jobs are ready for review.

---

## Implementation Roadmap

### Phase 1: Infrastructure & Shared Store

- Set up a GCP Project, enable Vertex AI APIs, Firestore (Native Mode), and Cloud Functions.
- Run a local authentication script to authorize Google Drive access for both Google accounts. Save tokens in Secret Manager.
- Write the initial Firestore schema.

### Phase 2: Cloud Functions Tooling

- Write a Node.js/Python Cloud Function serving the OpenAPI endpoints:
  - Firestore reads/writes.
  - Document generator (calls Google Docs API).
- Write and host the OpenAPI `.yaml` file.

### Phase 3: Agent Creation in Vertex AI Agent Builder

- Create a new Agent in the Vertex AI console.
- Configure the Playbooks for:
  - **Interviewer** (Linked to chat interface).
  - **Searcher** (Equipped with Search Tool + OpenAPI write).
  - **Eval** (Equipped with OpenAPI read/write).
  - **Writer** (Equipped with OpenAPI read + Doc creation tool).
- Attach the OpenAPI Tool configuration in Vertex AI.

### Phase 4: Frontend Portal & Cron

- Build a lightweight React/Vite portal hosted on Cloud Run.
  - Page 1: Interview chat box (embeds the Vertex AI Agent widget).
  - Page 2: Dashboard showing found jobs, nutshell pitches, status, and links to generated Google Drive Resumes.
  - Action buttons: "Approve for Drafting" or "Reject".
- Set up Cloud Scheduler to automate the Searcher and Eval cycle.

---

*Created on 2026-06-05*
