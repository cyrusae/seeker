import os
import uuid
import firebase_admin
from firebase_admin import firestore
from google.cloud import dialogflowcx_v3beta1 as dialogflow

# Initialize Firestore connection
if not firebase_admin._apps:
    firebase_admin.initialize_app()

db = firestore.client()

# GCP Configuration (Set these in your environment variables)
PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "your-gcp-project-id")
LOCATION_ID = os.environ.get("GCP_LOCATION_ID", "global") # Or us-central1
AGENT_ID = os.environ.get("VERTEX_AGENT_ID", "your-agent-id")

def run_agent_session(session_id, text_input):
    """
    Sends a query to the Vertex AI Agent / Dialogflow Playbook session.
    """
    client = dialogflow.SessionsClient(
        client_options={"api_endpoint": f"{LOCATION_ID}-dialogflow.googleapis.com"}
    )
    
    session_path = client.session_path(
        project=PROJECT_ID,
        location=LOCATION_ID,
        agent=AGENT_ID,
        session=session_id
    )
    
    query_input = dialogflow.QueryInput(
        text=dialogflow.TextInput(text=text_input),
        language_code="en"
    )
    
    request = dialogflow.DetectIntentRequest(
        session=session_path,
        query_input=query_input
    )
    
    response = client.detect_intent(request=request)
    return response.query_result.response_messages

def dispatch_job_search_cycle():
    """
    Orchestrator job that retrieves all active applicants,
    runs the Searcher agent for each, then runs the Eval agent.
    """
    print("Fetching active applicants from Firestore...")
    applicants_ref = db.collection("applicants")
    applicants = list(applicants_ref.stream())
    
    if not applicants:
        print("No applicants found in the database. Run the Interviewer agent first.")
        return
        
    for doc in applicants:
        applicant = doc.to_dict()
        applicant_id = applicant["applicantId"]
        name = applicant.get("name", "Unknown Applicant")
        
        print(f"\n=== Starting Search & Evaluation Cycle for: {name} ({applicant_id}) ===")
        
        # 1. Generate unique session ID for the Search run
        search_session_id = f"search-{applicant_id}-{uuid.uuid4().hex[:8]}"
        
        # Send directive to Search playbook
        # In the playbook, configure a route matching "Find new jobs" that targets the Searcher playbook.
        search_prompt = f"Perform a targeted job search for applicantId: {applicant_id}"
        print(f"Triggering Searcher Agent (Session: {search_session_id})...")
        try:
            responses = run_agent_session(search_session_id, search_prompt)
            for msg in responses:
                if msg.text:
                    print(f"Agent: {msg.text.text}")
        except Exception as e:
            print(f"Error executing Searcher Agent: {e}")
            continue
            
        # 2. Generate unique session ID for the Evaluation run
        eval_session_id = f"eval-{applicant_id}-{uuid.uuid4().hex[:8]}"
        
        # Send directive to Eval playbook
        eval_prompt = f"Evaluate all newly scraped pending jobs for applicantId: {applicant_id}"
        print(f"Triggering Eval Agent (Session: {eval_session_id})...")
        try:
            responses = run_agent_session(eval_session_id, eval_prompt)
            for msg in responses:
                if msg.text:
                    print(f"Agent: {msg.text.text}")
        except Exception as e:
            print(f"Error executing Eval Agent: {e}")
            continue
            
        print(f"Finished cycle for {name}. Ready for user review.")

if __name__ == "__main__":
    # Example execution (expects local credentials to be set up via GOOGLE_APPLICATION_CREDENTIALS)
    dispatch_job_search_cycle()
