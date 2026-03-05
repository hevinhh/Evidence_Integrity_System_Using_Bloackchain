class BlockchainInterface:

    def add_record(self, case_id, file_name, file_hash, signature):
        raise NotImplementedError

    def get_records_by_case(self, case_id):
        raise NotImplementedError

    def validate_chain(self):
        raise NotImplementedError