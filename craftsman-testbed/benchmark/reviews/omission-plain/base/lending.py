"""Borrowing and returning."""
from datetime import timedelta

from catalog import Loan

LOAN_DAYS = 21


class LendingError(Exception):
    pass


def borrow(library, book_id, member_id, today):
    if book_id not in library.books:
        raise LendingError("unknown book")
    if book_id in library.loans:
        raise LendingError("already on loan")
    loan = Loan(book_id, member_id, today + timedelta(days=LOAN_DAYS))
    library.loans[book_id] = loan
    return loan


def give_back(library, book_id):
    if book_id not in library.loans:
        raise LendingError("not on loan")
    del library.loans[book_id]


def overdue(library, today):
    late = [loan for loan in library.loans.values() if loan.due < today]
    return sorted(late, key=lambda loan: loan.due)
