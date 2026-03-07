"""
sync_users_to_mongo.py
----------------------
One-time script to register all existing local accounts into MongoDB.
Run this ONCE from your project root:

    python sync_users_to_mongo.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.auth import list_usernames
from modules.mongodb_client import register_user_online, check_connection, get_all_online_usernames


def sync_all_local_users():
    print("=" * 55)
    print("  ProEvidence — Sync Local Users → MongoDB Atlas")
    print("=" * 55)

    # Test connection first
    ok, msg = check_connection()
    if not ok:
        print(f"\n❌  Cannot connect to MongoDB: {msg}")
        print("    Check your MONGO_URI in config.py")
        return

    print(f"\n✅  Connected to MongoDB: {msg}")

    # Get all local usernames
    local_users = list_usernames()

    if not local_users:
        print("\n⚠   No local accounts found in auth.json")
        return

    print(f"\n📋  Found {len(local_users)} local account(s):\n")
    for u in local_users:
        print(f"     • {u}")

    # Get already registered users
    already_online = get_all_online_usernames()

    print("\n🔄  Syncing to MongoDB Atlas...\n")

    success = 0
    skipped = 0
    failed  = 0

    for username in local_users:
        try:
            if username in already_online:
                print(f"   ⏭  {username:20s} — already in MongoDB (skipped)")
                skipped += 1
            else:
                result = register_user_online(username)
                if result:
                    print(f"   ✅  {username:20s} — added to MongoDB")
                    success += 1
                else:
                    print(f"   ❌  {username:20s} — register returned False")
                    failed += 1
        except Exception as e:
            print(f"   ❌  {username:20s} — FAILED: {e}")
            failed += 1

    print("\n" + "=" * 55)
    print(f"  Done!  ✅ Added: {success}  ⏭ Skipped: {skipped}  ❌ Failed: {failed}")
    print("=" * 55)

    if success > 0 or skipped > 0:
        print("\n🌐  View your users at:")
        print("    cloud.mongodb.com → Cluster0 → Browse Collections")
        print("    Database: proevidence  |  Collection: users\n")


if __name__ == "__main__":
    sync_all_local_users()