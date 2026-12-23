"""Books, members and loans for a small lending library."""
from dataclasses import dataclass, field
from datetime import date
from typing import Dict


@dataclass
class Book:
    book_id: str
    title: str


@dataclass
class Loan:
    book_id: str
    member_id: str
    due: date


@dataclass
class Library:
    books: Dict[str, Book] = field(default_factory=dict)
    loans: Dict[str, Loan] = field(default_factory=dict)

    def add_book(self, book_id, title):
        self.books[book_id] = Book(book_id, title)
