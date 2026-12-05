#!/usr/bin/env python3
"""
Re-implementation of the COBOL BOOKFORUM program.
Run from the cobol/ directory.
"""

import os

def read_fixed_records(filepath, record_len):
    """Read sequential fixed-length records."""
    records = []
    if not os.path.exists(filepath):
        return records
    with open(filepath, 'rb') as f:
        data = f.read()
    for i in range(0, len(data), record_len):
        rec = data[i:i+record_len]
        if len(rec) < record_len:
            rec = rec.ljust(record_len, b' ')
        records.append(rec)
    return records

def write_fixed_records(filepath, records):
    """Write sequential fixed-length records."""
    with open(filepath, 'wb') as f:
        for rec in records:
            f.write(rec)

def main():
    # Paths relative to cobol/ directory
    input_path = 'src/INPUT.DAT'
    accounts_path = 'data/ACCOUNTS.DAT'
    books_path = 'data/BOOKS.DAT'
    transactions_path = 'data/TRANSACTIONS.DAT'

    # Record lengths
    ACCOUNT_LEN = 34  # X(4) + X(20) + 9(10)
    BOOK_LEN = 28     # X(4) + X(20) + X(4)
    TRANS_LEN = 22    # X(4) + 9(10) + X(4) + X(4)
    INPUT_LEN = 22    # X(4) + X(4) + X(4) + 9(10)

    # Read input
    if not os.path.exists(input_path) or os.path.getsize(input_path) == 0:
        print("Error: Input file is empty")
        return

    with open(input_path, 'rb') as f:
        input_data = f.read()
    
    # Pad if short (as sequential read might)
    if len(input_data) < INPUT_LEN:
        input_data = input_data.ljust(INPUT_LEN, b' ')
    input_rec = input_data[:INPUT_LEN]

    buyer_id = input_rec[0:4].decode('ascii', errors='ignore').strip()
    seller_id = input_rec[4:8].decode('ascii', errors='ignore').strip()
    book_id = input_rec[8:12].decode('ascii', errors='ignore').strip()
    amount_str = input_rec[12:22].decode('ascii', errors='ignore').strip()
    
    # Parse amount as integer (PIC 9(10)), ignore non-digits or handle spaces as 0
    try:
        amount = int(amount_str) if amount_str.isdigit() else 0
    except:
        amount = 0

    # For this short file, amount_str will be '200       ' -> 200 after strip? Wait, ljust spaces, strip removes, '200' yes.

    # Validate
    buyer_found = False
    seller_found = False
    book_found = False
    valid_owner = False

    # Check accounts
    accounts = read_fixed_records(accounts_path, ACCOUNT_LEN)
    for rec in accounts:
        acc_id = rec[0:4].decode('ascii', errors='ignore').strip()
        if acc_id == buyer_id:
            buyer_found = True
        if acc_id == seller_id:
            seller_found = True

    # Check books
    books = read_fixed_records(books_path, BOOK_LEN)
    for rec in books:
        b_id = rec[0:4].decode('ascii', errors='ignore').strip()
        b_owner = rec[24:28].decode('ascii', errors='ignore').strip()
        if b_id == book_id:
            book_found = True
            if b_owner == seller_id:
                valid_owner = True

    print(" ")  # As in COBOL DISPLAY " ".

    if buyer_found and seller_found and book_found and valid_owner:
        # Process transaction
        # Update accounts: subtract from buyer, add to seller
        for i, rec in enumerate(accounts):
            acc_id = rec[0:4].decode('ascii', errors='ignore').strip()
            if acc_id == buyer_id or acc_id == seller_id:
                balance_str = rec[24:34].decode('ascii', errors='ignore').strip()
                try:
                    balance = int(balance_str) if balance_str.isdigit() else 0
                except:
                    balance = 0
                if acc_id == buyer_id:
                    balance -= amount
                if acc_id == seller_id:
                    balance += amount
                # Ensure non-negative? COBOL might allow negative but PIC 9 is unsigned
                if balance < 0:
                    balance = 0
                new_balance = f"{balance:010d}".encode('ascii')
                accounts[i] = rec[:24] + new_balance
        write_fixed_records(accounts_path, accounts)

        # Update book owner
        for i, rec in enumerate(books):
            b_id = rec[0:4].decode('ascii', errors='ignore').strip()
            if b_id == book_id:
                new_owner = buyer_id.encode('ascii').ljust(4)[:4]
                books[i] = rec[:24] + new_owner
        write_fixed_records(books_path, books)

        # Append transaction
        # TRANS: book(4) + amount(10) + seller(4) + buyer(4)
        trans_rec = (
            book_id.encode('ascii').ljust(4)[:4] +
            f"{amount:010d}".encode('ascii') +
            seller_id.encode('ascii').ljust(4)[:4] +
            buyer_id.encode('ascii').ljust(4)[:4]
        )
        with open(transactions_path, 'ab') as f:
            f.write(trans_rec)

        print("Transaction completed successfully")
    else:
        print("Transaction failed due to validation errors")

if __name__ == "__main__":
    main()
