#!/usr/bin/env python3
"""Reimplementation of cobol/src/program.cbl (GnuCOBOL 3, record-sequential).

Run from the cobol/ directory. Reads src/INPUT.DAT and updates
data/ACCOUNTS.DAT, data/BOOKS.DAT, and data/TRANSACTIONS.DAT in place.

Record layouts (no separators, fixed width):
  ACCOUNT      34  id X(4) | name X(20) | balance 9(10)
  BOOK         28  id X(4) | title X(20) | owner X(4)
  TRANSACTION  22  book X(4) | amount 9(10) | seller X(4) | buyer X(4)
  INPUT        22  buyer X(4) | seller X(4) | book X(4) | amount 9(10)

A short record is a successful partial read: the unread tail keeps the
previous buffer (initially NUL). REWRITE of a partial record, or a second
REWRITE of the same record, aborts the way GnuCOBOL does (status 43).
"""

from __future__ import annotations

import sys
from pathlib import Path

ACCOUNT_SIZE = 34
BOOK_SIZE = 28
TRANS_SIZE = 22
INPUT_SIZE = 22
BALANCE_OFFSET = 24
BALANCE_SIZE = 10
OWNER_OFFSET = 24
OWNER_SIZE = 4

AMOUNT_SIZE = 10
WS_AMOUNT_SIZE = 12  # PIC 9(10)V99
WS_AMOUNT_SCALE = 2

MASK64 = (1 << 64) - 1

ACCOUNTS_PATH = Path("data/ACCOUNTS.DAT")
BOOKS_PATH = Path("data/BOOKS.DAT")
TRANS_PATH = Path("data/TRANSACTIONS.DAT")
INPUT_PATH = Path("src/INPUT.DAT")

# GnuCOBOL filename mapping clobbers the displayed "logical" name down to the
# first path component, while the resolved name stays the ASSIGN string.
# Implicit CLOSE prints the ASSIGN string unchanged.
_FILES = {
    "INPUT-FILE": ("src/INPUT.DAT", "src"),
    "ACCOUNTS-FILE": ("data/ACCOUNTS.DAT", "data"),
    "BOOKS-FILE": ("data/BOOKS.DAT", "data"),
    "TRANSACTIONS-FILE": ("data/TRANSACTIONS.DAT", "data"),
}


def _out(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _err(data: bytes) -> None:
    sys.stderr.buffer.write(data)
    sys.stderr.buffer.flush()


def fatal_missing(select: str) -> None:
    assign, logical = _FILES[select]
    _err(
        f"libcob: error: file does not exist (status = 35) for file "
        f"{select} ('{logical}' => {assign})\n".encode()
    )
    sys.exit(1)


def fatal_rewrite(select: str) -> None:
    assign, logical = _FILES[select]
    _err(
        f"libcob: error: READ must be executed first (status = 43) for file "
        f"{select} ('{logical}' => {assign})\n".encode()
    )
    _err(
        f"libcob: warning: implicit CLOSE of {select} ('{assign}')\n".encode()
    )
    sys.exit(1)


def tdiv(value: int, divisor: int) -> int:
    """GMP mpz_tdiv_q: divide truncating toward zero."""
    if value < 0:
        return -((-value) // divisor)
    return value // divisor


def parse_display(data: bytes) -> int:
    """cob_decimal_set_display integer (scale applied by the caller).

    Field size below 20 uses an unsigned 64-bit accumulator. A leading 0x00
    or 0xFF short-circuits to ±10**length before that loop.
    """
    if not data:
        return 0
    if data[0] == 255:
        return 10 ** len(data)
    if data[0] == 0:
        return -(10 ** len(data))

    size = len(data)
    index = 0
    while size > 1 and (data[index] & 0x0F) == 0:
        size -= 1
        index += 1

    number = 0
    for _ in range(size):
        if number:
            number = (number * 10) & MASK64
        digit = data[index] - 48  # COB_D2I: byte - '0', may be negative
        number = (number + (digit & MASK64)) & MASK64
        index += 1
    return number


def normalize_amount(raw: bytes) -> bytes:
    """MOVE of PIC 9(10) into PIC 9(10)V99 integer digits.

    Spaces and NULs become '0'. Every other byte is copied unchanged.
    The two implied decimal digits are zero and are dropped again when the
    amount is stored in a PIC 9(10) transaction field.
    """
    out = bytearray(AMOUNT_SIZE)
    for i, byte in enumerate(raw):
        if byte in (0, 0x20):
            out[i] = 0x30
        else:
            out[i] = byte
    return bytes(out)


def apply_balance(balance: bytes, amount12: bytes, op: str) -> bytes:
    """SUBTRACT/ADD WS-AMOUNT (scale 2) to ACCOUNT-BALANCE (unsigned PIC 9(10)).

    Decimals are truncated toward zero. A negative result is stored as its
    absolute value. More than 10 digits keep the low-order digits.
    """
    balance_value = parse_display(balance) * 100  # align scale 0 -> 2
    amount_value = parse_display(amount12)
    if op == "sub":
        result = balance_value - amount_value
    elif op == "add":
        result = balance_value + amount_value
    else:
        raise ValueError(op)
    result = tdiv(result, 100)  # back to scale 0
    if result < 0:
        result = -result
    digits = str(result)
    if len(digits) > BALANCE_SIZE:
        digits = digits[-BALANCE_SIZE:]
    return digits.zfill(BALANCE_SIZE).encode("ascii")


def read_input() -> tuple[bytes, bytes, bytes, bytes, bytes]:
    if not INPUT_PATH.exists():
        fatal_missing("INPUT-FILE")
    raw = INPUT_PATH.read_bytes()
    if len(raw) == 0:
        # STOP RUN before CLOSE, so GnuCOBOL warns about the implicit close.
        _out(b"Error: Input file is empty\n")
        _err(b"libcob: warning: implicit CLOSE of INPUT-FILE ('src/INPUT.DAT')\n")
        sys.exit(0)

    buf = bytearray(INPUT_SIZE)  # static record buffer starts as NUL
    take = min(INPUT_SIZE, len(raw))
    buf[:take] = raw[:take]
    buyer = bytes(buf[0:4])
    seller = bytes(buf[4:8])
    book = bytes(buf[8:12])
    amount_norm = normalize_amount(bytes(buf[12:22]))
    amount12 = amount_norm + b"00"
    return buyer, seller, book, amount_norm, amount12


def validate(accounts: bytes, books: bytes, buyer: bytes, seller: bytes, book: bytes) -> bool:
    buyer_found = False
    seller_found = False
    book_found = False
    valid_owner = False

    buf = bytearray(ACCOUNT_SIZE)
    pos = 0
    while pos < len(accounts):
        take = min(ACCOUNT_SIZE, len(accounts) - pos)
        buf[:take] = accounts[pos : pos + take]
        if buf[0:4] == buyer:
            buyer_found = True
        if buf[0:4] == seller:
            seller_found = True
        pos += take
        if take != ACCOUNT_SIZE:
            break

    buf = bytearray(BOOK_SIZE)
    pos = 0
    while pos < len(books):
        take = min(BOOK_SIZE, len(books) - pos)
        buf[:take] = books[pos : pos + take]
        if buf[0:4] == book:
            book_found = True
            if buf[OWNER_OFFSET : OWNER_OFFSET + OWNER_SIZE] == seller:
                valid_owner = True
        pos += take
        if take != BOOK_SIZE:
            break

    return buyer_found and seller_found and book_found and valid_owner


def process_accounts(data: bytearray, buyer: bytes, seller: bytes, amount12: bytes) -> bool:
    """Apply balance updates. Return True if a REWRITE would abort the run.

    Buyer and seller checks are independent. When they name the same account,
    the subtract is rewritten and the following add's REWRITE aborts (the
    record is no longer current). A partial trailing record that matches also
    aborts, without extending the file.
    """
    buf = bytearray(ACCOUNT_SIZE)
    pos = 0
    while pos < len(data):
        take = min(ACCOUNT_SIZE, len(data) - pos)
        buf[:take] = data[pos : pos + take]
        complete = take == ACCOUNT_SIZE
        is_buyer = buf[0:4] == buyer
        is_seller = buf[0:4] == seller
        if is_buyer:
            buf[BALANCE_OFFSET : BALANCE_OFFSET + BALANCE_SIZE] = apply_balance(
                bytes(buf[BALANCE_OFFSET : BALANCE_OFFSET + BALANCE_SIZE]),
                amount12,
                "sub",
            )
            if not complete:
                return True
            data[pos : pos + ACCOUNT_SIZE] = buf
            if is_seller:
                return True
        elif is_seller:
            buf[BALANCE_OFFSET : BALANCE_OFFSET + BALANCE_SIZE] = apply_balance(
                bytes(buf[BALANCE_OFFSET : BALANCE_OFFSET + BALANCE_SIZE]),
                amount12,
                "add",
            )
            if not complete:
                return True
            data[pos : pos + ACCOUNT_SIZE] = buf
        pos += take
        if not complete:
            break
    return False


def process_books(data: bytearray, book: bytes, buyer: bytes) -> bool:
    buf = bytearray(BOOK_SIZE)
    pos = 0
    while pos < len(data):
        take = min(BOOK_SIZE, len(data) - pos)
        buf[:take] = data[pos : pos + take]
        complete = take == BOOK_SIZE
        if buf[0:4] == book:
            buf[OWNER_OFFSET : OWNER_OFFSET + OWNER_SIZE] = buyer
            if not complete:
                return True
            data[pos : pos + BOOK_SIZE] = buf
        pos += take
        if not complete:
            break
    return False


def main() -> None:
    buyer, seller, book, amount_norm, amount12 = read_input()

    if not ACCOUNTS_PATH.exists():
        fatal_missing("ACCOUNTS-FILE")
    accounts = bytearray(ACCOUNTS_PATH.read_bytes())
    if not BOOKS_PATH.exists():
        fatal_missing("BOOKS-FILE")
    books = bytearray(BOOKS_PATH.read_bytes())

    ok = validate(accounts, books, buyer, seller, book)
    _out(b" \n")
    if not ok:
        _out(b"Transaction failed due to validation errors\n")
        return

    if process_accounts(accounts, buyer, seller, amount12):
        ACCOUNTS_PATH.write_bytes(accounts)
        fatal_rewrite("ACCOUNTS-FILE")
    ACCOUNTS_PATH.write_bytes(accounts)

    if process_books(books, book, buyer):
        BOOKS_PATH.write_bytes(books)
        fatal_rewrite("BOOKS-FILE")
    BOOKS_PATH.write_bytes(books)

    if not TRANS_PATH.exists():
        fatal_missing("TRANSACTIONS-FILE")
    transaction = bytearray(TRANS_SIZE)
    transaction[0:4] = book
    transaction[4:14] = amount_norm
    transaction[14:18] = seller
    transaction[18:22] = buyer
    with TRANS_PATH.open("ab") as handle:
        handle.write(transaction)

    _out(b"Transaction completed successfully\n")


if __name__ == "__main__":
    main()
