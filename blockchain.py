from web3 import Web3
from solcx import compile_source, install_solc, set_solc_version
import os
import json
from datetime import datetime

class BlockchainManager:
    def __init__(self):
        # Connect to local Ganache
        self.w3 = Web3(Web3.HTTPProvider('http://127.0.0.1:7545'))

        if not self.w3.is_connected():
            raise ConnectionError("Could not connect to Ganache. Make sure Ganache is running on port 7545.")

        # Set default account (first account from Ganache)
        self.w3.eth.default_account = self.w3.eth.accounts[0]

        self.contract = None
        self.contract_address = None

    def compile_contract(self):
        """Compile the Solidity contract"""
        # Ensure solc is installed and set version
        try:
            from solcx import get_solc_version
            get_solc_version('0.8.0')
        except:
            print("Installing Solidity compiler...")
            install_solc('0.8.0')

        set_solc_version('0.8.0')

        contract_path = os.path.join(os.path.dirname(__file__), 'contracts', 'InvoiceGuard.sol')
        with open(contract_path, 'r') as file:
            contract_source = file.read()

        compiled_sol = compile_source(contract_source)
        contract_interface = compiled_sol['<stdin>:InvoiceGuard']

        return contract_interface

    def deploy_contract(self):
        """Deploy the contract to blockchain"""
        if self.contract is not None:
            return self.contract

        contract_interface = self.compile_contract()

        # Create contract instance
        InvoiceGuard = self.w3.eth.contract(
            abi=contract_interface['abi'],
            bytecode=contract_interface['bin']
        )

        # Deploy contract
        tx_hash = InvoiceGuard.constructor().transact()
        tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)

        self.contract_address = tx_receipt.contractAddress
        self.contract = self.w3.eth.contract(
            address=self.contract_address,
            abi=contract_interface['abi']
        )

        print(f"Contract deployed at: {self.contract_address}")
        return self.contract

    def store_invoice_hash(self, hash_value, employee_id):
        """Store invoice hash on blockchain"""
        if self.contract is None:
            self.deploy_contract()

        tx_hash = self.contract.functions.storeInvoiceHash(
            hash_value,
            int(employee_id)
        ).transact()

        tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        return tx_receipt.transactionHash.hex()

    def store_employee_hash(self, employee_id, data_hash):
        """Store employee data hash on blockchain"""
        if self.contract is None:
            self.deploy_contract()

        tx_hash = self.contract.functions.storeEmployeeHash(
            int(employee_id),
            data_hash
        ).transact()

        tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        return tx_receipt.transactionHash.hex()

    def store_verification_result(self, invoice_hash, is_fraud, details):
        """Store verification result on blockchain"""
        if self.contract is None:
            self.deploy_contract()

        tx_hash = self.contract.functions.storeVerificationResult(
            invoice_hash,
            is_fraud,
            details
        ).transact()

        tx_receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        return tx_receipt.transactionHash.hex()

    def verify_invoice_integrity(self, hash_value):
        """Check if invoice hash exists on blockchain"""
        if self.contract is None:
            self.deploy_contract()

        return self.contract.functions.verifyInvoiceIntegrity(hash_value).call()

    def get_verification_result(self, invoice_hash):
        """Get verification result from blockchain"""
        if self.contract is None:
            self.deploy_contract()

        result = self.contract.functions.getVerificationResult(invoice_hash).call()
        return {
            'is_fraud': result[0],
            'details': result[1],
            'timestamp': datetime.fromtimestamp(result[2])
        }

    def get_contract_info(self):
        """Get contract address and basic info"""
        if self.contract is None:
            self.deploy_contract()

        invoice_count = self.contract.functions.getInvoiceCount().call()
        employee_count = self.contract.functions.getEmployeeCount().call()

        return {
            'address': self.contract_address,
            'invoice_count': invoice_count,
            'employee_count': employee_count
        }

# Global instance
blockchain_manager = None

def get_blockchain_manager():
    global blockchain_manager
    if blockchain_manager is None:
        blockchain_manager = BlockchainManager()
    return blockchain_manager
