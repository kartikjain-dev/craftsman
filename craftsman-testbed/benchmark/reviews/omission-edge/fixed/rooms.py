"""Meeting room bookings kept in memory."""
from dataclasses import dataclass
from datetime import datetime


class BookingError(Exception):
    pass


@dataclass
class Booking:
    booking_id: int
    room: str
    owner: str
    start: datetime
    end: datetime


class Diary:
    def __init__(self):
        self._bookings = {}
        self._next_id = 1

    def book(self, room, owner, start, end):
        if end <= start:
            raise BookingError("a booking must end after it starts")
        if self._clashes(room, start, end):
            raise BookingError("room is already booked")
        booking = Booking(self._next_id, room, owner, start, end)
        self._bookings[booking.booking_id] = booking
        self._next_id += 1
        return booking

    def reschedule(self, booking_id, owner, start, end):
        """Move a booking to a new time in the same room."""
        booking = self._owned(booking_id, owner)
        if end <= start:
            raise BookingError("a booking must end after it starts")
        if self._clashes(booking.room, start, end, ignore=booking_id):
            raise BookingError("room is already booked")
        booking.start = start
        booking.end = end
        return booking

    def cancel(self, booking_id, owner):
        self._owned(booking_id, owner)
        del self._bookings[booking_id]

    def for_room(self, room):
        found = [b for b in self._bookings.values() if b.room == room]
        return sorted(found, key=lambda b: b.start)

    def _owned(self, booking_id, owner):
        booking = self._bookings.get(booking_id)
        if booking is None or booking.owner != owner:
            raise BookingError("no such booking of yours")
        return booking

    def _clashes(self, room, start, end, ignore=None):
        return any(
            start < b.end and b.start < end
            for b in self.for_room(room)
            if b.booking_id != ignore
        )
