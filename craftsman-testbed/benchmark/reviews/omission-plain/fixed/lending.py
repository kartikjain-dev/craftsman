"""Borrowing, returning and holds."""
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
    queue = library.queue_for(book_id)
    if queue and queue[0] != member_id:
        raise LendingError("kept for another member")
    if queue:
        queue.pop(0)
    loan = Loan(book_id, member_id, today + timedelta(days=LOAN_DAYS))
    library.loans[book_id] = loan
    return loan


def place_hold(library, book_id, member_id, today):
    """Queue a member for a book and return their place, starting at 1."""
    if book_id not in library.books:
        raise LendingError("unknown book")
    if any(late.member_id == member_id for late in overdue(library, today)):
        raise LendingError("return your overdue books first")
    loan = library.loans.get(book_id)
    queue = library.queue_for(book_id)
    if loan is None and not queue:
        raise LendingError("book is free to borrow")
    if loan is not None and loan.member_id == member_id:
        raise LendingError("you already have this book")
    if member_id in queue:
        raise LendingError("already in the queue")
    queue.append(member_id)
    return len(queue)


def give_back(library, book_id):
    """Return a book and say who it is now kept for."""
    if book_id not in library.loans:
        raise LendingError("not on loan")
    del library.loans[book_id]
    queue = library.queue_for(book_id)
    return queue[0] if queue else None


def overdue(library, today):
    late = [loan for loan in library.loans.values() if loan.due < today]
    return sorted(late, key=lambda loan: loan.due)
