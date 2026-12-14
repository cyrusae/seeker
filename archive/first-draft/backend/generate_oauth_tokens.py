"""
Helper script to generate Google API OAuth 2.0 refresh tokens for the job-search tool.
Run this script locally to authorize access to your Google Drive and Docs.

Prerequisites:
1. Go to Google Cloud Console (https://console.cloud.google.com).
2. Create an OAuth 2.0 Client ID (Application type: Desktop App).
3. Download the credentials JSON file and save it as 'client_secrets.json' in this folder.
4. Run this script: `python generate_oauth_tokens.py`
"""

import os
from google_auth_oauthlib.flow import InstalledAppFlow

# Request full access to Drive and Docs files created by this app
SCOPES = [
    "https://www.googleapis.com/auth/drive.file"
]


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    secrets_path = os.path.join(script_dir, "client_secrets.json")
    if not os.path.exists(secrets_path):
        print(f"Error: '{secrets_path}' not found.")
        print("Please download your client secrets JSON from the Google Cloud Console,")
        print("rename it to 'client_secrets.json', and place it in the 'backend/' folder.")
        return

    # Set up flow
    flow = InstalledAppFlow.from_client_secrets_file(secrets_path, scopes=SCOPES)
    
    # Run local server to complete auth flow
    print("Opening browser for OAuth verification...")
    creds = flow.run_local_server(port=8080, prompt='consent')

    
    print("\n--- AUTHENTICATION SUCCESSFUL ---")
    print(f"Client ID: {creds.client_id}")
    print(f"Client Secret: {creds.client_secret}")
    print(f"Refresh Token: {creds.refresh_token}")
    print("---------------------------------")
    print("Action Required:")
    print("1. Save the Client ID and Client Secret in your environment variables as:")
    print("   GOOGLE_CLIENT_ID")
    print("   GOOGLE_CLIENT_SECRET")
    print("2. Save the Refresh Token for yourself or your partner as:")
    print("   GOOGLE_REFRESH_TOKEN_<APPLICANT_ID> (replace <APPLICANT_ID> with e.g. TECH or PARTNER)")
    print("   e.g. GOOGLE_REFRESH_TOKEN_TECH or GOOGLE_REFRESH_TOKEN_PARTNER")
    print("Keep these values secure! (e.g. in Secret Manager)")

if __name__ == "__main__":
    main()
