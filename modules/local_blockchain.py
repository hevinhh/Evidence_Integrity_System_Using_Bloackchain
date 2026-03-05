import os
import json
import hashlib
from datetime import datetime

BLOCKCHAIN_FILE = "data/blockchain.json"


class LocalBlockchain:

    def __init__(self):
        os.makedirs("data", exist_ok=True)
        self.load_chain()

    def create_genesis_block(self):
        genesis_block = {
            "index": 0,
            "case_id": "GENESIS",
            "file_name": "GENESIS",
            "hash": "0",
            "signature": "0",
            "timestamp": str(datetime.now()),
            "previous_hash": "0"
        }
        self.chain = [genesis_block]
        self.save_chain()

    def load_chain(self):

        if not os.path.exists(BLOCKCHAIN_FILE):
            self.create_genesis_block()
            return

        try:
            with open(BLOCKCHAIN_FILE, "r") as f:
                content = f.read().strip()

                if not content:
                    self.create_genesis_block()
                else:
                    self.chain = json.loads(content)

        except Exception:
            self.create_genesis_block()

    def save_chain(self):
        with open(BLOCKCHAIN_FILE, "w") as f:
            json.dump(self.chain, f, indent=4)

    def get_last_hash(self):
        last_block = self.chain[-1]
        block_string = json.dumps(last_block, sort_keys=True).encode()
        return hashlib.sha256(block_string).hexdigest()

    def add_record(self, case_id, file_name, file_hash, signature, timestamp):

        new_block = {
            "index": len(self.chain),
            "case_id": case_id,
            "file_name": file_name,
            "hash": file_hash,
            "signature": signature,
            "timestamp": timestamp,
            "previous_hash": self.get_last_hash()
        }

        self.chain.append(new_block)
        self.save_chain()

    def get_record(self, case_id, file_name):

        for block in self.chain:
            if block["case_id"] == case_id and block["file_name"] == file_name:
                return block

        return None

    def validate_chain(self):

        for i in range(1, len(self.chain)):
            current = self.chain[i]
            previous = self.chain[i - 1]

            previous_string = json.dumps(previous, sort_keys=True).encode()
            calculated_hash = hashlib.sha256(previous_string).hexdigest()

            if current["previous_hash"] != calculated_hash:
                return False

        return True