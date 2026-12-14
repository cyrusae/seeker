import os
import json
import hashlib
from datetime import datetime
from flask import Flask, request, jsonify
import functions_framework
import firebase_admin
from firebase_admin import credentials, firestore
from google.oauth2.credentials import Credentials
from google.cloud import secretmanager
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload
import io

# Initialize Firebase Admin SDK
# If running in Cloud Functions, it automatically authenticates using the service account credentials.
if not firebase_admin._apps:
    firebase_admin.initialize_app()

db = firestore.client()

app = Flask(__name__)

def get_secret(secret_name):
    """
    Tries to retrieve a secret from environment variables.
    If not present, falls back to Google Cloud Secret Manager.
    """
    # 1. Check local environment variables
    value = os.environ.get(secret_name)
    if value:
        return value

    # 2. Fall back to Secret Manager (production)
    project_id = os.environ.get("GCP_PROJECT_ID")
    if not project_id:
        return None

    try:
        client = secretmanager.SecretManagerServiceClient()
        name = f"projects/{project_id}/secrets/{secret_name}/versions/latest"
        response = client.access_secret_version(request={"name": name})
        return response.payload.data.decode("UTF-8").strip()
    except Exception as e:
        app.logger.warning(f"Failed to access secret {secret_name} in Secret Manager: {e}")
        return None

def get_google_credentials(applicant_id):
    """
    Retrieves Google OAuth Refresh Token, Client ID, and Client Secret,
    and returns a valid Google Credentials object.
    """
    refresh_token = get_secret(f"GOOGLE_REFRESH_TOKEN_{applicant_id.upper()}")
    client_id = get_secret("GOOGLE_CLIENT_ID")
    client_secret = get_secret("GOOGLE_CLIENT_SECRET")
    
    if not refresh_token or not client_id or not client_secret:
        raise ValueError(f"Missing OAuth credentials for applicant '{applicant_id}'. "
                         f"Please configure GOOGLE_REFRESH_TOKEN_{applicant_id.upper()}, "
                         f"GOOGLE_CLIENT_ID, and GOOGLE_CLIENT_SECRET in Secret Manager or Environment.")
        
    return Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/drive.file"]
    )



def upload_html_as_google_doc(title, html_content, creds):
    """
    Uploads HTML content to Google Drive and converts it directly into a Google Doc.
    Returns the Web View Link of the generated document.
    """
    drive_service = build("drive", "v3", credentials=creds)
    
    # Metadata for the Google Doc
    file_metadata = {
        "name": title,
        "mimeType": "application/vnd.google-apps.document"
    }
    
    # Create an in-memory byte stream of the HTML content
    fh = io.BytesIO(html_content.encode("utf-8"))
    media = MediaIoBaseUpload(fh, mimetype="text/html", resumable=True)
    
    # Upload and convert
    uploaded_file = drive_service.files().create(
        body=file_metadata,
        media_body=media,
        fields="id,webViewLink"
    ).execute()
    
    return uploaded_file.get("webViewLink")

@app.route("/applicants/<applicant_id>", methods=["GET"])
def get_applicant_profile(applicant_id):
    doc_ref = db.collection("applicants").document(applicant_id)
    doc = doc_ref.get()
    if not doc.exists:
        return jsonify({"error": "Applicant profile not found"}), 404
    return jsonify(doc.to_dict()), 200

@app.route("/applicants/<applicant_id>", methods=["POST"])
def update_applicant_profile(applicant_id):
    data = request.get_json() or {}
    profile_updates = data.get("profile", {})
    
    doc_ref = db.collection("applicants").document(applicant_id)
    doc = doc_ref.get()
    
    now = datetime.utcnow().isoformat() + "Z"
    
    if not doc.exists:
        # Initialize a new applicant profile
        new_profile = {
            "applicantId": applicant_id,
            "profile": profile_updates,
            "updatedAt": now
        }
        doc_ref.set(new_profile)
    else:
        # Merge profile updates
        existing_data = doc.to_dict()
        existing_profile = existing_data.get("profile", {})
        existing_profile.update(profile_updates)
        
        doc_ref.update({
            "profile": existing_profile,
            "updatedAt": now
        })
        
    return jsonify({"message": "Profile updated successfully"}), 200

@app.route("/jobs/scraped", methods=["POST"])
def save_found_job():
    data = request.get_json() or {}
    required_fields = ["applicantId", "url", "company", "title", "description"]
    for field in required_fields:
        if field not in data:
            return jsonify({"error": f"Missing required field: {field}"}), 400
            
    # Derive unique jobId from URL to avoid duplicate scraping
    job_id = hashlib.md5(data["url"].encode("utf-8")).hexdigest()
    
    doc_ref = db.collection("jobs").document(job_id)
    if doc_ref.get().exists:
        return jsonify({"message": "Job already exists in archives"}), 409
        
    job_doc = {
      "jobId": job_id,
      "applicantId": data["applicantId"],
      "url": data["url"],
      "company": data["company"],
      "title": data["title"],
      "description": data["description"],
      "scrapedAt": datetime.utcnow().isoformat() + "Z",
      "status": "pending_eval"
    }
    
    doc_ref.set(job_doc)
    return jsonify({"message": "Job saved successfully for evaluation", "jobId": job_id}), 201

@app.route("/jobs/pending-eval", methods=["GET"])
def get_jobs_for_evaluation():
    applicant_id = request.args.get("applicantId")
    if not applicant_id:
        return jsonify({"error": "Missing applicantId query parameter"}), 400
        
    jobs_ref = db.collection("jobs")
    query = jobs_ref.where("applicantId", "==", applicant_id).where("status", "==", "pending_eval").stream()
    
    results = [doc.to_dict() for doc in query]
    return jsonify({"jobs": results}), 200

@app.route("/jobs/<job_id>/eval", methods=["POST"])
def update_job_evaluation(job_id):
    data = request.get_json() or {}
    required_fields = ["score", "suitabilityReason", "nutshellPitch"]
    for field in required_fields:
        if field not in data:
            return jsonify({"error": f"Missing required field: {field}"}), 400
            
    doc_ref = db.collection("jobs").document(job_id)
    if not doc_ref.get().exists:
        return jsonify({"error": "Job not found"}), 404
        
    doc_ref.update({
        "status": "pending_user_review",
        "evaluation": {
            "score": int(data["score"]),
            "suitabilityReason": data["suitabilityReason"],
            "nutshellPitch": data["nutshellPitch"],
            "concerns": data.get("concerns", "")
        }
    })
    
    return jsonify({"message": "Evaluation updated successfully"}), 200

@app.route("/jobs/approved", methods=["GET"])
def get_approved_jobs():
    applicant_id = request.args.get("applicantId")
    if not applicant_id:
        return jsonify({"error": "Missing applicantId query parameter"}), 400
        
    jobs_ref = db.collection("jobs")
    query = jobs_ref.where("applicantId", "==", applicant_id).where("status", "==", "approved").stream()
    
    results = [doc.to_dict() for doc in query]
    return jsonify({"jobs": results}), 200

@app.route("/jobs/<job_id>/draft", methods=["POST"])
def create_draft_documents(job_id):
    data = request.get_json() or {}
    required_fields = ["resumeContentHtml", "coverLetterContentHtml"]
    for field in required_fields:
        if field not in data:
            return jsonify({"error": f"Missing required field: {field}"}), 400
            
    doc_ref = db.collection("jobs").document(job_id)
    job_snap = doc_ref.get()
    if not job_snap.exists:
        return jsonify({"error": "Job not found"}), 404
        
    job_data = job_snap.to_dict()
    applicant_id = job_data["applicantId"]
    company = job_data["company"]
    title = job_data["title"]
    
    # Retrieve OAuth Credentials
    try:
        creds = get_google_credentials(applicant_id)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
        
    # Generate files in Google Drive
    try:
        resume_title = f"Resume - {applicant_id.capitalize()} - {company} ({title})"
        resume_url = upload_html_as_google_doc(resume_title, data["resumeContentHtml"], creds)
        
        cl_title = f"Cover Letter - {applicant_id.capitalize()} - {company} ({title})"
        cl_url = upload_html_as_google_doc(cl_title, data["coverLetterContentHtml"], creds)
    except Exception as e:
        return jsonify({"error": f"Google Workspace API Error: {str(e)}"}), 500
        
    # Update Job status and link URLs
    doc_ref.update({
        "status": "draft_created",
        "deliverables": {
            "resumeDocUrl": resume_url,
            "coverLetterDocUrl": cl_url
        }
    })
    
    return jsonify({
        "message": "Resume and Cover Letter drafts created successfully",
        "resumeDocUrl": resume_url,
        "coverLetterDocUrl": cl_url
    }), 200

# Cloud Functions entrypoint wrapper
@functions_framework.http
def main(request):
    # This maps Flask application routes when executing inside GCP Functions environment
    with app.request_context(request.environ):
        try:
            rv = app.preprocess_request()
            if rv is None:
                rv = app.dispatch_request()
        except Exception as e:
            rv = app.handle_user_exception(e)
        response = app.make_response(rv)
        return app.process_response(response)
