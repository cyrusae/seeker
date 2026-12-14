import os
import sys
from google.cloud import dialogflowcx_v3beta1 as dialogflow

def upload_openapi_tool():
    # 1. Configuration - Replace these with your actual IDs
    project_id = os.environ.get("GCP_PROJECT_ID", "your-project-id")
    location_id = os.environ.get("GCP_LOCATION_ID", "global") # e.g. us-central1 or global
    agent_id = os.environ.get("VERTEX_AGENT_ID", "your-agent-id")
    tool_name = "job-seeker-bridge-tool"

    # Resolve paths
    script_dir = os.path.dirname(os.path.abspath(__file__))
    yaml_path = os.path.join(script_dir, "..", "openapi.yaml")

    if not os.path.exists(yaml_path):
        print(f"Error: {yaml_path} not found.")
        sys.exit(1)

    print(f"Reading OpenAPI specification from {yaml_path}...")
    with open(yaml_path, "r") as f:
        openapi_spec_text = f.read()

    # Initialize the Dialogflow CX Tools Client
    print("Connecting to Dialogflow CX API...")
    client = dialogflow.ToolsClient(
        client_options={"api_endpoint": f"{location_id}-dialogflow.googleapis.com"}
    )

    # Construct the Tool object
    tool = dialogflow.Tool(
        display_name=tool_name,
        description="Tool for the Job Seeker Assistant to access Firestore and Google Drive",
        open_api_spec=dialogflow.Tool.OpenApiSpec(
            text=openapi_spec_text
        )
    )

    # API Request Parent Path
    parent = f"projects/{project_id}/locations/{location_id}/agents/{agent_id}"
    
    print(f"Uploading tool '{tool_name}' to Agent '{agent_id}'...")
    try:
        request = dialogflow.CreateToolRequest(
            parent=parent,
            tool=tool
        )
        response = client.create_tool(request=request)
        print("\n--- TOOL CREATED SUCCESSFULLY ---")
        print(f"Tool resource name: {response.name}")
        print("You can now link this tool to your Playbooks!")
    except Exception as e:
        print(f"\nError creating tool: {e}")
        print("\nTip: Make sure you run 'gcloud auth application-default login' first.")

if __name__ == "__main__":
    upload_openapi_tool()
