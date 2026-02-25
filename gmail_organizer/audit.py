#!/usr/bin/env python3
"""
Gmail Organizer - Phase 1: Audit
Scans inbox, identifies top senders, labels, promotions, and unsubscribable emails.
"""

import os
import json
import base64
import re
from collections import defaultdict, Counter
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = [
    'https://www.googleapis.com/auth/gmail.readonly',
    'https://www.googleapis.com/auth/gmail.labels',
    'https://www.googleapis.com/auth/gmail.modify',
    'https://www.googleapis.com/auth/gmail.settings.basic',
]

CREDENTIALS_FILE = '/Users/rohan_meringenti/src/openclaw/.credentials/gcp_gmail_organizer_client_secret.json'
TOKEN_FILE = '/Users/rohan_meringenti/src/openclaw/.credentials/gmail_token.json'


def get_service():
    creds = None
    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            from http.server import HTTPServer, BaseHTTPRequestHandler
            from urllib.parse import urlparse, parse_qs

            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            flow.redirect_uri = 'http://localhost:8080'
            auth_url, _ = flow.authorization_url(access_type='offline', prompt='consent')

            print("\n" + "="*60)
            print("🌐 Open this URL in your browser to authorize:")
            print("="*60)
            print(auth_url)
            print("="*60 + "\n")

            auth_code = [None]

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    params = parse_qs(urlparse(self.path).query)
                    auth_code[0] = params.get('code', [None])[0]
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'<h1>Auth complete! You can close this tab.</h1>')
                def log_message(self, fmt, *args):
                    pass

            print("⏳ Waiting for you to authorize in the browser...")
            server = HTTPServer(('localhost', 8080), Handler)
            server.handle_request()

            flow.fetch_token(code=auth_code[0])
            creds = flow.credentials

        with open(TOKEN_FILE, 'w') as f:
            f.write(creds.to_json())
    return build('gmail', 'v1', credentials=creds)


def get_header(headers, name):
    for h in headers:
        if h['name'].lower() == name.lower():
            return h['value']
    return ''


def audit_inbox(service, max_messages=500):
    print(f"\n🔍 Scanning up to {max_messages} messages...\n")

    sender_counts = Counter()
    sender_domains = Counter()
    label_counts = Counter()
    unsubscribable = {}  # sender -> unsubscribe url/email
    promotions = Counter()
    has_unsubscribe = set()

    page_token = None
    total = 0

    while total < max_messages:
        batch = min(100, max_messages - total)
        kwargs = {'userId': 'me', 'maxResults': batch, 'labelIds': ['INBOX']}
        if page_token:
            kwargs['pageToken'] = page_token

        results = service.users().messages().list(**kwargs).execute()
        messages = results.get('messages', [])
        if not messages:
            break

        for msg in messages:
            m = service.users().messages().get(
                userId='me', id=msg['id'], format='metadata',
                metadataHeaders=['From', 'Subject', 'List-Unsubscribe', 'List-Unsubscribe-Post']
            ).execute()

            headers = m.get('payload', {}).get('headers', [])
            labels = m.get('labelIds', [])
            from_addr = get_header(headers, 'From')
            unsub = get_header(headers, 'List-Unsubscribe')

            # Extract email from "Name <email>"
            email_match = re.search(r'<([^>]+)>', from_addr)
            email = email_match.group(1).lower() if email_match else from_addr.lower().strip()
            domain = email.split('@')[-1] if '@' in email else email

            sender_counts[email] += 1
            sender_domains[domain] += 1

            for lbl in labels:
                label_counts[lbl] += 1

            if unsub:
                has_unsubscribe.add(email)
                if email not in unsubscribable:
                    # Prefer mailto: for auto-unsubscribe
                    http_match = re.search(r'<(https?://[^>]+)>', unsub)
                    mail_match = re.search(r'<mailto:([^>]+)>', unsub)
                    if mail_match:
                        unsubscribable[email] = {'type': 'mailto', 'value': mail_match.group(1)}
                    elif http_match:
                        unsubscribable[email] = {'type': 'http', 'value': http_match.group(1)}

        total += len(messages)
        page_token = results.get('nextPageToken')
        if not page_token:
            break
        print(f"  scanned {total}...")

    return {
        'sender_counts': sender_counts,
        'sender_domains': sender_domains,
        'label_counts': label_counts,
        'unsubscribable': unsubscribable,
        'total_scanned': total,
    }


def print_report(data):
    print("\n" + "="*60)
    print("📊 GMAIL AUDIT REPORT")
    print("="*60)

    print(f"\n📬 Total messages scanned: {data['total_scanned']}")

    print("\n📌 Label breakdown:")
    for label, count in sorted(data['label_counts'].items(), key=lambda x: -x[1])[:15]:
        print(f"   {label:<30} {count:>5}")

    print("\n📧 Top 25 senders:")
    for sender, count in data['sender_counts'].most_common(25):
        unsub = "🔕 unsub available" if sender in data['unsubscribable'] else ""
        print(f"   {count:>4}x  {sender:<50} {unsub}")

    print("\n🌐 Top 15 domains:")
    for domain, count in data['sender_domains'].most_common(15):
        print(f"   {count:>4}x  {domain}")

    print(f"\n🔕 Unsubscribable senders: {len(data['unsubscribable'])}")
    for sender, info in list(data['unsubscribable'].items())[:20]:
        print(f"   [{info['type']}] {sender}")

    print("\n" + "="*60)

    # Save full report
    report_path = '/Users/rohan_meringenti/src/openclaw/gmail_organizer/audit_report.json'
    with open(report_path, 'w') as f:
        json.dump({
            'total_scanned': data['total_scanned'],
            'top_senders': data['sender_counts'].most_common(100),
            'top_domains': data['sender_domains'].most_common(50),
            'label_counts': dict(data['label_counts']),
            'unsubscribable': data['unsubscribable'],
        }, f, indent=2)
    print(f"💾 Full report saved to: {report_path}")


if __name__ == '__main__':
    print("🔐 Authenticating with Gmail...")
    service = get_service()
    print("✅ Authenticated!")

    data = audit_inbox(service, max_messages=500)
    print_report(data)
    print("\n✅ Audit complete. Review the report, then we'll build the filters.\n")
