import os
import datetime
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build

# We only need read-only access for this test
SCOPES = ['https://www.googleapis.com/auth/drive.metadata.readonly']

def get_gdrive_service():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('drive', 'v3', credentials=creds)

def test_connection():
    service = get_gdrive_service()
    
    # 1. Find the folder named 'Takeout'
    print("Searching for 'Takeout' folder...")
    folder_results = service.files().list(
        q="name = 'Takeout' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
        fields="files(id, name)"
    ).execute()
    
    folders = folder_results.get('files', [])
    
    if not folders:
        print("❌ Could not find a folder named 'Takeout'.")
        return

    folder_id = folders[0]['id']
    print(f"✅ Found folder: {folders[0]['name']} (ID: {folder_id})")

    # 2. List files inside that folder
    print("\nListing files inside folder:")
    file_results = service.files().list(
        q=f"'{folder_id}' in parents and trashed = false",
        fields="files(name, createdTime, size)",
        orderBy="createdTime desc"
    ).execute()

    items = file_results.get('files', [])

    if not items:
        print("No files found in the Takeout folder.")
    else:
        print(f"{'File Name':<40} | {'Created At':<25} | {'Size (MB)':<10}")
        print("-" * 80)
        for item in items:
            name = item['name']
            created = item['createdTime']
            # Convert bytes to MB
            size = round(int(item.get('size', 0)) / (1024 * 1024), 2)
            print(f"{name:<40} | {created:<25} | {size:<10}")

if __name__ == '__main__':
    try:
        test_connection()
    except Exception as e:
        print(f"❌ An error occurred: {e}")
