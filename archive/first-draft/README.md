# Job-Searching Agentic Assistant

A multi-agent system powered by **Google Vertex AI Agent Builder** (GenAI App Builder), Google Cloud Firestore, and Google Drive API. This tool helps two applicants (you and your partner) build profiles, run periodic automated web searches, evaluate match suitability, write tailored pitches, and generate draft resumes/cover letters directly to your Google Drives.

---

## Workspace Structure

- [`openapi.yaml`](file:///Users/watcher/GitHere/seeker/openapi.yaml): The OpenAPI definition of tools used by the Vertex AI Agents.
- [`backend/main.py`](file:///Users/watcher/GitHere/seeker/backend/main.py): Flask Cloud Function serving as the Firestore and Google Workspace API bridge.
- [`backend/requirements.txt`](file:///Users/watcher/GitHere/seeker/backend/requirements.txt): Python dependencies for the backend.
- [`backend/generate_oauth_tokens.py`](file:///Users/watcher/GitHere/seeker/backend/generate_oauth_tokens.py): Onboarding script to authorize your respective Google Drives.

---

## Setup & Deployment Guide

### Step 1: Set up Google Cloud Project & Firestore

1. Create a Google Cloud Project (or use your existing one with credits).
2. Enable the following APIs:
   - Vertex AI Search and Conversation API (`discoveryengine.googleapis.com`)
   - Cloud Functions API (`cloudfunctions.googleapis.com`)
   - Cloud Build API (`cloudbuild.googleapis.com`)
   - Secret Manager API (`secretmanager.googleapis.com`)
   - Google Docs API (`docs.googleapis.com`)
   - Google Drive API (`drive.googleapis.com`)
3. Create a **Firestore database** in your project:
   - Go to Firestore in the GCP Console.
   - Choose **Native Mode**.
   - Choose your preferred location (e.g., `us-central1`).

---

### Step 2: Authorize Respective Google Drives

To write documents directly to your respective Drives, you must authenticate.

1. In the GCP Console, search for **APIs & Services > Credentials**.
2. Click **Create Credentials** -> **OAuth Client ID**.
3. Set the application type to **Desktop App**, name it, and download the client secrets JSON.
4. Save this file as `client_secrets.json` in the `backend/` folder.
5. Run the oauth script locally:

   ```bash
   pip install google-auth-oauthlib google-api-python-client
   python backend/generate_oauth_tokens.py
   ```

6. Follow the browser prompt for applicant 1 (e.g., you) and copy the output Refresh Token.
7. Run the script again, logging into applicant 2's account (your partner's) and copy the output Refresh Token.

---

### Step 3: Deploy the Backend Bridge

Deploy the Flask application as a Google Cloud Function. Replace `YOUR_PROJECT_ID` with your GCP project ID.

```bash
gcloud functions deploy job-seeker-bridge \
  --runtime python310 \
  --trigger-http \
  --allow-unauthenticated \
  --entry-point main \
  --region us-central1 \
  --set-env-vars GOOGLE_CLIENT_ID="YOUR_CLIENT_ID" \
  --set-env-vars GOOGLE_CLIENT_SECRET="YOUR_CLIENT_SECRET" \
  --set-env-vars GOOGLE_REFRESH_TOKEN_CYRUS="APPLICANT_1_REFRESH_TOKEN" \
  --set-env-vars GOOGLE_REFRESH_TOKEN_MARTIN="APPLICANT_2_REFRESH_TOKEN"
```

(*Tip:* In a production environment, store these tokens securely in GCP Secret Manager and read them dynamically.)

Once deployed, copy the **Trigger URL** from the output. Update the `url` property in [`openapi.yaml`](file:///Users/watcher/GitHere/seeker/openapi.yaml) to point to your deployed function URL.

---

### Step 4: Configure Agents in Vertex AI Agent Builder

1. In the Google Cloud Console, search for **Vertex AI Agent Builder** (formerly GenAI App Builder).
2. Click **Create Agent**. Choose **Agent** (Playbook-based).
3. Create the four playbooks outlined in the architecture plan ([job_seeker_agent_design.md](file:///Users/watcher/.gemini/antigravity-cli/brain/756171a1-8cd1-4f5e-8c0f-95d729753b15/job_seeker_agent_design.md)):
   - **Interviewer**: Conversational, interactive.
   - **Searcher**: Enabled with Google Search grounding.
   - **Eval**: Evaluation and scoring.
   - **Writer**: Draft generation.

#### Registering OpenAPI Tools

For agents to access Firestore and Google Drive:

1. Go to **Tools** in the Agent Builder Console.
2. Click **Create Tool**.
3. Select **OpenAPI** type.
4. Copy-paste the content of [`openapi.yaml`](file:///Users/watcher/GitHere/seeker/openapi.yaml) (with your function trigger URL updated).
5. Link this tool to your Playbooks using the tool directives (e.g., `${tool:getApplicantProfile}`).

---

### Step 5: Ongoing Async Operations

To dispatch agents periodically:

1. Create a script or simple cloud function that calls the Vertex AI Agent API using the Python client SDK.
2. It fetches profiles, executes searches, runs evaluations, and notifies you when new results are ready for review.
3. Hook this script to a **Cloud Scheduler** job set to run daily or weekly (e.g., `0 9 * * *` for daily at 9:00 AM).
