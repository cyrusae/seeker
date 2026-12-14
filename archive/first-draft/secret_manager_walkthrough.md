# Walkthrough: Configuring GCP Secret Manager for Google Workspace Integration

This guide walks you through setting up **GCP Secret Manager** to securely store the OAuth tokens and credentials needed by the Job Seeker agentic tool to write resumes and cover letters directly to Google Drive.

---

## Prerequisites

1. You have a Google Cloud Platform (GCP) project.
2. You have generated your OAuth Client ID, Client Secret, and Refresh Tokens using the local script:

   ```bash
   python backend/generate_oauth_tokens.py
   ```

   *Keep the printed output values handy.*

---

## Step 1: Enable Secret Manager API

You need to activate the Secret Manager service in your GCP project.

### Option A: Via the GCP Web Console

1. Go to the **Google Cloud Console** (https://console.cloud.google.com).
2. Use the search bar to find **Secret Manager**.
3. If prompted, click **Enable API**.

### Option B: Via `gcloud` CLI

If you have `gcloud` installed, run:

```bash
gcloud services enable secretmanager.googleapis.com
```

---

## Step 2: Create the Secret Values

We need to create four separate secrets:

1. `GOOGLE_CLIENT_ID`
2. `GOOGLE_CLIENT_SECRET`
3. `GOOGLE_REFRESH_TOKEN_TECH` (Your refresh token)
4. `GOOGLE_REFRESH_TOKEN_PARTNER` (Your partner's refresh token)

### Creating a Secret in the GCP Web Console:

1. In the **Secret Manager** page, click **+ Create Secret** at the top.
2. Fill in the **Name** (e.g., `GOOGLE_CLIENT_ID`).
3. Under **Secret value**, paste the Client ID text.
4. Keep all other settings (Replication, Encryption) as their default.
5. Click **Create Secret** at the bottom.
6. Repeat this process for the remaining three secrets.

### Creating a Secret via `gcloud` CLI:

Alternatively, you can run these commands in your terminal:

```bash
# Create GOOGLE_CLIENT_ID
echo -n "YOUR_CLIENT_ID_HERE" | gcloud secrets create GOOGLE_CLIENT_ID --data-file=-

# Create GOOGLE_CLIENT_SECRET
echo -n "YOUR_CLIENT_SECRET_HERE" | gcloud secrets create GOOGLE_CLIENT_SECRET --data-file=-

# Create GOOGLE_REFRESH_TOKEN_TECH
echo -n "YOUR_TECH_REFRESH_TOKEN_HERE" | gcloud secrets create GOOGLE_REFRESH_TOKEN_TECH --data-file=-

# Create GOOGLE_REFRESH_TOKEN_PARTNER
echo -n "YOUR_PARTNER_REFRESH_TOKEN_HERE" | gcloud secrets create GOOGLE_REFRESH_TOKEN_PARTNER --data-file=-
```

---

## Step 3: Grant the Cloud Function Service Account Permission to Access Secrets

By default, GCP resources (like Cloud Functions) cannot read secrets in Secret Manager. We must grant the Cloud Function's service account the **Secret Manager Secret Accessor** role.

### 1. Identify the Cloud Function Service Account

* When you deploy a Cloud Function in GCP, it runs under a default service account named:
  `PROJECT_NUMBER-compute@developer.gserviceaccount.com` (for 2nd gen functions/Cloud Run)
  or `YOUR_PROJECT_ID@appspot.gserviceaccount.com` (for 1st gen functions).
* You can find this service account in the GCP Console under **IAM & Admin > IAM** or on your Cloud Function's **Details** tab.

### 2. Grant Access in the Web Console

1. Go to **Secret Manager** in the GCP Console.
2. Check the box next to your secret (e.g. `GOOGLE_CLIENT_ID`).
3. On the right-side info panel, click **Add Principal**.
4. In the **New principals** box, paste the service account email identified above.
5. In the **Role** dropdown, search for and select **Secret Manager Secret Accessor**.
6. Click **Save**.
7. *Repeat this step for all four secrets.*

### 3. Grant Access via `gcloud` CLI

To quickly grant access to all four secrets for your default App Engine service account (replace `YOUR_PROJECT_ID`):

```bash
MEMBER="serviceAccount:YOUR_PROJECT_ID@appspot.gserviceaccount.com"

gcloud secrets add-iam-policy-binding GOOGLE_CLIENT_ID \
  --member="$MEMBER" --role="roles/secretmanager.secretAccessor"

gcloud secrets add-iam-policy-binding GOOGLE_CLIENT_SECRET \
  --member="$MEMBER" --role="roles/secretmanager.secretAccessor"

gcloud secrets add-iam-policy-binding GOOGLE_REFRESH_TOKEN_TECH \
  --member="$MEMBER" --role="roles/secretmanager.secretAccessor"

gcloud secrets add-iam-policy-binding GOOGLE_REFRESH_TOKEN_PARTNER \
  --member="$MEMBER" --role="roles/secretmanager.secretAccessor"
```

---

## Step 4: Configure the Cloud Function Environment

Now when you deploy your Cloud Function, you only need to tell it your **Project ID**. The code will automatically use the runtime service credentials to query the Secret Manager in that project:

```bash
gcloud functions deploy job-seeker-bridge \
  --runtime python310 \
  --trigger-http \
  --allow-unauthenticated \
  --entry-point main \
  --region us-central1 \
  --set-env-vars GCP_PROJECT_ID="YOUR_PROJECT_ID"
```

---

*Created on 2026-06-05*
