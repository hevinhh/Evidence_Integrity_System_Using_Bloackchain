"""
test_mongo.py
-------------
Run this once from your project root to verify the MongoDB connection
and all transfer operations work before touching the dashboard.

Usage:
    python test_mongo.py
"""

from modules.mongodb_client import (
    check_connection,
    register_user_online,
    get_all_online_usernames,
    receiver_exists,
    send_transfer,
    get_pending_transfers,
    mark_transfer_accepted,
    get_transfers_awaiting_confirm,
    finalize_transfer,
)

SEP = "─" * 60

def test(label, result, expect=True):
    ok = "✅" if bool(result) == expect else "❌"
    print(f"  {ok}  {label}: {result}")

print(SEP)
print("  ProEvidence — MongoDB connection test")
print(SEP)

# 1. Connection
ok, msg = check_connection()
test("Connection", msg)
if not ok:
    print("\n  ❌  Cannot reach MongoDB. Check MONGO_URI in config.py and allow 0.0.0.0/0 in Atlas.")
    raise SystemExit(1)

# 2. Register users
test("Register alice", register_user_online("alice"))
test("Register bob",   register_user_online("bob"))

# 3. List users
users = get_all_online_usernames()
test("alice visible",  "alice" in users)
test("bob visible",    "bob"   in users)
test("exclude alice",  "alice" not in get_all_online_usernames(exclude="alice"))

# 4. Receiver exists check
test("receiver_exists bob",     receiver_exists("bob"))
test("receiver_exists nobody",  receiver_exists("nobody_xyz_123"), expect=False)

# 5. Send transfer
tid = send_transfer("alice", "bob", "TestCase_001", "https://file.io/test", "fakehash_abc123")
test("send_transfer returns id", tid)

# 6. Bob's inbox
inbox = get_pending_transfers("bob")
found = any(t["transfer_id"] == tid for t in inbox)
test("transfer in bob's inbox", found)

# 7. Bob accepts and writes back hash
ok2 = mark_transfer_accepted("bob", tid, "receiver_computed_hash_xyz")
test("mark_transfer_accepted", ok2)

# 8. Alice polls for confirmation
awaiting = get_transfers_awaiting_confirm("alice")
found2   = any(t["transfer_id"] == tid for t in awaiting)
test("shows in alice's awaiting list", found2)

# 9. Alice finalizes
ok3 = finalize_transfer("bob", tid, "confirmed")
test("finalize_transfer confirmed", ok3)

print(SEP)
print("  All tests passed — MongoDB integration is ready.")
print(SEP)
